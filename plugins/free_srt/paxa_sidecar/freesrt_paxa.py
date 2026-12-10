from __future__ import annotations

import argparse
from array import array
import inspect
import math
import os
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

VERSION = "0.1.0"
EXPECTED_SAMPLE_RATE = 16000
EXPECTED_CHANNELS = 1
EXPECTED_SAMPLE_WIDTH = 2
MIN_CUE_DURATION_MS = 500
TOKEN_SPLIT_GAP_SECONDS = 0.7
MAX_CUE_DURATION_SECONDS = 6.0
MAX_CUE_CHARS = 84

WEIGHTS_FILES: dict[str, str] = {
    "int8": "model.int8.safetensors",
    "bf16": "model.bf16.safetensors",
    "fp32": "model.safetensors",
}


class CliError(Exception):
    """Expected CLI or boundary validation error with an explicit exit code."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass(frozen=True)
class TranscribeConfig:
    model_dir: Path
    input_wav: Path
    output_srt: Path
    weights: str = "int8"
    device: str = "cpu"
    threads: int = 0
    boost_file: Path | None = None
    boost_score: float = 5.0
    chunk_seconds: float = 0.64


@dataclass(frozen=True)
class SubtitleCue:
    start_ms: int
    end_ms: int
    text: str


BackendFactory = Callable[[TranscribeConfig], Any]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="freesrt-paxa",
        description="Standalone Paxa ASR CLI that transcribes 16 kHz mono WAV audio to SRT.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"freesrt-paxa {VERSION}",
    )
    parser.add_argument(
        "--model-dir",
        required=True,
        type=Path,
        help="Path to local Paxa model directory containing config.json and weights.",
    )
    parser.add_argument(
        "--input",
        dest="input_wav",
        required=True,
        type=Path,
        help="Path to input 16 kHz mono 16-bit PCM WAV file.",
    )
    parser.add_argument(
        "--output",
        dest="output_srt",
        required=True,
        type=Path,
        help="Destination path for UTF-8 SRT output.",
    )
    parser.add_argument(
        "--weights",
        default="int8",
        choices=tuple(WEIGHTS_FILES.keys()),
        help="Weights precision to load (default: int8).",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        help="Inference device (default: cpu).",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=0,
        help="CPU thread count (0 = backend default, must be >= 0).",
    )
    parser.add_argument(
        "--boost-file",
        type=Path,
        default=None,
        help="Optional UTF-8 file with one glossary boost term per line.",
    )
    parser.add_argument(
        "--boost-score",
        type=float,
        default=5.0,
        help="Glossary boost score (default: 5.0, must be finite).",
    )
    parser.add_argument(
        "--chunk-seconds",
        type=float,
        default=0.64,
        help="Streaming chunk duration in seconds (default: 0.64, must be > 0).",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> TranscribeConfig:
    parser = build_parser()
    ns = parser.parse_args(argv)
    if ns.threads < 0:
        raise CliError(f"--threads must be >= 0, got {ns.threads}")
    if not math.isfinite(ns.boost_score):
        raise CliError(f"--boost-score must be finite, got {ns.boost_score}")
    if not math.isfinite(ns.chunk_seconds) or ns.chunk_seconds <= 0:
        raise CliError(f"--chunk-seconds must be > 0, got {ns.chunk_seconds}")
    return TranscribeConfig(
        model_dir=ns.model_dir,
        input_wav=ns.input_wav,
        output_srt=ns.output_srt,
        weights=ns.weights,
        device=ns.device,
        threads=ns.threads,
        boost_file=ns.boost_file,
        boost_score=ns.boost_score,
        chunk_seconds=ns.chunk_seconds,
    )


def validate_model_dir(model_dir: Path, weights: str) -> None:
    if not model_dir.exists() or not model_dir.is_dir():
        raise CliError(f"Model directory does not exist: {model_dir}")
    config_path = model_dir / "config.json"
    if not config_path.is_file():
        raise CliError(f"Missing required model file: {config_path}")
    weights_name = WEIGHTS_FILES.get(weights)
    if weights_name is None:
        raise CliError(f"Unsupported weights precision: {weights}")
    weights_path = model_dir / weights_name
    if not weights_path.is_file():
        raise CliError(f"Missing required weights file: {weights_path}")


def validate_input_wav(input_wav: Path) -> int:
    if not input_wav.is_file():
        raise CliError(f"Input WAV file does not exist: {input_wav}")
    try:
        with wave.open(str(input_wav), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            comptype = wf.getcomptype()
            nframes = wf.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise CliError(f"Invalid WAV file '{input_wav}': {exc}") from exc

    if comptype != "NONE":
        raise CliError(f"Input WAV must be uncompressed PCM, got compression '{comptype}'")
    if sample_rate != EXPECTED_SAMPLE_RATE:
        raise CliError(f"Input WAV must be {EXPECTED_SAMPLE_RATE} Hz, got {sample_rate} Hz")
    if channels != EXPECTED_CHANNELS:
        raise CliError(f"Input WAV must be mono (1 channel), got {channels} channels")
    if sampwidth != EXPECTED_SAMPLE_WIDTH:
        raise CliError(f"Input WAV must be 16-bit PCM (2 bytes/sample), got {sampwidth * 8}-bit")
    return nframes


def load_boost_terms(boost_file: Path | None) -> list[str]:
    if boost_file is None:
        return []
    if not boost_file.is_file():
        raise CliError(f"Boost file does not exist: {boost_file}")
    try:
        raw = boost_file.read_text(encoding="utf-8-sig")
    except (UnicodeDecodeError, OSError) as exc:
        raise CliError(f"Failed to read UTF-8 boost file '{boost_file}': {exc}") from exc

    terms: list[str] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        term = line.strip()
        if term and term not in seen:
            seen.add(term)
            terms.append(term)
    return terms


def _to_seconds(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _to_ms(seconds: Any) -> int:
    return int(round(_to_seconds(seconds, 0.0) * 1000.0))


def _make_cue(start_ms: int, end_ms: int, text: str) -> SubtitleCue | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    clamped_start = max(0, start_ms)
    repaired_end = end_ms if end_ms > clamped_start else clamped_start + MIN_CUE_DURATION_MS
    return SubtitleCue(start_ms=clamped_start, end_ms=repaired_end, text=cleaned)


def _group_tokens_to_cues(tokens: Sequence[dict[str, Any]], separator: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    cur_start: float | None = None
    cur_end: float = 0.0
    cur_parts: list[str] = []

    def flush() -> None:
        nonlocal cur_start, cur_end, cur_parts
        if cur_start is not None and cur_parts:
            cue = _make_cue(_to_ms(cur_start), _to_ms(cur_end), separator.join(cur_parts))
            if cue is not None:
                cues.append(cue)
        cur_start = None
        cur_end = 0.0
        cur_parts = []

    for tok in tokens:
        if not isinstance(tok, dict):
            continue
        raw_text = tok.get("text")
        if raw_text is None:
            raw_text = tok.get("word")
        if raw_text is None:
            raw_text = tok.get("syllable")
        text = str(raw_text or "").strip()
        if not text:
            continue
        tok_start = _to_seconds(tok.get("start"), cur_end)
        tok_end = _to_seconds(tok.get("end"), tok_start)

        if cur_start is None:
            cur_start = tok_start
            cur_end = tok_end
            cur_parts = [text]
            continue

        gap = tok_start - cur_end
        projected_duration = tok_end - cur_start
        projected_len = len(separator.join(cur_parts)) + len(separator) + len(text)
        if gap >= TOKEN_SPLIT_GAP_SECONDS or projected_duration >= MAX_CUE_DURATION_SECONDS or projected_len >= MAX_CUE_CHARS:
            flush()
            cur_start = tok_start
            cur_end = tok_end
            cur_parts = [text]
        else:
            cur_parts.append(text)
            cur_end = max(cur_end, tok_end)

    flush()
    return cues


def result_to_cues(result: dict[str, Any], duration_ms: int) -> list[SubtitleCue]:
    if not isinstance(result, dict):
        return []

    segments = result.get("segments")
    if isinstance(segments, list) and segments:
        cues: list[SubtitleCue] = []
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            cue = _make_cue(
                _to_ms(seg.get("start", 0.0)),
                _to_ms(seg.get("end", 0.0)),
                str(seg.get("text") or ""),
            )
            if cue is not None:
                cues.append(cue)
        return cues

    words = result.get("words")
    if isinstance(words, list) and words:
        return _group_tokens_to_cues(words, separator=" ")

    syllables = result.get("syllables")
    if isinstance(syllables, list) and syllables:
        return _group_tokens_to_cues(syllables, separator="")

    text = result.get("text")
    if isinstance(text, str) and text.strip():
        cue = _make_cue(0, max(duration_ms, 500), text)
        return [cue] if cue is not None else []

    return []


def _format_srt_timestamp(ms: int) -> str:
    clamped = max(0, ms)
    hours, rem = divmod(clamped, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def format_srt(cues: Sequence[SubtitleCue]) -> str:
    if not cues:
        return ""
    blocks = [
        f"{idx}\n{_format_srt_timestamp(cue.start_ms)} --> {_format_srt_timestamp(cue.end_ms)}\n{cue.text}"
        for idx, cue in enumerate(cues, start=1)
    ]
    return "\n\n".join(blocks) + "\n"


def write_srt_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


class _ProgressEmitter:
    def __init__(self) -> None:
        self._last: int | None = None

    def emit(self, percent: int) -> None:
        clamped = max(0, min(100, int(percent)))
        if self._last is not None and clamped <= self._last:
            return
        self._last = clamped
        print(f"PROGRESS {clamped}", file=sys.stdout, flush=True)


def _filter_supported_kwargs(fn: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return kwargs
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {key: val for key, val in kwargs.items() if key in params}


def _pcm16_bytes_to_float32(raw_bytes: bytes, np_module: Any | None) -> Any:
    if np_module is not None:
        return np_module.frombuffer(raw_bytes, dtype="<i2").astype(np_module.float32) / 32768.0
    samples = array("h")
    samples.frombytes(raw_bytes)
    if sys.byteorder != "little":
        samples.byteswap()
    return array("f", (sample / 32768.0 for sample in samples))


def load_poopeyasr_backend(config: TranscribeConfig) -> Any:
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        torch = None
    if torch is not None and config.threads > 0:
        torch.set_num_threads(config.threads)

    try:
        import poopeyasr  # type: ignore[import-not-found]
    except ImportError as exc:
        raise CliError(f"Failed to import poopeyasr backend: {exc}") from exc

    load_fn = getattr(poopeyasr, "load", None)
    if not callable(load_fn):
        raise CliError("poopeyasr module does not expose a callable load() function")

    kwargs = _filter_supported_kwargs(
        load_fn,
        {"weights": config.weights, "device": config.device},
    )
    return load_fn(str(config.model_dir), **kwargs)


def run_transcription(
    config: TranscribeConfig,
    *,
    backend_factory: BackendFactory | None = None,
) -> list[SubtitleCue]:
    validate_model_dir(config.model_dir, config.weights)
    total_frames = validate_input_wav(config.input_wav)
    boost_terms = load_boost_terms(config.boost_file)

    factory = backend_factory or load_poopeyasr_backend
    model = factory(config)

    try:
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        np = None

    progress = _ProgressEmitter()
    progress.emit(0)

    chunk_frames = max(1, int(round(EXPECTED_SAMPLE_RATE * config.chunk_seconds)))
    boost_arg: list[str] | None = boost_terms if boost_terms else None
    boost_kwargs = {"boost": boost_arg, "boost_score": config.boost_score}

    stream_fn = getattr(model, "stream", None)
    transcribe_fn = getattr(model, "transcribe", None)

    if callable(stream_fn):
        session = stream_fn(**_filter_supported_kwargs(stream_fn, boost_kwargs))
        frames_read = 0
        with wave.open(str(config.input_wav), "rb") as wf:
            while True:
                raw = wf.readframes(chunk_frames)
                if not raw:
                    break
                chunk = _pcm16_bytes_to_float32(raw, np)
                session.feed(chunk)
                frames_read += len(chunk)
                if total_frames > 0:
                    pct = min(99, int((frames_read * 99) // total_frames))
                    progress.emit(pct)
        result = session.finish()
    elif callable(transcribe_fn):
        with wave.open(str(config.input_wav), "rb") as wf:
            raw = wf.readframes(total_frames)
        audio = _pcm16_bytes_to_float32(raw, np)
        result = transcribe_fn(audio, **_filter_supported_kwargs(transcribe_fn, boost_kwargs))
    else:
        raise CliError("ASR backend must implement either .stream() or .transcribe()")

    duration_ms = int(round((total_frames / EXPECTED_SAMPLE_RATE) * 1000.0))
    cues = result_to_cues(result, duration_ms)
    write_srt_atomic(config.output_srt, format_srt(cues))
    progress.emit(100)
    return cues


def main(
    argv: Sequence[str] | None = None,
    *,
    backend_factory: BackendFactory | None = None,
) -> int:
    try:
        config = parse_args(argv)
        run_transcription(config, backend_factory=backend_factory)
        return 0
    except SystemExit as exc:
        code = exc.code
        return 0 if code is None else int(code) if isinstance(code, int) else 1
    except CliError as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return exc.exit_code
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
