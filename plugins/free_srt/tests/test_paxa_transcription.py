"""Tests for dual-engine (Whisper + Paxa) transcription and Thai-Latin spacing."""

from __future__ import annotations

import os
import subprocess
import threading
import time

import pytest

from toolshub_free_srt import engines, glossary, model_catalog, runtime_ops, subtitles, workers
from toolshub_free_srt.model_catalog import MODELS_INFO
from toolshub_free_srt.routes import transcription as transcription_routes


# ---------------------------------------------------------------------------
# Slice 1: Model catalog & Engine registry
# ---------------------------------------------------------------------------


def test_model_catalog_tags_whisper_and_paxa_models():
    whisper_models = [
        "ggml-base.bin",
        "ggml-small.bin",
        "ggml-medium.bin",
        "ggml-large-v3-turbo.bin",
        "ggml-large-v3.bin",
    ]
    for name in whisper_models:
        assert name in MODELS_INFO
        assert MODELS_INFO[name]["engine"] == "whisper"

    paxa_id = "paxa-poopeyasr-50m-int8"
    assert paxa_id in MODELS_INFO
    info = MODELS_INFO[paxa_id]
    assert info["engine"] == "paxa"
    assert info["archive"] is True
    assert info["required_files"] == ["model.int8.safetensors", "config.json"]
    assert info["license"] == "CC BY-SA 4.0"
    assert info["attribution"] == "Paxa PoopeyASR by Paxa Labs"
    assert info["source_url"] == "https://huggingface.co/paxalabs/paxa-poopeyasr-50m"
    for field in (
        "name", "url", "size", "description", "speed",
        "accuracy", "recommended_for", "memory_hint", "badge",
    ):
        assert info.get(field), f"Missing required UI metadata field: {field}"


def test_has_model_directory_readiness(make_app):
    _, runtime, _ = make_app()
    paxa_id = "paxa-poopeyasr-50m-int8"
    paxa_dir = os.path.join(runtime.MODEL_FOLDER, paxa_id)

    # Missing directory -> False
    assert runtime.has_model(paxa_id) is False
    assert model_catalog.is_model_ready(runtime.MODEL_FOLDER, paxa_id) is False

    # Plain file instead of directory -> False
    with open(paxa_dir, "wb") as handle:
        handle.write(b"not-a-dir")
    assert runtime.has_model(paxa_id) is False
    os.remove(paxa_dir)

    # Directory with only one required file -> False
    os.makedirs(paxa_dir)
    with open(os.path.join(paxa_dir, "config.json"), "w", encoding="utf-8") as handle:
        handle.write("{}")
    assert runtime.has_model(paxa_id) is False

    # Directory with all required files -> True
    with open(os.path.join(paxa_dir, "model.int8.safetensors"), "wb") as handle:
        handle.write(b"weights")
    assert runtime.has_model(paxa_id) is True

    # Single-file Whisper model still works
    whisper_id = "ggml-base.bin"
    assert runtime.has_model(whisper_id) is False
    with open(os.path.join(runtime.MODEL_FOLDER, whisper_id), "wb") as handle:
        handle.write(b"ggml")
    assert runtime.has_model(whisper_id) is True


def test_engine_registry_helpers_and_discovery(make_app, tmp_path, monkeypatch):
    _, runtime, _ = make_app()

    assert engines.DEFAULT_ENGINE == "whisper"
    assert engines.ENGINES == {"whisper", "paxa"}
    assert engines.normalize_engine("whisper") == "whisper"
    assert engines.normalize_engine("PAXA") == "paxa"
    assert engines.normalize_engine(None) == "whisper"
    with pytest.raises(ValueError):
        engines.normalize_engine("unknown_engine")

    assert engines.model_engine("ggml-large-v3-turbo.bin") == "whisper"
    assert engines.model_engine("paxa-poopeyasr-50m-int8") == "paxa"
    assert engines.model_engine("nonexistent.bin") == "whisper"

    # Nothing installed and no env override -> None
    monkeypatch.delenv("FREESRT_PAXA_EXE", raising=False)
    assert runtime.installed_engine_runtime("paxa") is None

    # Installed directory discovery (case-insensitive executable lookup)
    root = engines.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa")
    nested = os.path.join(root, "bin")
    os.makedirs(nested)
    exe_path = os.path.join(nested, "FreeSRT-Paxa.EXE")
    with open(exe_path, "wb") as handle:
        handle.write(b"MZ")

    found = runtime.installed_engine_runtime("paxa")
    assert found is not None
    assert found["engine"] == "paxa"
    assert found["source"] == "installed"
    assert os.path.normcase(found["executable"]) == os.path.normcase(exe_path)
    assert found["root"] == root
    assert found["version"] == engines.PAXA_RUNTIME_VERSION

    # FREESRT_PAXA_EXE override takes precedence over installed dir
    override_exe = tmp_path / "custom-paxa.exe"
    override_exe.write_bytes(b"MZ")
    monkeypatch.setenv("FREESRT_PAXA_EXE", str(override_exe))
    overridden = runtime.installed_engine_runtime("paxa")
    assert overridden is not None
    assert overridden["source"] == "env"
    assert os.path.normcase(overridden["executable"]) == os.path.normcase(str(override_exe))

    # Non-existent env override falls back to installed dir
    monkeypatch.setenv("FREESRT_PAXA_EXE", str(tmp_path / "missing.exe"))
    fallback = runtime.installed_engine_runtime("paxa")
    assert fallback is not None
    assert fallback["source"] == "installed"


# ---------------------------------------------------------------------------
# Slice 2: Glossary boost extraction & Thai-Latin boundary spacing
# ---------------------------------------------------------------------------


def test_extract_boost_terms_and_runtime_helper(make_app):
    _, runtime, _ = make_app()
    entries = [
        {"from": "แอปชีต", "to": "  AppSheet  "},
        {"from": "ลบคำนี้", "to": ""},
        {"from": "ลบช่องว่าง", "to": "   "},
        {"from": "กูเกิล", "to": "Google"},
        {"from": "ซ้ำ", "to": "AppSheet"},
        {"from": "ภาษาไทย", "to": "กรุงเทพฯ"},
        {"from": "missing_to"},
    ]
    assert glossary.extract_boost_terms(entries) == ["AppSheet", "Google", "กรุงเทพฯ"]

    runtime.save_glossary([
        {"from": "แอปชีต", "to": "AppSheet"},
        {"from": "ลบคำนี้", "to": ""},
        {"from": "กูเกิล", "to": "Google"},
        {"from": "ซ้ำ", "to": "AppSheet"},
    ])
    assert runtime.build_boost_terms() == ["AppSheet", "Google"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ของappsheet", "ของ appsheet"),
        ("ที่Google", "ที่ Google"),
        ("ใช้AppSheetสร้างแอป", "ใช้ AppSheet สร้างแอป"),
        ("มี3คน", "มี 3 คน"),
        ("version2กับไทย", "version2 กับไทย"),
        ("ปี2026นี้", "ปี 2026 นี้"),
        ("aกbขc", "a ก b ข c"),
        ("กี้abc", "กี้ abc"),
        ("abcกี้", "abc กี้"),
        ("ที่1ในใจ", "ที่ 1 ในใจ"),
        ("ของ appsheet\nใช้ Google", "ของ appsheet\nใช้ Google"),
        ("฿100", "฿100"),
        ("ราคา฿100บาท", "ราคา฿100 บาท"),
        ("(appsheet)ของ", "(appsheet)ของ"),
        ("AppSheet.ภาษาไทย", "AppSheet.ภาษาไทย"),
        ("KeepCase123ภาษาไทย", "KeepCase123 ภาษาไทย"),
        ("", ""),
    ],
)
def test_space_thai_latin_boundaries(raw, expected):
    assert subtitles.space_thai_latin_boundaries(raw) == expected


# ---------------------------------------------------------------------------
# Slice 3: Preflight & /api/transcribe dispatch
# ---------------------------------------------------------------------------


def _install_paxa_model(runtime, model_id="paxa-poopeyasr-50m-int8"):
    model_dir = os.path.join(runtime.MODEL_FOLDER, model_id)
    os.makedirs(model_dir, exist_ok=True)
    with open(os.path.join(model_dir, "config.json"), "w", encoding="utf-8") as handle:
        handle.write("{}")
    with open(os.path.join(model_dir, "model.int8.safetensors"), "wb") as handle:
        handle.write(b"weights")
    return model_dir


def test_runtime_preflight_skips_whisper_for_paxa(make_app, tmp_path, monkeypatch):
    _, runtime, _ = make_app()
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffprobe = tmp_path / "ffprobe.exe"
    fake_ffmpeg.write_bytes(b"MZ")
    fake_ffprobe.write_bytes(b"MZ")
    runtime.FFMPEG_EXE = str(fake_ffmpeg)
    runtime.FFPROBE_EXE = str(fake_ffprobe)
    runtime.WHISPER_EXE = str(tmp_path / "missing-whisper-cli.exe")

    probed = []

    def fake_probe(rt, command, executable, cwd, timeout, job=None, text=False):
        probed.append(executable)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(runtime_ops, "run_cancellable_probe", fake_probe)

    # Paxa preflight succeeds without whisper-cli.exe
    runtime.runtime_preflight(engine="paxa")
    assert probed == [str(fake_ffmpeg), str(fake_ffprobe)]

    # Whisper preflight still fails when whisper-cli.exe is missing
    with pytest.raises(RuntimeError, match="whisper.cpp"):
        runtime.runtime_preflight(engine="whisper")


def test_transcribe_paxa_preflight_errors_and_forced_cpu_th(make_app, tmp_path, monkeypatch):
    _, runtime, client = make_app()
    local_audio = tmp_path / "sample.wav"
    local_audio.write_bytes(b"RIFF" + b"\x00" * 64)
    selection_id = runtime.jobs.add_selection(str(local_audio))

    monkeypatch.delenv("FREESRT_PAXA_EXE", raising=False)
    monkeypatch.setattr(runtime, "probe_media", lambda path, job=None: {
        "duration_seconds": 8.0, "has_video": False, "width": 0, "height": 0,
    })
    preflight_engines = []
    monkeypatch.setattr(
        runtime,
        "runtime_preflight",
        lambda whisper_exe=None, job=None, engine="whisper": preflight_engines.append(engine),
    )
    launched = []
    monkeypatch.setattr(
        transcription_routes,
        "transcription_worker",
        lambda *args, **kwargs: launched.append(args),
    )

    # 1. Missing model -> 400 model_not_ready
    t1 = client.post("/api/transcribe/reservations").get_json()["task_id"]
    r1 = client.post(
        f"/api/transcribe?task_id={t1}",
        data={"selection_id": selection_id, "model": "paxa-poopeyasr-50m-int8"},
    )
    assert r1.status_code == 400
    assert r1.get_json()["code"] == "model_not_ready"

    # 2. Model installed, Paxa runtime missing -> 400 engine_runtime_not_ready
    _install_paxa_model(runtime)
    t2 = client.post("/api/transcribe/reservations").get_json()["task_id"]
    r2 = client.post(
        f"/api/transcribe?task_id={t2}",
        data={"selection_id": selection_id, "model": "paxa-poopeyasr-50m-int8"},
    )
    assert r2.status_code == 400
    assert r2.get_json()["code"] == "engine_runtime_not_ready"

    # 3. Both model and runtime ready -> forces CPU & language="th", sets engine="paxa"
    fake_paxa = tmp_path / "freesrt-paxa.exe"
    fake_paxa.write_bytes(b"MZ")
    monkeypatch.setenv("FREESRT_PAXA_EXE", str(fake_paxa))

    t3 = client.post("/api/transcribe/reservations").get_json()["task_id"]
    r3 = client.post(
        f"/api/transcribe?task_id={t3}",
        data={
            "selection_id": selection_id,
            "model": "paxa-poopeyasr-50m-int8",
            "compute_mode": "gpu",
            "gpu_backend": "cuda",
            "language": "en",
            "threads": "4",
        },
    )
    assert r3.status_code == 200
    assert all(not key.startswith("_") for key in r3.get_json())
    assert preflight_engines[-1] == "paxa"

    models_resp = client.get("/api/models")
    assert models_resp.status_code == 200
    assert all(all(not key.startswith("_") for key in item) for item in models_resp.get_json())

    status_resp = client.get(f"/api/transcribe/status/{t3}")
    assert status_resp.status_code == 200
    payload = status_resp.get_json()
    assert payload["engine"] == "paxa"
    assert payload["compute_mode"] == "cpu"
    assert payload["gpu_backend"] == "auto"
    assert payload["compute_backend"] == "cpu"
    assert all(not key.startswith("_") for key in payload)

    # Verify worker received language="th"
    deadline = time.monotonic() + 2.0
    while not launched and time.monotonic() < deadline:
        time.sleep(0.01)
    assert launched
    _, _, _, model_arg, language_arg, threads_arg, _ = launched[0]
    assert model_arg == "paxa-poopeyasr-50m-int8"
    assert language_arg == "th"
    assert threads_arg == 4


# ---------------------------------------------------------------------------
# Slice 4: Paxa worker execution, progress, boost file, spacing, cancellation
# ---------------------------------------------------------------------------


class FakeHubTasks:
    def __init__(self):
        self.events = []

    def report(self, plugin_id, task_id, *, title, stage, status, progress, eta_seconds=None, cancel_callback=None):
        self.events.append({
            "plugin_id": plugin_id,
            "task_id": task_id,
            "title": title,
            "stage": stage,
            "status": status,
            "progress": progress,
            "eta_seconds": eta_seconds,
            "cancel_callback": cancel_callback,
        })


class FakePopen:
    def __init__(self, lines=(), returncode=0, pid=9876, on_finish=None, on_line=None):
        self._lines = list(lines)
        self._returncode = returncode
        self.pid = pid
        self._polled = None
        self._on_finish = on_finish
        self._on_line = on_line
        self.killed = False

    @property
    def stdout(self):
        for line in self._lines:
            if self._on_line:
                self._on_line(line)
            yield line

    def poll(self):
        return self._polled

    def wait(self, timeout=None):
        if self._on_finish:
            self._on_finish()
        self._polled = self._returncode
        return self._returncode

    def kill(self):
        self.killed = True
        self._polled = -9


def test_parse_paxa_progress():
    assert workers.parse_paxa_progress("PROGRESS 0") == 0.0
    assert workers.parse_paxa_progress("PROGRESS 50") == 0.5
    assert workers.parse_paxa_progress("PROGRESS 100") == 1.0
    assert workers.parse_paxa_progress("PROGRESS 150") == 1.0
    assert workers.parse_paxa_progress("PROGRESS -10") == 0.0
    assert workers.parse_paxa_progress("  PROGRESS   42  ") == 0.42
    assert workers.parse_paxa_progress("INFO loading model") is None
    assert workers.parse_paxa_progress("ERROR: bad wav") is None
    assert workers.parse_paxa_progress("PROGRESS abc") is None


def test_paxa_http_happy_path_progress_boost_spacing_and_cleanup(make_app, tmp_path, monkeypatch):
    hub_tasks = FakeHubTasks()
    _, runtime, client = make_app(hub_tasks=hub_tasks)
    _install_paxa_model(runtime)
    fake_paxa = tmp_path / "freesrt-paxa.exe"
    fake_paxa.write_bytes(b"MZ")
    monkeypatch.setenv("FREESRT_PAXA_EXE", str(fake_paxa))

    # Save glossary with Thai + English terms, duplicate, and empty deletion rule
    runtime.save_glossary([
        {"from": "แอปชีต", "to": "AppSheet"},
        {"from": "ลบออก", "to": ""},
        {"from": "กรุงเทพ", "to": "กรุงเทพฯ"},
        {"from": "ซ้ำ", "to": "AppSheet"},
    ])

    local_audio = tmp_path / "talk.wav"
    local_audio.write_bytes(b"RIFF" + b"\x00" * 64)
    selection_id = runtime.jobs.add_selection(str(local_audio))

    monkeypatch.setattr(runtime, "probe_media", lambda path, job=None: {
        "duration_seconds": 10.0, "has_video": False, "width": 0, "height": 0,
    })
    monkeypatch.setattr(runtime, "runtime_preflight", lambda whisper_exe=None, job=None, engine="whisper": None)

    captured_cmd = []
    captured_boost_contents = []

    def fake_popen(command, **kwargs):
        exe = os.path.basename(command[0]).lower()
        if "ffmpeg" in exe:
            wav_out = command[-1]
            with open(wav_out, "wb") as handle:
                handle.write(b"RIFF" + b"\x00" * 32)
            return FakePopen(lines=["out_time_ms=5000000\n", "out_time_ms=10000000\n"], returncode=0)

        captured_cmd.extend(command)
        boost_idx = command.index("--boost-file")
        boost_file = command[boost_idx + 1]
        with open(boost_file, "r", encoding="utf-8") as handle:
            captured_boost_contents.append(handle.read())
        srt_out = command[command.index("--output") + 1]

        def write_srt():
            with open(srt_out, "w", encoding="utf-8") as handle:
                handle.write(
                    "1\n"
                    "00:00:00,000 --> 00:00:02,000\n"
                    "ใช้AppSheetกับGoogleสร้างแอป\n"
                )

        return FakePopen(
            lines=["INFO loaded int8\n", "PROGRESS 0\n", "PROGRESS 50\n", "PROGRESS 100\n"],
            returncode=0,
            on_finish=write_srt,
        )

    monkeypatch.setattr(workers.subprocess, "Popen", fake_popen)

    task_id = client.post("/api/transcribe/reservations").get_json()["task_id"]
    resp = client.post(
        f"/api/transcribe?task_id={task_id}",
        data={"selection_id": selection_id, "model": "paxa-poopeyasr-50m-int8", "threads": "3"},
    )
    assert resp.status_code == 200

    # Wait for background worker thread to finish
    deadline = time.monotonic() + 5.0
    payload = None
    while time.monotonic() < deadline:
        payload = client.get(f"/api/transcribe/status/{task_id}").get_json()
        if payload["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.02)

    assert payload is not None
    assert payload["status"] == "completed", payload
    assert payload["progress"] == 100
    assert payload["engine"] == "paxa"
    assert payload["compute_backend"] == "cpu"
    assert all(not key.startswith("_") for key in payload)

    # Late cancel after completion must preserve terminal completed state
    late_cancel = client.post(f"/api/transcribe/{task_id}/cancel")
    assert late_cancel.status_code == 200
    assert late_cancel.get_json()["status"] == "completed"
    after_cancel = client.get(f"/api/transcribe/status/{task_id}").get_json()
    assert after_cancel["status"] == "completed"
    assert after_cancel["srt_filename"] == f"{task_id}.srt"

    # Verify sidecar CLI flags
    assert captured_cmd[0] == str(fake_paxa)
    assert "--weights" in captured_cmd and captured_cmd[captured_cmd.index("--weights") + 1] == "int8"
    assert "--device" in captured_cmd and captured_cmd[captured_cmd.index("--device") + 1] == "cpu"
    assert "--threads" in captured_cmd and captured_cmd[captured_cmd.index("--threads") + 1] == "3"
    assert captured_boost_contents == ["AppSheet\nกรุงเทพฯ\n"]

    # Verify progress mapped into 15..95 band and reported to Tools Hub
    transcribing_pcts = [
        e["progress"] for e in hub_tasks.events
        if e["task_id"] == task_id and e["stage"] == "transcribing"
    ]
    assert 15 in transcribing_pcts
    assert 55 in transcribing_pcts
    assert 95 in transcribing_pcts
    assert hub_tasks.events[-1]["status"] == "completed"

    # Verify Thai-Latin spacing applied before .original.srt and .srt publication
    original_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt")
    srt_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt")
    assert os.path.isfile(original_path)
    assert os.path.isfile(srt_path)
    with open(original_path, "r", encoding="utf-8") as handle:
        original_text = handle.read()
    assert "ใช้ AppSheet กับ Google สร้างแอป" in original_text

    # Verify temporary WAV and boost file were cleaned up
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.wav"))
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.boost.txt"))


def test_whisper_path_does_not_apply_thai_latin_spacing(make_app, tmp_path, monkeypatch):
    _, runtime, _ = make_app()
    model_file = os.path.join(runtime.MODEL_FOLDER, "ggml-base.bin")
    with open(model_file, "wb") as handle:
        handle.write(b"ggml")

    task_id = runtime.jobs.reserve_transcription()
    job = runtime.jobs.claim("transcription", task_id)
    runtime.jobs.update(
        job,
        status="queued",
        engine="whisper",
        _duration_seconds=5.0,
        _compute_backend="cpu",
        _owns_input=False,
        _source_path=str(tmp_path / "in.wav"),
    )

    monkeypatch.setattr(workers, "run_ffmpeg_conversion", lambda *a, **kw: None)

    def fake_whisper(rt, wav_path, model_path, output_base, language, threads, tid):
        with open(output_base + ".srt", "w", encoding="utf-8") as handle:
            handle.write("1\n00:00:00,000 --> 00:00:02,000\nของappsheet\n")

    monkeypatch.setattr(workers, "run_whisper_transcription", fake_whisper)

    workers.transcription_worker(runtime, task_id, str(tmp_path / "in.wav"), "ggml-base.bin", "th", 2, owns_input=False)
    assert job["status"] == "completed"
    with open(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt"), "r", encoding="utf-8") as handle:
        assert "ของappsheet" in handle.read()


def test_paxa_error_cleans_up_boost_wav_input_and_no_gpu_fallback(make_app, tmp_path, monkeypatch):
    _, runtime, _ = make_app()
    _install_paxa_model(runtime)
    fake_paxa = tmp_path / "freesrt-paxa.exe"
    fake_paxa.write_bytes(b"MZ")
    monkeypatch.setenv("FREESRT_PAXA_EXE", str(fake_paxa))
    runtime.save_glossary([{"from": "a", "to": "AppSheet"}])

    owned_input = os.path.join(runtime.UPLOAD_FOLDER, "owned.mp3")
    with open(owned_input, "wb") as handle:
        handle.write(b"mp3")

    task_id = runtime.jobs.reserve_transcription()
    job = runtime.jobs.claim("transcription", task_id)
    runtime.jobs.update(
        job,
        status="queued",
        engine="paxa",
        _duration_seconds=5.0,
        _compute_backend="cpu",
        _owns_input=True,
        _source_path=owned_input,
    )

    popen_calls = []

    def fake_popen(command, **kwargs):
        popen_calls.append(command)
        if "ffmpeg" in os.path.basename(command[0]).lower():
            with open(command[-1], "wb") as handle:
                handle.write(b"RIFF")
            return FakePopen(lines=[], returncode=0)
        return FakePopen(lines=["ERROR: simulated cuda gpu error\n"], returncode=2)

    monkeypatch.setattr(workers.subprocess, "Popen", fake_popen)

    workers.transcription_worker(runtime, task_id, owned_input, "paxa-poopeyasr-50m-int8", "th", 2, owns_input=True)

    assert job["status"] == "failed"
    assert "simulated cuda gpu error" in (job.get("error") or "")
    # Must NOT retry with Whisper GPU fallback (only 1 ffmpeg + 1 paxa call)
    assert len(popen_calls) == 2
    assert not os.path.exists(owned_input)
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.wav"))
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.boost.txt"))
    assert not os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt"))


def test_paxa_cancellation_variants_and_idempotent_repeat(make_app, tmp_path, monkeypatch):
    _, runtime, client = make_app()
    _install_paxa_model(runtime)
    fake_paxa = tmp_path / "freesrt-paxa.exe"
    fake_paxa.write_bytes(b"MZ")
    monkeypatch.setenv("FREESRT_PAXA_EXE", str(fake_paxa))
    runtime.save_glossary([{"from": "a", "to": "AppSheet"}])

    # A) Cancel before process start
    t_before = runtime.jobs.reserve_transcription()
    job_before = runtime.jobs.claim("transcription", t_before)
    owned_before = os.path.join(runtime.UPLOAD_FOLDER, "before.mp3")
    with open(owned_before, "wb") as handle:
        handle.write(b"mp3")
    runtime.jobs.update(job_before, status="queued", engine="paxa", _duration_seconds=4.0, _compute_backend="cpu")
    job_before["_cancel_event"].set()

    workers.transcription_worker(runtime, t_before, owned_before, "paxa-poopeyasr-50m-int8", "th", 2, owns_input=True)
    assert job_before["status"] == "cancelled"
    assert not os.path.exists(owned_before)
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{t_before}.boost.txt"))

    # B) Cancel mid-run with terminate_process_tree verified + idempotent repeat cancel
    t_mid = runtime.jobs.reserve_transcription()
    job_mid = runtime.jobs.claim("transcription", t_mid)
    owned_mid = os.path.join(runtime.UPLOAD_FOLDER, "mid.mp3")
    with open(owned_mid, "wb") as handle:
        handle.write(b"mp3")
    runtime.jobs.update(job_mid, status="queued", engine="paxa", _duration_seconds=4.0, _compute_backend="cpu")

    terminated = []
    monkeypatch.setattr(workers, "terminate_process_tree", lambda proc: terminated.append(proc) if proc else None)
    monkeypatch.setattr(transcription_routes, "terminate_process_tree", lambda proc: terminated.append(proc) if proc else None)

    started = threading.Event()
    release = threading.Event()

    def mid_popen(command, **kwargs):
        if "ffmpeg" in os.path.basename(command[0]).lower():
            with open(command[-1], "wb") as handle:
                handle.write(b"RIFF")
            return FakePopen(lines=[], returncode=0)

        def on_line(line):
            started.set()
            release.wait(2.0)

        return FakePopen(lines=["PROGRESS 10\n", "PROGRESS 50\n"], returncode=0, on_line=on_line)

    monkeypatch.setattr(workers.subprocess, "Popen", mid_popen)

    worker_thread = threading.Thread(
        target=workers.transcription_worker,
        args=(runtime, t_mid, owned_mid, "paxa-poopeyasr-50m-int8", "th", 2, True),
    )
    worker_thread.start()
    assert started.wait(2.0)

    c1 = client.post(f"/api/transcribe/{t_mid}/cancel")
    assert c1.status_code == 200
    assert c1.get_json()["status"] == "cancelling"
    release.set()
    worker_thread.join(timeout=3.0)

    assert job_mid["status"] == "cancelled"
    assert terminated, "Expected terminate_process_tree to be called on active sidecar process"
    assert not os.path.exists(owned_mid)
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{t_mid}.wav"))
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{t_mid}.boost.txt"))
    assert not os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, f"{t_mid}.srt"))

    # Idempotent repeat cancel does not alter terminal cancelled state
    c2 = client.post(f"/api/transcribe/{t_mid}/cancel")
    assert c2.status_code == 200
    assert c2.get_json()["status"] == "cancelled"
    assert job_mid["status"] == "cancelled"

    # C) Cancel near completion (after sidecar writes SRT, before commit)
    t_near = runtime.jobs.reserve_transcription()
    job_near = runtime.jobs.claim("transcription", t_near)
    owned_near = os.path.join(runtime.UPLOAD_FOLDER, "near.mp3")
    with open(owned_near, "wb") as handle:
        handle.write(b"mp3")
    runtime.jobs.update(job_near, status="queued", engine="paxa", _duration_seconds=4.0, _compute_backend="cpu")

    def near_popen(command, **kwargs):
        if "ffmpeg" in os.path.basename(command[0]).lower():
            with open(command[-1], "wb") as handle:
                handle.write(b"RIFF")
            return FakePopen(lines=[], returncode=0)
        srt_out = command[command.index("--output") + 1]

        def finish_then_cancel():
            with open(srt_out, "w", encoding="utf-8") as handle:
                handle.write("1\n00:00:00,000 --> 00:00:02,000\nทดสอบ\n")
            job_near["_cancel_event"].set()

        return FakePopen(lines=["PROGRESS 100\n"], returncode=0, on_finish=finish_then_cancel)

    monkeypatch.setattr(workers.subprocess, "Popen", near_popen)

    workers.transcription_worker(runtime, t_near, owned_near, "paxa-poopeyasr-50m-int8", "th", 2, owns_input=True)
    assert job_near["status"] == "cancelled"
    assert not os.path.exists(owned_near)
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{t_near}.wav"))
    assert not os.path.exists(os.path.join(runtime.UPLOAD_FOLDER, f"{t_near}.boost.txt"))
    assert not os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, f"{t_near}.srt"))
    assert not os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, f"{t_near}.original.srt"))



