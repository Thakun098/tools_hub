"""Comprehensive tests for FreeSRT backend fixes and new endpoints."""

from __future__ import annotations

import ctypes
import io
import os
import subprocess
import threading
import time
from ctypes import wintypes
from types import SimpleNamespace

import pytest

from toolshub_free_srt import compute, jobs as jobs_mod, processes, runtime_ops, workers
from toolshub_free_srt.capacity import RenderCapacityEstimate
from toolshub_free_srt.model_catalog import MODELS_INFO
from toolshub_free_srt.routes import transcription as transcription_routes
from toolshub_free_srt.segmentation import SegmentationResult
from toolshub_free_srt.subtitle_style import DEFAULT_SUBTITLE_FONT
from toolshub_free_srt.subtitles import write_srt_atomic


SAMPLE_SRT = (
    "1\n"
    "00:00:00,000 --> 00:00:02,500\n"
    "สวัสดีชาวโลก\n\n"
    "2\n"
    "00:00:03,000 --> 00:00:05,000\n"
    "Hello FreeSRT\n"
)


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


class FakeProcessGroup:
    def __init__(self):
        self.assigned = []

    def assign_process(self, proc):
        self.assigned.append(proc)


class FakePopen:
    def __init__(self, lines=(), returncode=0, pid=4321):
        self.stdout = list(lines)
        self._returncode = returncode
        self.pid = pid
        self._polled = None

    def poll(self):
        return self._polled

    def wait(self, timeout=None):
        self._polled = self._returncode
        return self._returncode

    def kill(self):
        self._polled = -9


# ---------------------------------------------------------------------------
# 1. transcription.py: local-selection retry, CPU threads, hub_tasks reporting
# ---------------------------------------------------------------------------


def test_local_selection_retry_does_not_404(make_app, tmp_path, monkeypatch):
    app, runtime, client = make_app()
    local_audio = tmp_path / "podcast.mp3"
    local_audio.write_bytes(b"ID3" + b"\x00" * 64)
    selection_id = runtime.jobs.add_selection(str(local_audio))

    monkeypatch.setattr(runtime, "probe_media", lambda path, job=None: {
        "duration_seconds": 12.0, "has_video": False, "width": 0, "height": 0,
    })
    monkeypatch.setattr(runtime, "runtime_preflight", lambda whisper_exe=None, job=None: None)
    launched = []
    monkeypatch.setattr(
        transcription_routes, "transcription_worker",
        lambda *args, **kwargs: launched.append(args),
    )

    # First attempt fails because model is not installed yet -> selection_id MUST stay valid!
    res1 = client.post("/api/transcribe/reservations")
    assert res1.status_code == 201
    task_id_1 = res1.get_json()["task_id"]
    resp1 = client.post(
        f"/api/transcribe?task_id={task_id_1}",
        data={"selection_id": selection_id, "model": "ggml-large-v3-turbo.bin"},
    )
    assert resp1.status_code == 400
    assert resp1.get_json()["code"] == "model_not_ready"

    # Install model and retry with the EXACT SAME selection_id -> must NOT 404!
    model_file = os.path.join(runtime.MODEL_FOLDER, "ggml-large-v3-turbo.bin")
    with open(model_file, "wb") as f:
        f.write(b"model-bytes")

    res2 = client.post("/api/transcribe/reservations")
    assert res2.status_code == 201
    task_id_2 = res2.get_json()["task_id"]
    resp2 = client.post(
        f"/api/transcribe?task_id={task_id_2}",
        data={"selection_id": selection_id, "model": "ggml-large-v3-turbo.bin"},
    )
    assert resp2.status_code == 200
    assert resp2.get_json()["status"] == "queued"
    assert runtime.jobs.selection_path(selection_id, consume=False) == str(local_audio)


def test_default_cpu_threads_physical_core_friendly(monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert transcription_routes.default_cpu_threads() == 8
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    assert transcription_routes.default_cpu_threads() == 1
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert transcription_routes.default_cpu_threads() == 2


def test_transcription_reports_hub_tasks_and_cancel_hook(make_app, tmp_path, monkeypatch):
    hub_tasks = FakeHubTasks()
    app, runtime, client = make_app(hub_tasks=hub_tasks)
    local_audio = tmp_path / "clip.wav"
    local_audio.write_bytes(b"RIFF" + b"\x00" * 64)
    selection_id = runtime.jobs.add_selection(str(local_audio))
    with open(os.path.join(runtime.MODEL_FOLDER, "ggml-large-v3-turbo.bin"), "wb") as f:
        f.write(b"m")

    monkeypatch.setattr(runtime, "probe_media", lambda path, job=None: {
        "duration_seconds": 10.0, "has_video": False, "width": 0, "height": 0,
    })
    monkeypatch.setattr(runtime, "runtime_preflight", lambda whisper_exe=None, job=None: None)
    gate = threading.Event()
    monkeypatch.setattr(transcription_routes, "transcription_worker", lambda *a, **kw: gate.wait(0.2))

    task_id = client.post("/api/transcribe/reservations").get_json()["task_id"]
    resp = client.post(
        f"/api/transcribe?task_id={task_id}",
        data={"selection_id": selection_id, "model": "ggml-large-v3-turbo.bin"},
    )
    assert resp.status_code == 200
    assert hub_tasks.events
    last = hub_tasks.events[-1]
    assert last["plugin_id"] == "free_srt"
    assert last["task_id"] == task_id
    assert last["status"] == "running"
    assert callable(last["cancel_callback"])
    # Invoking cancel_callback marks job cancelling
    last["cancel_callback"]()
    assert runtime.jobs.job("transcription", task_id)["_cancel_event"].is_set()
    gate.set()


# ---------------------------------------------------------------------------
# 2. runtime_ops.py: OFN_NOCHANGEDIR and file dialog serialization (409)
# ---------------------------------------------------------------------------


def test_open_file_dialog_includes_ofn_nochangedir():
    dialog, _, _ = runtime_ops.build_windows_open_file_dialog(ctypes, wintypes)
    assert dialog.Flags & runtime_ops.OFN_NOCHANGEDIR == 0x00000008
    assert dialog.Flags & runtime_ops.OFN_EXPLORER
    assert dialog.Flags & runtime_ops.OFN_FILEMUSTEXIST


def test_concurrent_file_dialog_returns_409(make_app):
    app, runtime, client = make_app()
    assert runtime_ops._FILE_DIALOG_LOCK.acquire(blocking=False)
    try:
        resp = client.post("/api/local-selection")
        assert resp.status_code == 409
        assert resp.get_json()["code"] == "file_dialog_busy"
    finally:
        runtime_ops._FILE_DIALOG_LOCK.release()


# ---------------------------------------------------------------------------
# 3. video.py: audio-only /api/media/<task_id> & keep uploaded source for burn-in
# ---------------------------------------------------------------------------


def test_media_endpoint_serves_audio_only_with_range(make_app, tmp_path):
    app, runtime, client = make_app()
    audio_path = tmp_path / "voice.mp3"
    audio_bytes = b"0123456789ABCDEF" * 4
    audio_path.write_bytes(audio_bytes)
    task_id = "audio-task-1"
    write_srt_atomic(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt"), SAMPLE_SRT)
    runtime.jobs.add_completed_transcription(task_id, {
        "id": task_id,
        "status": "completed",
        "srt_filename": f"{task_id}.srt",
        "has_video": False,
        "input_name": "voice.mp3",
        "_source_path": str(audio_path),
        "_owns_input": False,
        "_cancel_event": threading.Event(),
        "_process": None,
    })

    resp = client.get(f"/api/media/{task_id}")
    assert resp.status_code == 200
    assert resp.data == audio_bytes

    range_resp = client.get(f"/api/media/{task_id}", headers={"Range": "bytes=0-9"})
    assert range_resp.status_code == 206
    assert range_resp.data == audio_bytes[:10]


def test_uploaded_video_retained_for_burn_in_without_reupload(make_app, tmp_path, monkeypatch):
    hub_tasks = FakeHubTasks()
    app, runtime, client = make_app(hub_tasks=hub_tasks)
    with open(os.path.join(runtime.MODEL_FOLDER, "ggml-large-v3-turbo.bin"), "wb") as f:
        f.write(b"m")

    monkeypatch.setattr(runtime, "probe_media", lambda path, job=None: {
        "duration_seconds": 10.0, "has_video": True, "width": 1280, "height": 720,
    })
    monkeypatch.setattr(runtime, "runtime_preflight", lambda whisper_exe=None, job=None: None)
    monkeypatch.setattr(workers, "run_ffmpeg_conversion", lambda rt, inp, out, tid: None)

    def fake_whisper(rt, wav, model, out_base, lang, threads, tid):
        write_srt_atomic(out_base + ".srt", SAMPLE_SRT)

    monkeypatch.setattr(workers, "run_whisper_transcription", fake_whisper)
    monkeypatch.setattr(
        runtime, "segment_subtitles",
        lambda cues, language=None: SegmentationResult(cues=cues, issues=[]),
    )

    # Run transcription via uploaded file synchronously by intercepting launch thread
    started_threads = []
    orig_thread = threading.Thread

    class SyncThread:
        def __init__(self, target, args=(), kwargs=None, daemon=True):
            self._target = target
            self._args = args
            self._kwargs = kwargs or {}

        def start(self):
            started_threads.append(self._target.__name__)
            self._target(*self._args, **self._kwargs)

    monkeypatch.setattr("toolshub_free_srt.routes.prestart.threading.Thread", SyncThread)

    task_id = client.post("/api/transcribe/reservations").get_json()["task_id"]
    resp = client.post(
        f"/api/transcribe?task_id={task_id}",
        data={
            "file": (io.BytesIO(b"fake-mp4-data" * 100), "demo_clip.mp4"),
            "model": "ggml-large-v3-turbo.bin",
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    job = runtime.jobs.job("transcription", task_id)
    assert job["status"] == "completed"
    # Uploaded file must still exist on disk and be tracked in _source_path
    assert job["_source_path"] and os.path.isfile(job["_source_path"])
    assert job["_owns_input"] is True

    # Now start video render WITHOUT re-uploading the video file!
    monkeypatch.setattr("toolshub_free_srt.routes.video.ensure_render_capacity", lambda *a, **kw: 10**12)
    render_calls = []
    monkeypatch.setattr("toolshub_free_srt.routes.video.video_render_worker", lambda *a, **kw: render_calls.append(a))

    render_res = client.post(f"/api/video-render/{task_id}/reservations")
    assert render_res.status_code == 201
    render_id = render_res.get_json()["render_id"]
    render_start = client.post(f"/api/video-render/{task_id}?render_id={render_id}", data={})
    assert render_start.status_code == 200
    assert render_calls
    # Render worker received the retained source_path with owns_input=False
    _, got_render_id, got_task_id, got_source_path, got_owns_input = render_calls[0]
    assert got_render_id == render_id
    assert got_task_id == task_id
    assert got_source_path == job["_source_path"]
    assert got_owns_input is False
    # Hub tasks received render queued event
    assert any(e["task_id"] == render_id and e["status"] == "running" for e in hub_tasks.events)


# ---------------------------------------------------------------------------
# 4. workers.py: lock-free tokenization, Thai --prompt, -fa, FFmpeg stderr/ETA/throttle
# ---------------------------------------------------------------------------


def test_publish_subtitles_runs_tokenization_outside_job_lock(make_app, tmp_path, monkeypatch):
    app, runtime, _ = make_app()
    task_id = runtime.jobs.reserve_transcription()
    job = runtime.jobs.claim("transcription", task_id)
    runtime.jobs.update(job, _duration_seconds=5.0, input_name="thai.mp3")
    input_file = tmp_path / "thai.mp3"
    input_file.write_bytes(b"audio")

    monkeypatch.setattr(workers, "run_ffmpeg_conversion", lambda rt, inp, out, tid: None)
    monkeypatch.setattr(
        workers, "run_whisper_transcription",
        lambda rt, wav, model, out_base, lang, threads, tid: write_srt_atomic(out_base + ".srt", SAMPLE_SRT),
    )

    lock_was_free = []

    def check_lock_free(cues, language=None):
        acquired_on_other_thread = []

        def probe():
            got = runtime.jobs.lock.acquire(blocking=False)
            if got:
                runtime.jobs.lock.release()
            acquired_on_other_thread.append(got)

        t = threading.Thread(target=probe)
        t.start()
        t.join(timeout=2)
        lock_was_free.append(bool(acquired_on_other_thread and acquired_on_other_thread[0]))
        return SegmentationResult(cues=cues, issues=[])

    monkeypatch.setattr(runtime, "segment_subtitles", check_lock_free)
    workers.transcription_worker(runtime, task_id, str(input_file), "ggml-large-v3-turbo.bin", "th", 4, owns_input=False)
    assert lock_was_free == [True]
    assert runtime.jobs.job("transcription", task_id)["status"] == "completed"


def test_prepare_whisper_prompt_thai_unicode_and_windows_acp():
    # UTF-8 Windows (ACP 65001) preserves full Thai prompt and cleans control chars
    prompt, skipped = workers.prepare_whisper_prompt(
        "สวัสดี\nFreeSRT,\tกรุงเทพฯ", is_windows=True, acp=65001,
    )
    assert prompt == "สวัสดี FreeSRT, กรุงเทพฯ"
    assert skipped is False

    # POSIX preserves full Thai prompt
    prompt_posix, skipped_posix = workers.prepare_whisper_prompt(
        "สวัสดี, OpenAI", is_windows=False,
    )
    assert prompt_posix == "สวัสดี, OpenAI"
    assert skipped_posix is False

    # UTF-8-capable executable on Windows preserves Thai prompt even on legacy ACP
    prompt_utf8_exe, skipped_utf8_exe = workers.prepare_whisper_prompt(
        "สวัสดี, OpenAI", is_windows=True, acp=1252, supports_utf8_argv=True,
    )
    assert prompt_utf8_exe == "สวัสดี, OpenAI"
    assert skipped_utf8_exe is False

    # Legacy Windows ACP with ANSI binary drops non-ASCII terms cleanly, keeping ASCII terms
    prompt_ansi, skipped_ansi = workers.prepare_whisper_prompt(
        "สวัสดี, OpenAI, กรุงเทพฯ, FreeSRT", is_windows=True, acp=1252, supports_utf8_argv=False,
    )
    assert prompt_ansi == "OpenAI, FreeSRT"
    assert skipped_ansi is True


def test_flash_attention_auto_detected_cached_and_gpu_only(make_app, tmp_path, monkeypatch):
    app, runtime, _ = make_app()
    gpu_exe = tmp_path / "whisper-gpu.exe"
    gpu_exe.write_bytes(b"fake-exe")
    workers._FLASH_ATTN_CACHE.clear()

    probe_calls = []

    def fake_run(cmd, **kwargs):
        probe_calls.append(cmd)
        return subprocess.CompletedProcess(
            cmd, 0, stdout=b"  -fa, --flash-attn [true] enable flash attention\n", stderr=b"",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert workers.supports_flash_attention(runtime, str(gpu_exe)) is True
    assert workers.supports_flash_attention(runtime, str(gpu_exe)) is True
    # Cached: subprocess.run called only once!
    assert len(probe_calls) == 1

    # Verify _run_whisper_process passes -fa on vulkan/cuda but NOT on cpu
    task_id = runtime.jobs.reserve_transcription()
    job = runtime.jobs.claim("transcription", task_id)
    monkeypatch.setattr(runtime, "installed_gpu_runtime", lambda backend: {"executable": str(gpu_exe)})
    monkeypatch.setattr(runtime, "build_initial_prompt", lambda: "")

    seen_cmds = []

    def fake_popen(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        return FakePopen(lines=["progress = 100%\n"], returncode=0)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    workers._run_whisper_process(runtime, job, str(tmp_path / "a.wav"), str(tmp_path / "m.bin"), str(tmp_path / "out"), "th", 4, task_id, "vulkan")
    workers._run_whisper_process(runtime, job, str(tmp_path / "a.wav"), str(tmp_path / "m.bin"), str(tmp_path / "out"), "th", 4, task_id, "cpu")
    assert "-fa" in seen_cmds[0]
    assert "-fa" not in seen_cmds[1]
    assert "--no-gpu" in seen_cmds[1]


def test_ffmpeg_conversion_retains_last_15_stderr_lines(make_app, tmp_path, monkeypatch):
    app, runtime, _ = make_app()
    task_id = runtime.jobs.reserve_transcription()
    job = runtime.jobs.claim("transcription", task_id)
    runtime.jobs.update(job, _duration_seconds=10.0)

    lines = [f"error line {i}\n" for i in range(25)]
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakePopen(lines=lines, returncode=1))

    with pytest.raises(RuntimeError) as exc:
        workers.run_ffmpeg_conversion(runtime, str(tmp_path / "in.mp4"), str(tmp_path / "out.wav"), task_id)
    msg = str(exc.value)
    assert "error line 24" in msg
    assert "error line 10" in msg
    assert "error line 9" not in msg


def test_video_render_fallback_resets_eta_and_throttles_disk_usage(make_app, tmp_path, monkeypatch):
    app, runtime, _ = make_app()
    task_id = "t-render"
    write_srt_atomic(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt"), SAMPLE_SRT)
    runtime.jobs.add_completed_transcription(task_id, {
        "id": task_id, "status": "completed", "srt_filename": f"{task_id}.srt",
        "has_video": True, "input_name": "v.mp4", "_cancel_event": threading.Event(), "_process": None,
    })
    render_id, err = runtime.jobs.reserve_render(task_id)
    assert err is None
    job = runtime.jobs.claim("video_render", render_id, parent_task_id=task_id)
    estimate = RenderCapacityEstimate(
        source_bytes=1000, duration_seconds=10.0, width=1280, height=720,
        estimated_output_bytes=2000, safety_margin_bytes=100, emergency_floor_bytes=100,
        required_free_bytes=2200, method="test",
    )
    runtime.jobs.update(job, _capacity_estimate=estimate, _download_name="v_subtitled.mp4")

    monkeypatch.setattr(workers, "ensure_render_capacity", lambda *a, **kw: 10**12)
    disk_checks = []
    monkeypatch.setattr(workers, "ensure_render_emergency_capacity", lambda *a, **kw: disk_checks.append(1) or 10**12)
    monkeypatch.setattr(workers, "select_video_encoder", lambda exe: "h264_nvenc")
    monkeypatch.setattr(workers, "mark_encoder_failed", lambda exe, enc: None)

    attempt_num = {"n": 0}
    eta_snapshots = []

    def fake_popen(cmd, **kwargs):
        attempt_num["n"] += 1
        if attempt_num["n"] == 1:
            # First attempt (nvenc) sets smoothed ETA, then fails
            job["_eta_smoothed"] = 99.0
            job["_stage_started_at"] = 1.0
            return FakePopen(lines=["out_time_ms=1000000\n"] * 20, returncode=1)
        # Second attempt (libx264): _eta_smoothed must have been reset to None!
        eta_snapshots.append((job.get("_eta_smoothed"), job.get("_stage_started_at")))
        # Write temporary output file so publish_video succeeds
        tmp_out = os.path.join(runtime.OUTPUT_FOLDER, f"{render_id}.tmp.mp4")
        with open(tmp_out, "wb") as f:
            f.write(b"mp4")
        return FakePopen(lines=["out_time_ms=5000000\n"] * 30, returncode=0)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    workers.video_render_worker(runtime, render_id, task_id, str(tmp_path / "v.mp4"), False, DEFAULT_SUBTITLE_FONT, 36)
    assert job["status"] == "completed"
    assert job["video_encoder"] == "libx264"
    # ETA smoothed was reset before libx264 attempt and _stage_started_at refreshed
    assert eta_snapshots[0][0] is None
    assert eta_snapshots[0][1] > 1.0
    # 50 progress lines in <1s across 2 attempts -> at most 2 disk checks (1 per attempt)
    assert len(disk_checks) <= 2


# ---------------------------------------------------------------------------
# 5. jobs.py: bounded eviction (keep last 12) + owned file cleanup
# ---------------------------------------------------------------------------


def test_job_registry_bounded_eviction_cleans_owned_uploads(tmp_path):
    registry = jobs_mod.JobRegistry(max_finished_jobs=12)
    owned_files = []
    local_file = tmp_path / "user_local.mp4"
    local_file.write_bytes(b"keep-me")

    for i in range(15):
        tid = f"task-{i:02d}"
        if i == 0:
            # Non-owned local file should NEVER be deleted on eviction
            source = str(local_file)
            owns = False
        else:
            p = tmp_path / f"upload_{i:02d}.mp4"
            p.write_bytes(b"temp-upload")
            owned_files.append(p)
            source = str(p)
            owns = True
        registry.add_completed_transcription(tid, {
            "id": tid,
            "status": "completed",
            "srt_filename": f"{tid}.srt",
            "_source_path": source,
            "_owns_input": owns,
            "_cancel_event": threading.Event(),
            "_process": None,
        })

    assert len(registry.transcriptions) == 12
    # Oldest 3 (task-00, task-01, task-02) were evicted
    assert "task-00" not in registry.transcriptions
    assert "task-01" not in registry.transcriptions
    assert "task-02" not in registry.transcriptions
    assert "task-03" in registry.transcriptions
    assert "task-14" in registry.transcriptions

    # Non-owned file (task-00) still exists!
    assert local_file.exists()
    # Owned files for evicted jobs (upload_01, upload_02) were removed!
    assert not owned_files[0].exists()  # upload_01
    assert not owned_files[1].exists()  # upload_02
    # Owned files for retained jobs (upload_03..14) still exist!
    assert all(p.exists() for p in owned_files[2:])


# ---------------------------------------------------------------------------
# 6. runtime.py, compute.py, processes.py, app_factory.py
# ---------------------------------------------------------------------------


def test_add_dll_directory_deduplicates_handles(make_app, tmp_path, monkeypatch):
    app, runtime, _ = make_app()
    calls = []
    monkeypatch.setattr(os, "add_dll_directory", lambda d: calls.append(d) or object(), raising=False)

    d1 = str(tmp_path / "bin")
    os.makedirs(d1, exist_ok=True)
    runtime.add_dll_directory(d1)
    runtime.add_dll_directory(d1)
    runtime.add_dll_directory(os.path.join(d1, "."))

    assert len(calls) == 1
    assert len(runtime._dll_directory_handles) == 1


def test_detect_gpu_vendors_ttl_cache_and_force_refresh(monkeypatch):
    monkeypatch.delenv("FREESRT_GPU_VENDOR", raising=False)
    compute._GPU_VENDORS_CACHE = None
    compute._GPU_VENDORS_CACHE_AT = 0.0

    query_calls = []
    monkeypatch.setattr(compute, "_query_windows_gpu_vendors", lambda: query_calls.append(1) or ["nvidia"])

    assert compute.detect_gpu_vendors() == ["nvidia"]
    assert compute.detect_gpu_vendors() == ["nvidia"]
    assert len(query_calls) == 1

    # force_refresh bypasses TTL cache
    assert compute.detect_gpu_vendors(force_refresh=True) == ["nvidia"]
    assert len(query_calls) == 2

    # Both Vulkan and CUDA remain supported in catalog
    assert "vulkan" in compute.GPU_BACKENDS_INFO
    assert "cuda" in compute.GPU_BACKENDS_INFO


def test_process_group_wired_and_assigned(make_app):
    pg = FakeProcessGroup()
    hub_tasks = FakeHubTasks()
    fake_hub_paths = SimpleNamespace(tasks=hub_tasks, process_group=pg)
    app, runtime, _ = make_app(hub_paths=fake_hub_paths)

    assert runtime.hub_tasks is hub_tasks
    assert runtime.process_group is pg

    task_id = runtime.jobs.reserve_transcription()
    job = runtime.jobs.claim("transcription", task_id)
    fake_proc = FakePopen()
    processes.set_active_process(runtime, job, fake_proc)
    assert pg.assigned == [fake_proc]


# ---------------------------------------------------------------------------
# 7. editor.py: export filenames, BOM preview, /api/editor/import, storage & models
# ---------------------------------------------------------------------------


def test_download_filenames_derived_from_input_name_and_preview_strips_bom(make_app):
    app, runtime, client = make_app()
    task_id = "export-task"
    srt_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt")
    # Write with UTF-8 BOM to verify preview strips BOM cleanly
    with open(srt_path, "w", encoding="utf-8-sig") as f:
        f.write(SAMPLE_SRT)

    runtime.jobs.add_completed_transcription(task_id, {
        "id": task_id,
        "status": "completed",
        "srt_filename": f"{task_id}.srt",
        "has_video": False,
        "input_name": "My Interview 2026.mp4",
        "_cancel_event": threading.Event(),
        "_process": None,
    })

    srt_resp = client.get(f"/api/download/{task_id}")
    assert srt_resp.status_code == 200
    assert "My Interview 2026.srt" in srt_resp.headers["Content-Disposition"]

    txt_resp = client.get(f"/api/download/{task_id}/txt")
    assert txt_resp.status_code == 200
    assert "My Interview 2026.txt" in txt_resp.headers["Content-Disposition"]

    preview_resp = client.get(f"/api/preview/{task_id}")
    assert preview_resp.status_code == 200
    content = preview_resp.get_json()["content"]
    assert not content.startswith("\ufeff")
    assert "สวัสดีชาวโลก" in content


def test_direct_srt_import_json_and_multipart_with_selection(make_app, tmp_path, monkeypatch):
    app, runtime, client = make_app()

    # 1. JSON import
    resp = client.post(
        "/api/editor/import",
        json={"content": SAMPLE_SRT, "filename": "lecture_01.srt"},
    )
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["status"] == "completed"
    assert data["input_name"] == "lecture_01.srt"
    assert data["cue_count"] == 2
    assert data["media_available"] is False

    # Can immediately fetch & edit subtitles
    sub_resp = client.get(f"/api/subtitles/{data['task_id']}")
    assert sub_resp.status_code == 200
    assert "Hello FreeSRT" in sub_resp.get_json()["content"]

    # 2. Multipart import with local_selection_id
    media_file = tmp_path / "talk.mp4"
    media_file.write_bytes(b"video-bytes")
    sel_id = runtime.jobs.add_selection(str(media_file))
    monkeypatch.setattr(runtime, "probe_media", lambda path, job=None: {
        "duration_seconds": 42.0, "has_video": True, "width": 1920, "height": 1080,
    })
    resp2 = client.post(
        "/api/editor/import",
        data={
            "srt": (io.BytesIO(SAMPLE_SRT.encode("utf-8-sig")), "talk.srt"),
            "local_selection_id": sel_id,
        },
        content_type="multipart/form-data",
    )
    assert resp2.status_code == 201
    data2 = resp2.get_json()
    assert data2["has_video"] is True
    assert data2["media_available"] is True

    # 3. Invalid SRT returns 400
    bad_resp = client.post("/api/editor/import", json={"content": "not valid srt"})
    assert bad_resp.status_code == 400


def test_storage_summary_delete_model_and_prune_outputs(make_app):
    app, runtime, client = make_app()
    model_name = next(iter(MODELS_INFO.keys()))
    model_path = runtime.model_path(model_name)
    with open(model_path, "wb") as f:
        f.write(b"x" * 1024)

    # Create a fake installed vulkan runtime dir
    vk_dir = os.path.join(runtime.GPU_RUNTIME_FOLDER, "vulkan", compute.GPU_RUNTIME_VERSION)
    os.makedirs(vk_dir, exist_ok=True)
    with open(os.path.join(vk_dir, "whisper-cli.exe"), "wb") as f:
        f.write(b"v" * 2048)

    # Create one referenced output and two orphaned outputs
    active_task = "kept-task"
    write_srt_atomic(os.path.join(runtime.OUTPUT_FOLDER, f"{active_task}.srt"), SAMPLE_SRT)
    runtime.jobs.add_completed_transcription(active_task, {
        "id": active_task, "status": "completed", "srt_filename": f"{active_task}.srt",
        "has_video": False, "input_name": "kept.mp3", "_cancel_event": threading.Event(), "_process": None,
    })
    orphan_mp4 = os.path.join(runtime.OUTPUT_FOLDER, "old_render.mp4")
    orphan_srt = os.path.join(runtime.OUTPUT_FOLDER, "old_sub.srt")
    with open(orphan_mp4, "wb") as f:
        f.write(b"m" * 512)
    with open(orphan_srt, "w", encoding="utf-8") as f:
        f.write(SAMPLE_SRT)

    # Summary check
    summary = client.get("/api/storage/summary").get_json()
    assert summary["models_total_bytes"] == 1024
    assert summary["runtimes_total_bytes"] == 2048
    assert summary["outputs"]["file_count"] == 3
    assert summary["outputs"]["prunable_count"] == 2

    # Refuse DELETE /api/models/<filename> with 409 when active transcription uses it
    active_tid = runtime.jobs.reserve_transcription()
    active_job = runtime.jobs.claim("transcription", active_tid)
    runtime.jobs.update(active_job, _model_filename=model_name, status="transcribing")
    busy_del = client.delete(f"/api/models/{model_name}")
    assert busy_del.status_code == 409
    assert busy_del.get_json()["code"] == "model_in_use"
    assert os.path.isfile(model_path)

    # Once job finishes, DELETE succeeds
    runtime.jobs.finish_prestart(active_job, "completed")
    ok_del = client.delete(f"/api/models/{model_name}")
    assert ok_del.status_code == 200
    assert ok_del.get_json()["deleted"] is True
    assert ok_del.get_json()["freed_bytes"] == 1024
    assert not os.path.exists(model_path)

    # Prune outputs deletes orphans but preserves referenced task SRT
    prune_resp = client.post("/api/storage/prune-outputs")
    assert prune_resp.status_code == 200
    prune_data = prune_resp.get_json()
    assert prune_data["deleted_count"] == 2
    assert not os.path.exists(orphan_mp4)
    assert not os.path.exists(orphan_srt)
    assert os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, f"{active_task}.srt"))
