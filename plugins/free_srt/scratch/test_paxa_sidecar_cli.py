from __future__ import annotations

import os
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

# Ensure plugins/free_srt is importable regardless of pytest invocation cwd.
FREE_SRT_DIR = Path(__file__).resolve().parents[1]
if str(FREE_SRT_DIR) not in sys.path:
    sys.path.insert(0, str(FREE_SRT_DIR))

from paxa_sidecar import freesrt_paxa as cli


def _make_wav(
    path: Path,
    *,
    duration_seconds: float = 1.0,
    sample_rate: int = 16000,
    channels: int = 1,
    sampwidth: int = 2,
) -> Path:
    nframes = int(round(sample_rate * duration_seconds))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        if sampwidth == 2:
            frame = struct.pack("<h", 1000) * channels
        else:
            frame = b"\x00" * (sampwidth * channels)
        wf.writeframes(frame * nframes)
    return path


def _make_model_dir(path: Path, weights: str = "int8") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.json").write_text('{"model": "paxa"}', encoding="utf-8")
    (path / cli.WEIGHTS_FILES[weights]).write_bytes(b"stub-weights")
    return path


def test_help_exits_zero_without_loading_backend(capsys: pytest.CaptureFixture[str]) -> None:
    called = False

    def fail_backend(_cfg: cli.TranscribeConfig):
        nonlocal called
        called = True
        raise AssertionError("backend should not be loaded on --help")

    rc = cli.main(["--help"], backend_factory=fail_backend)
    assert rc == 0
    assert not called
    out = capsys.readouterr().out
    assert "--model-dir" in out
    assert "--boost-file" in out


def test_version_exits_zero_without_loading_backend(capsys: pytest.CaptureFixture[str]) -> None:
    called = False

    def fail_backend(_cfg: cli.TranscribeConfig):
        nonlocal called
        called = True
        raise AssertionError("backend should not be loaded on --version")

    rc = cli.main(["--version"], backend_factory=fail_backend)
    assert rc == 0
    assert not called
    assert capsys.readouterr().out.strip() == "freesrt-paxa 0.1.0"


def test_parse_args_defaults_and_validation(tmp_path: Path) -> None:
    cfg = cli.parse_args(
        [
            "--model-dir",
            str(tmp_path / "model"),
            "--input",
            str(tmp_path / "in.wav"),
            "--output",
            str(tmp_path / "out.srt"),
        ]
    )
    assert cfg.weights == "int8"
    assert cfg.device == "cpu"
    assert cfg.threads == 0
    assert cfg.boost_file is None
    assert cfg.boost_score == 5.0
    assert cfg.chunk_seconds == 0.64

    with pytest.raises(cli.CliError):
        cli.parse_args(
            [
                "--model-dir",
                str(tmp_path / "model"),
                "--input",
                str(tmp_path / "in.wav"),
                "--output",
                str(tmp_path / "out.srt"),
                "--threads",
                "-1",
            ]
        )

    with pytest.raises(cli.CliError):
        cli.parse_args(
            [
                "--model-dir",
                str(tmp_path / "model"),
                "--input",
                str(tmp_path / "in.wav"),
                "--output",
                str(tmp_path / "out.srt"),
                "--boost-score",
                "nan",
            ]
        )

    with pytest.raises(cli.CliError):
        cli.parse_args(
            [
                "--model-dir",
                str(tmp_path / "model"),
                "--input",
                str(tmp_path / "in.wav"),
                "--output",
                str(tmp_path / "out.srt"),
                "--chunk-seconds",
                "0",
            ]
        )


def test_load_boost_terms_utf8_bom_thai_english_dedup(tmp_path: Path) -> None:
    boost_file = tmp_path / "glossary.txt"
    content = "\ufeff  สวัสดีครับ  \n\nPyTorch\n  สวัสดีครับ\n\tFreeSRT  \n   \nPyTorch\nภาษาไทย 101\n"
    boost_file.write_bytes(content.encode("utf-8"))

    terms = cli.load_boost_terms(boost_file)
    assert terms == ["สวัสดีครับ", "PyTorch", "FreeSRT", "ภาษาไทย 101"]


def test_load_boost_terms_errors(tmp_path: Path) -> None:
    with pytest.raises(cli.CliError):
        cli.load_boost_terms(tmp_path / "missing.txt")

    bad_utf8 = tmp_path / "bad.txt"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(cli.CliError):
        cli.load_boost_terms(bad_utf8)


def test_validate_model_dir_and_wav(tmp_path: Path) -> None:
    model_dir = _make_model_dir(tmp_path / "model", weights="int8")
    cli.validate_model_dir(model_dir, "int8")

    with pytest.raises(cli.CliError):
        cli.validate_model_dir(tmp_path / "no-such-dir", "int8")

    with pytest.raises(cli.CliError):
        cli.validate_model_dir(model_dir, "bf16")

    good_wav = _make_wav(tmp_path / "good.wav", duration_seconds=1.5)
    assert cli.validate_input_wav(good_wav) == 24000

    bad_rate = _make_wav(tmp_path / "rate.wav", sample_rate=44100)
    with pytest.raises(cli.CliError):
        cli.validate_input_wav(bad_rate)

    bad_ch = _make_wav(tmp_path / "stereo.wav", channels=2)
    with pytest.raises(cli.CliError):
        cli.validate_input_wav(bad_ch)

    bad_width = _make_wav(tmp_path / "width.wav", sampwidth=1)
    with pytest.raises(cli.CliError):
        cli.validate_input_wav(bad_width)

    not_wav = tmp_path / "text.wav"
    not_wav.write_text("not a wav", encoding="utf-8")
    with pytest.raises(cli.CliError):
        cli.validate_input_wav(not_wav)


def test_result_to_cues_segments_words_syllables_and_text_fallback() -> None:
    seg_cues = cli.result_to_cues(
        {
            "segments": [
                {"start": -0.2, "end": 1.25, "text": "  สวัสดี  "},
                {"start": 2.0, "end": 2.0, "text": "fixed"},
                {"start": 3.0, "end": 4.0, "text": "   "},
            ]
        },
        duration_ms=5000,
    )
    assert seg_cues == [
        cli.SubtitleCue(start_ms=0, end_ms=1250, text="สวัสดี"),
        cli.SubtitleCue(start_ms=2000, end_ms=2500, text="fixed"),
    ]

    word_cues = cli.result_to_cues(
        {
            "words": [
                {"start": 0.0, "end": 0.4, "word": "hello"},
                {"start": 0.5, "end": 0.9, "word": "world"},
                # Gap >= 0.7s triggers split
                {"start": 1.8, "end": 2.2, "word": "next"},
                # Duration >= 6.0s triggers split
                {"start": 2.3, "end": 8.0, "word": "long"},
                # Length >= 84 chars triggers split
                {"start": 8.1, "end": 8.5, "word": "x" * 50},
                {"start": 8.6, "end": 9.0, "word": "y" * 40},
            ]
        },
        duration_ms=10000,
    )
    assert word_cues == [
        cli.SubtitleCue(0, 900, "hello world"),
        cli.SubtitleCue(1800, 2200, "next"),
        cli.SubtitleCue(2300, 8000, "long"),
        cli.SubtitleCue(8100, 8500, "x" * 50),
        cli.SubtitleCue(8600, 9000, "y" * 40),
    ]

    syl_cues = cli.result_to_cues(
        {
            "syllables": [
                {"start": 0.0, "end": 0.3, "text": "สวัส"},
                {"start": None, "end": 0.6, "text": "ดี"},
                {"start": 1.5, "end": None, "text": "ครับ"},
            ]
        },
        duration_ms=2000,
    )
    assert syl_cues == [
        cli.SubtitleCue(0, 600, "สวัสดี"),
        cli.SubtitleCue(1500, 2000, "ครับ"),
    ]

    text_cues = cli.result_to_cues({"text": "  fallback text  "}, duration_ms=200)
    assert text_cues == [cli.SubtitleCue(0, 500, "fallback text")]

    assert cli.result_to_cues({"text": "   "}, duration_ms=2000) == []


def test_format_srt_and_write_srt_atomic(tmp_path: Path) -> None:
    assert cli.format_srt([]) == ""
    srt = cli.format_srt(
        [
            cli.SubtitleCue(0, 1234, "สวัสดี"),
            cli.SubtitleCue(3661005, 3662500, "line two"),
        ]
    )
    assert srt == (
        "1\n00:00:00,000 --> 00:00:01,234\nสวัสดี\n\n"
        "2\n01:01:01,005 --> 01:01:02,500\nline two\n"
    )

    out_path = tmp_path / "sub" / "out.srt"
    cli.write_srt_atomic(out_path, srt)
    assert out_path.read_text(encoding="utf-8") == srt
    assert list(out_path.parent.glob("*.tmp")) == []


def _parse_progress_lines(stdout: str) -> list[int]:
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    values: list[int] = []
    for line in lines:
        assert line.startswith("PROGRESS "), f"Unexpected stdout line: {line!r}"
        val = int(line.split(" ", 1)[1])
        assert 0 <= val <= 100
        values.append(val)
    return values


def test_streaming_progress_monotonic_and_boost_forwarding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model_dir = _make_model_dir(tmp_path / "model", weights="int8")
    wav_path = _make_wav(tmp_path / "audio.wav", duration_seconds=2.5)
    out_srt = tmp_path / "out.srt"
    boost_file = tmp_path / "boost.txt"
    boost_file.write_text("\ufeffสวัสดี\nFreeSRT\nสวัสดี\n", encoding="utf-8")

    captured: dict[str, object] = {"chunks": []}

    class StubSession:
        def feed(self, chunk) -> None:
            vals = list(chunk)
            assert all(-1.0 <= float(v) <= 1.0 for v in vals)
            captured["chunks"].append(len(vals))

        def finish(self) -> dict:
            return {
                "segments": [
                    {"start": 0.0, "end": 1.2, "text": "สวัสดี FreeSRT"},
                    {"start": 1.4, "end": 2.5, "text": "ทดสอบ"},
                ]
            }

    class StubModel:
        def stream(self, *, boost=None, boost_score: float = 5.0):
            captured["boost"] = boost
            captured["boost_score"] = boost_score
            return StubSession()

    rc = cli.main(
        [
            "--model-dir",
            str(model_dir),
            "--input",
            str(wav_path),
            "--output",
            str(out_srt),
            "--boost-file",
            str(boost_file),
            "--boost-score",
            "7.5",
            "--chunk-seconds",
            "0.5",
        ],
        backend_factory=lambda _cfg: StubModel(),
    )
    assert rc == 0
    captured_io = capsys.readouterr()
    assert captured_io.err == ""

    progress = _parse_progress_lines(captured_io.out)
    assert progress[0] == 0
    assert progress[-1] == 100
    assert len(progress) >= 3
    assert progress == sorted(progress)
    assert len(progress) == len(set(progress))

    assert captured["boost"] == ["สวัสดี", "FreeSRT"]
    assert captured["boost_score"] == 7.5
    assert sum(captured["chunks"]) == 40000

    srt_text = out_srt.read_text(encoding="utf-8")
    assert "สวัสดี FreeSRT" in srt_text
    assert "00:00:00,000 --> 00:00:01,200" in srt_text
    assert list(out_srt.parent.glob("*.tmp")) == []


def test_transcribe_fallback_when_stream_absent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model_dir = _make_model_dir(tmp_path / "model", weights="int8")
    wav_path = _make_wav(tmp_path / "audio.wav", duration_seconds=1.0)
    out_srt = tmp_path / "out.srt"

    class BatchOnlyModel:
        def transcribe(self, audio, *, boost=None, boost_score: float = 5.0):
            assert len(audio) == 16000
            return {"text": "batch result"}

    rc = cli.main(
        [
            "--model-dir",
            str(model_dir),
            "--input",
            str(wav_path),
            "--output",
            str(out_srt),
        ],
        backend_factory=lambda _cfg: BatchOnlyModel(),
    )
    assert rc == 0
    progress = _parse_progress_lines(capsys.readouterr().out)
    assert progress[0] == 0
    assert progress[-1] == 100
    assert "batch result" in out_srt.read_text(encoding="utf-8")


def test_backend_error_preserves_existing_target_and_prints_concise_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model_dir = _make_model_dir(tmp_path / "model", weights="int8")
    wav_path = _make_wav(tmp_path / "audio.wav", duration_seconds=1.0)
    out_srt = tmp_path / "existing.srt"
    original_content = "1\n00:00:00,000 --> 00:00:01,000\nkeep me\n"
    out_srt.write_text(original_content, encoding="utf-8")

    class BrokenSession:
        def feed(self, _chunk) -> None:
            raise RuntimeError("inference exploded")

        def finish(self) -> dict:
            return {}

    class BrokenModel:
        def stream(self, *, boost=None, boost_score: float = 5.0):
            return BrokenSession()

    rc = cli.main(
        [
            "--model-dir",
            str(model_dir),
            "--input",
            str(wav_path),
            "--output",
            str(out_srt),
        ],
        backend_factory=lambda _cfg: BrokenModel(),
    )
    assert rc != 0
    captured_io = capsys.readouterr()
    assert captured_io.err.startswith("ERROR:")
    assert "inference exploded" in captured_io.err
    assert "Traceback" not in captured_io.err
    assert out_srt.read_text(encoding="utf-8") == original_content
    assert list(out_srt.parent.glob("*.tmp")) == []


def test_subprocess_end_to_end_with_stubbed_poopeyasr(tmp_path: Path) -> None:
    script_path = FREE_SRT_DIR / "paxa_sidecar" / "freesrt_paxa.py"
    stub_dir = tmp_path / "stub_pkg"
    stub_dir.mkdir()
    (stub_dir / "poopeyasr.py").write_text(
        """
class _Session:
    def __init__(self, boost, boost_score):
        self.boost = boost
        self.boost_score = boost_score
        self.samples = 0

    def feed(self, chunk):
        self.samples += len(chunk)

    def finish(self):
        label = ",".join(self.boost) if self.boost else "none"
        return {
            "segments": [
                {"start": 0.0, "end": self.samples / 16000.0, "text": f"สวัสดี {label}"}
            ]
        }


class _Model:
    def stream(self, boost=None, boost_score=5.0):
        return _Session(boost, boost_score)


def load(model_dir, weights="int8", device="cpu"):
    assert weights == "int8"
    assert device == "cpu"
    return _Model()
""".lstrip(),
        encoding="utf-8",
    )

    model_dir = _make_model_dir(tmp_path / "model", weights="int8")
    wav_path = _make_wav(tmp_path / "in.wav", duration_seconds=2.0)
    out_srt = tmp_path / "result.srt"
    boost_file = tmp_path / "boost.txt"
    boost_file.write_text("ภาษาไทย\nPaxa\n", encoding="utf-8")

    env = os.environ.copy()
    env["PYTHONPATH"] = str(stub_dir)
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--model-dir",
            str(model_dir),
            "--input",
            str(wav_path),
            "--output",
            str(out_srt),
            "--boost-file",
            str(boost_file),
            "--chunk-seconds",
            "0.5",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    progress = _parse_progress_lines(proc.stdout)
    assert progress[0] == 0
    assert progress[-1] == 100
    assert progress == sorted(progress)
    assert "สวัสดี ภาษาไทย,Paxa" in out_srt.read_text(encoding="utf-8")

    # Missing model file -> non-zero + ERROR: on stderr
    bad_model = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--model-dir",
            str(tmp_path / "missing_model"),
            "--input",
            str(wav_path),
            "--output",
            str(out_srt),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert bad_model.returncode != 0
    assert bad_model.stderr.startswith("ERROR:")
    assert "Traceback" not in bad_model.stderr

    # Invalid WAV -> non-zero + ERROR: on stderr
    bad_wav_path = _make_wav(tmp_path / "stereo.wav", channels=2)
    bad_wav = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--model-dir",
            str(model_dir),
            "--input",
            str(bad_wav_path),
            "--output",
            str(out_srt),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert bad_wav.returncode != 0
    assert bad_wav.stderr.startswith("ERROR:")
    assert "Traceback" not in bad_wav.stderr

    # Missing boost file -> non-zero + ERROR: on stderr
    bad_boost = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--model-dir",
            str(model_dir),
            "--input",
            str(wav_path),
            "--output",
            str(out_srt),
            "--boost-file",
            str(tmp_path / "no_boost.txt"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert bad_boost.returncode != 0
    assert bad_boost.stderr.startswith("ERROR:")
    assert "Traceback" not in bad_boost.stderr
