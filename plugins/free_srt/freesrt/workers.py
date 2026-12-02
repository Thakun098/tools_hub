"""Background worker implementations for downloads, transcription, and rendering.

Workers receive the Runtime that owns their paths and mutable job state. Stateless
process, file, diagnostic, and subtitle helpers are imported from their modules.
"""

import hashlib
import os
import shutil
import tempfile
import requests
import subprocess
from .jobs import JobCancelled, check_cancelled
from .processes import process_options, runtime_environment, set_active_process, terminate_process_tree
from .diagnostics import append_public_log, redact_diagnostic
from .files import safe_remove
from .subtitles import parse_srt, serialize_srt, write_srt_atomic
from .runtime_policy import extract_runtime_archive
from .compute import is_gpu_error
from .capacity import RenderCapacityError, ensure_render_capacity, ensure_render_emergency_capacity
from .subtitle_style import build_subtitle_filter


def download_model_worker(runtime, filename):
    job = runtime.downloads[filename]
    destination = os.path.join(runtime.MODEL_FOLDER, filename)
    temporary = destination + ".tmp"
    response = None
    try:
        response = requests.get(runtime.MODELS_INFO[filename]["url"], stream=True, timeout=(10, 30))
        response.raise_for_status()
        with runtime.state_lock:
            job["_response"] = response
            job["total_bytes"] = int(response.headers.get("content-length", 0))
        downloaded = 0
        with open(temporary, "wb") as model_file:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                check_cancelled(job)
                if chunk:
                    model_file.write(chunk)
                    downloaded += len(chunk)
                    with runtime.state_lock:
                        job["bytes_downloaded"] = downloaded
                        total = job["total_bytes"]
                        job["progress"] = int(downloaded * 100 / total) if total else 0
        with runtime.state_lock:
            check_cancelled(job)
            os.replace(temporary, destination)
            job.update(status="completed", progress=100)
    except JobCancelled:
        safe_remove(temporary)
        with runtime.state_lock:
            job.update(status="cancelled", progress=0, error=None)
    except Exception as error:
        safe_remove(temporary)
        with runtime.state_lock:
            if job["_cancel_event"].is_set():
                job.update(status="cancelled", progress=0, error=None)
            else:
                job.update(status="failed", error=str(error))
    finally:
        if response is not None:
            response.close()
        with runtime.state_lock:
            job["_response"] = None


def probe_gpu_backend(runtime, backend):
    installed = runtime.installed_gpu_runtime(backend)
    if not installed:
        return False, "ยังไม่ได้ติดตั้ง GPU runtime"
    executable = installed["executable"]
    try:
        result = subprocess.run(
            [executable, "-h"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=runtime_environment(runtime, executable),
            cwd=os.path.dirname(executable) or None, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    output = b""
    for value in (result.stderr, result.stdout):
        if isinstance(value, bytes):
            output += value
        elif value:
            output += str(value).encode("utf-8", errors="ignore")
    detail = output.decode("utf-8", errors="ignore").strip()
    if result.returncode != 0:
        return False, detail[-500:] or f"process returned {result.returncode}"
    normalized = detail.lower()
    backend_markers = {
        "cuda": ("loaded cuda backend", "ggml_cuda", "cuda devices"),
        "vulkan": ("ggml_vulkan: found", "loaded vulkan backend", "vulkan devices"),
    }
    if any(marker in normalized for marker in backend_markers.get(backend, ())):
        return True, None
    backend_name = "NVIDIA CUDA" if backend == "cuda" else "Vulkan"
    return False, f"เปิด {backend_name} runtime ได้ แต่ไม่พบอุปกรณ์หรือ driver ที่พร้อมใช้งาน"


def download_gpu_worker(runtime, backend):
    job = runtime.gpu_downloads[backend]
    info = runtime.GPU_BACKENDS_INFO.get(backend)
    response = None
    archive_path = None
    staging = None
    try:
        if not info:
            raise ValueError("ไม่รองรับ GPU backend ที่เลือก")
        if not info.get("url"):
            raise RuntimeError("ยังไม่ได้ตั้งค่า URL ของ GPU runtime สำหรับรุ่นนี้")
        version_root = os.path.join(runtime.GPU_RUNTIME_FOLDER, backend, info["version"])
        os.makedirs(os.path.dirname(version_root), exist_ok=True)
        if runtime.installed_gpu_runtime(backend):
            with runtime.state_lock:
                job.update(status="completed", progress=100, error=None)
            return
        archive_path = os.path.join(os.path.dirname(version_root), f"{info['version']}.zip.tmp")
        response = requests.get(info["url"], stream=True, timeout=(10, 60))
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        with runtime.state_lock:
            job["_response"] = response
            job["total_bytes"] = total
        downloaded = 0
        with open(archive_path, "wb") as archive:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                check_cancelled(job)
                if chunk:
                    archive.write(chunk)
                    downloaded += len(chunk)
                    with runtime.state_lock:
                        job["bytes_downloaded"] = downloaded
                        job["progress"] = int(downloaded * 100 / total) if total else 0
        expected_hash = str(info.get("sha256") or "").lower()
        if expected_hash:
            digest = hashlib.sha256()
            with open(archive_path, "rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest().lower() != expected_hash:
                raise RuntimeError("ตรวจสอบ checksum ของ GPU runtime ไม่ผ่าน")
        staging = tempfile.mkdtemp(prefix=".gpu-runtime-", dir=os.path.dirname(version_root))
        extract_runtime_archive(archive_path, backend, staging)
        with runtime.state_lock:
            check_cancelled(job)
            if os.path.exists(version_root):
                shutil.rmtree(version_root)
            os.replace(staging, version_root)
            staging = None
            job.update(status="completed", progress=100, error=None)
    except JobCancelled:
        with runtime.state_lock:
            job.update(status="cancelled", progress=0, error=None)
    except Exception as error:
        with runtime.state_lock:
            if job["_cancel_event"].is_set():
                job.update(status="cancelled", progress=0, error=None)
            else:
                job.update(status="failed", error=str(error))
    finally:
        if response is not None:
            response.close()
        safe_remove(archive_path)
        if staging:
            shutil.rmtree(staging, ignore_errors=True)
        with runtime.state_lock:
            job["_response"] = None

def run_ffmpeg_conversion(runtime, input_path, output_path, task_id):
    job = runtime.transcriptions[task_id]
    check_cancelled(job)
    duration = max(float(job.get("_duration_seconds") or 0), 0.001)
    with runtime.state_lock:
        runtime.begin_timed_stage(job, "converting")
        job["progress"] = 0
        job["logs"].append("กำลังแปลงเสียงเป็น WAV 16 kHz mono ด้วย FFmpeg...")
    command = [
        runtime.FFMPEG_EXE, "-y", "-hide_banner", "-loglevel", "error", "-i", input_path,
        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
        "-progress", "pipe:1", "-nostats", output_path,
    ]
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="ignore", env=runtime_environment(runtime, runtime.FFMPEG_EXE),
        cwd=os.path.dirname(runtime.FFMPEG_EXE) or None, **process_options(),
    )
    set_active_process(runtime, job, process)
    try:
        progress_lines = iter(process.stdout or [])
    except TypeError:
        progress_lines = iter(())
    for raw_line in progress_lines:
        check_cancelled(job)
        line = raw_line.strip()
        if line.startswith("out_time_ms="):
            try:
                converted_seconds = int(line.split("=", 1)[1]) / 1_000_000
                fraction = min(1, converted_seconds / duration)
                with runtime.state_lock:
                    job["progress"] = min(14, max(0, int(fraction * 15)))
                    runtime.update_eta(job, fraction)
            except ValueError:
                pass
    return_code = process.wait()
    with runtime.state_lock:
        job["_process"] = None
    check_cancelled(job)
    if return_code != 0:
        raise RuntimeError("FFmpeg ไม่สามารถแปลงไฟล์นี้ได้ กรุณาตรวจว่าไฟล์มีแทร็กเสียง")
    with runtime.state_lock:
        job["progress"] = 15
        job["eta_seconds"] = None
        job["logs"].append("FFmpeg แปลงไฟล์เสร็จแล้ว")


def parse_whisper_progress(runtime, line, job):
    raw_percent = None
    if "progress =" in line:
        value = line.split("progress =", 1)[1].strip().split("%", 1)[0]
        if value.isdigit():
            raw_percent = int(value)
    if raw_percent is None:
        for word in line.split():
            value = word.rstrip("%")
            if word.endswith("%") and value.isdigit():
                raw_percent = int(value)
                break
    if raw_percent is not None:
        fraction = min(1, max(0, raw_percent) / 100)
        job["progress"] = min(95, 15 + int(fraction * 80))
        runtime.update_eta(job, fraction)


# STATUS_ILLEGAL_INSTRUCTION on Windows (0xC000001D = 3221225501) as unsigned 32-bit integer.
# Occurs when ggml-cpu-cascadelake/skylakex/icelake/cannonlake DLLs execute AVX-512
# instructions on CPUs or environments that do not support the instruction set.
# Python subprocess may return the unsigned value (3221225501) on Windows or the
# signed two's-complement value (-1073741795) on POSIX-emulated environments.
_STATUS_ILLEGAL_INSTRUCTION = 0xC000001D  # 3221225501 unsigned


def _relative_to(base, path):
    """Return path relative to base if possible, otherwise return path unchanged."""
    try:
        return os.path.relpath(path, base)
    except ValueError:
        # relpath raises ValueError on Windows when paths are on different drives.
        return path


def _run_whisper_process(runtime, job, wav_path, model_path, output_base, language, threads, task_id, backend):
    if backend == "cpu":
        executable = runtime.WHISPER_EXE
    else:
        gpu_runtime = runtime.installed_gpu_runtime(backend)
        if not gpu_runtime:
            raise RuntimeError(f"GPU backend {backend} ยังไม่พร้อมใช้งาน")
        executable = gpu_runtime["executable"]

    # Run whisper from APP_DIR so that model/wav/output paths passed in argv
    # are short relative ASCII-only strings, avoiding ANSI code-page mangling
    # of Thai or other non-ASCII characters that appear in the installation
    # directory name on the user's machine.
    app_dir = runtime.APP_DIR
    rel_model = _relative_to(app_dir, model_path)
    rel_wav = _relative_to(app_dir, wav_path)
    rel_output_base = _relative_to(app_dir, output_base)

    command = [
        executable, "-m", rel_model, "-f", rel_wav, "-osrt", "-of", rel_output_base,
        "-l", language, "-t", str(threads), "-pp", "--max-len", "35", "--split-on-word",
    ]
    if backend == "cpu":
        command.append("--no-gpu")
    initial_prompt = runtime.build_initial_prompt()
    if initial_prompt:
        command.extend(["--prompt", initial_prompt])
    label = "CPU" if backend == "cpu" else ("NVIDIA CUDA" if backend == "cuda" else "Vulkan")
    with runtime.state_lock:
        runtime.begin_timed_stage(job, "transcribing")
        job["progress"] = 15
        job["compute_backend"] = backend
        job["logs"].append(f"กำลังถอดเสียงด้วย {label}...")
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="ignore", env=runtime_environment(runtime, executable),
            cwd=app_dir, **process_options(),
        )
    except OSError as error:
        if backend != "cpu":
            raise RuntimeError(f"GPU backend {backend} เปิดใช้งานไม่ได้: {error}") from error
        raise RuntimeError(f"เปิด whisper.cpp ไม่ได้: {error}") from error
    set_active_process(runtime, job, process)
    output_lines = []
    try:
        for raw_line in process.stdout or []:
            check_cancelled(job)
            line = raw_line.strip()
            if line:
                output_lines.append(line)
                with runtime.state_lock:
                    append_public_log(job, line)
                    parse_whisper_progress(runtime, line, job)
        return_code = process.wait()
    finally:
        with runtime.state_lock:
            job["_process"] = None
    check_cancelled(job)
    if return_code != 0:
        # Detect STATUS_ILLEGAL_INSTRUCTION: ggml loaded an AVX-512 CPU backend DLL
        # (cascadelake / skylakex / icelake / cannonlake) on a CPU that does not
        # support those instructions.  Return code is the unsigned 32-bit value of
        # 0xC000001D on Windows, or -1073741795 as a signed integer.
        unsigned_code = return_code & 0xFFFFFFFF
        if unsigned_code == _STATUS_ILLEGAL_INSTRUCTION or return_code == _STATUS_ILLEGAL_INSTRUCTION:
            raise RuntimeError(
                "whisper.cpp หยุดทำงานเพราะ CPU ของเครื่องนี้ไม่รองรับชุดคำสั่ง AVX-512 "
                "ที่ใช้ใน ggml CPU backend \n"
                "วิธีแก้ไข: ลบไฟล์ ggml-cpu-cascadelake.dll, ggml-cpu-skylakex.dll, "
                "ggml-cpu-icelake.dll และ ggml-cpu-cannonlake.dll "
                "ออกจากโฟลเดอร์ bin/Release แล้วลองใหม่อีกครั้ง"
            )
        # Build a useful error summary.
        # whisper.cpp exits with code 2 for BOTH argument errors AND "input file not found".
        # When a file is missing it prints the error on lines 2-3 then dumps the full --help
        # (73+ lines).  Taking only the tail [-500:] hides the real error and shows only the
        # VAD help section.  Instead: extract explicit "error:" lines first, then fall back to
        # the first few lines of output so the real message is always visible.
        error_lines = [l for l in output_lines if l.lower().startswith("error:")]
        if error_lines:
            detail = "\n".join(error_lines)
        else:
            # No explicit error: lines – show head + tail of output.
            head = output_lines[:5]
            tail = output_lines[-5:] if len(output_lines) > 10 else []
            detail = "\n".join(head + (["..."] if tail else []) + tail)
        if backend != "cpu":
            raise RuntimeError(f"GPU backend {backend} ล้มเหลว: {detail or 'process returned ' + str(return_code)}")
        raise RuntimeError(f"whisper.cpp หยุดทำงานด้วยรหัส {return_code}: {detail or 'ไม่มีข้อมูลเพิ่มเติม'}")


def run_whisper_transcription(runtime, wav_path, model_path, output_base, language, threads, task_id):
    job = runtime.transcriptions[task_id]
    check_cancelled(job)
    backend = job.get("_compute_backend", "cpu")
    try:
        _run_whisper_process(
            runtime, job, wav_path, model_path, output_base, language, threads, task_id, backend,
        )
    except JobCancelled:
        raise
    except Exception as error:
        if backend == "cpu" or not is_gpu_error(error):
            raise
        safe_remove(output_base + ".srt")
        with runtime.state_lock:
            check_cancelled(job)
            job["_compute_backend"] = "cpu"
            job["compute_backend"] = "cpu"
            job["used_cpu_fallback"] = True
            job["fallback_reason"] = "GPU ใช้งานไม่ได้ จึงกลับไปใช้ CPU"
            append_public_log(job, error)
            job["logs"].append("กำลังลองใหม่ด้วย CPU...")
        _run_whisper_process(
            runtime, job, wav_path, model_path, output_base, language, threads, task_id, "cpu",
        )

def transcription_worker(runtime, task_id, input_path, model_filename, language, threads, owns_input=True):
    job = runtime.transcriptions[task_id]
    wav_path = os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.wav")
    output_base = os.path.join(runtime.OUTPUT_FOLDER, task_id)
    srt_path = output_base + ".srt"
    try:
        run_ffmpeg_conversion(runtime, input_path, wav_path, task_id)
        run_whisper_transcription(
            runtime, wav_path, os.path.join(runtime.MODEL_FOLDER, model_filename),
            output_base, language, threads, task_id,
        )
        if not os.path.exists(srt_path) and job.get("_compute_backend") != "cpu":
            with runtime.state_lock:
                check_cancelled(job)
                job["_compute_backend"] = "cpu"
                job["compute_backend"] = "cpu"
                job["used_cpu_fallback"] = True
                job["fallback_reason"] = "GPU ไม่สร้างไฟล์ SRT จึงกลับไปใช้ CPU"
                job["logs"].append("GPU ไม่ได้สร้างไฟล์ SRT กำลังลองใหม่ด้วย CPU...")
            run_whisper_transcription(
                runtime, wav_path, os.path.join(runtime.MODEL_FOLDER, model_filename),
                output_base, language, threads, task_id,
            )
        with runtime.state_lock:
            check_cancelled(job)
            if not os.path.exists(srt_path):
                raise RuntimeError("ถอดเสียงเสร็จแล้วแต่ไม่พบไฟล์ SRT")
            with open(srt_path, "r", encoding="utf-8-sig") as generated_srt:
                generated_content = generated_srt.read()
            try:
                generated_cues = parse_srt(generated_content)
            except ValueError as validation_error:
                if "must end after it starts" not in str(validation_error):
                    raise
                generated_cues = parse_srt(generated_content, repair_invalid_ranges=True)
                job["logs"].append("Repaired zero-duration timestamp from Whisper before segmentation")
            raw_original = serialize_srt(generated_cues)
            write_srt_atomic(
                os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt"),
                raw_original,
            )
            segmentation = runtime.segment_subtitles(generated_cues, language=language)
            if not segmentation.cues:
                raise RuntimeError("Subtitle segmentation produced no cues")
            job["segmentation_issues"] = segmentation.issues
            for issue in segmentation.issues:
                job["logs"].append(
                    f"{issue['code']}: cue {issue['cue_index'] + 1} — {issue['message']}"
                )
            write_srt_atomic(srt_path, serialize_srt(segmentation.cues))
            job.update(status="completed", progress=100, eta_seconds=0, srt_filename=f"{task_id}.srt")
    except JobCancelled:
        safe_remove(srt_path)
        with runtime.state_lock:
            job.update(status="cancelled", error=None, srt_filename=None)
            job["logs"].append("ยกเลิกงานและลบไฟล์ชั่วคราวแล้ว")
    except Exception as error:
        safe_remove(srt_path)
        with runtime.state_lock:
            if job["_cancel_event"].is_set():
                job.update(status="cancelled", error=None, srt_filename=None)
                job["logs"].append("ยกเลิกงานและลบไฟล์ชั่วคราวแล้ว")
            else:
                safe_error = redact_diagnostic(error, job)
                job.update(status="failed", error=safe_error, srt_filename=None)
                append_public_log(job, f"ERROR: {error}")
    finally:
        terminate_process_tree(job.get("_process"))
        with runtime.state_lock:
            job["_process"] = None
        if owns_input:
            safe_remove(input_path)
        safe_remove(wav_path)


def video_render_worker(runtime, render_id, task_id, input_path, owns_input, font_key, font_size, outline_width=2, background=True, shadow_depth=0, position="bottom", margin_v=48):
    job = runtime.video_renders[render_id]
    output_path = os.path.join(runtime.OUTPUT_FOLDER, f"{render_id}.mp4")
    temporary_path = os.path.join(runtime.OUTPUT_FOLDER, f"{render_id}.tmp.mp4")
    subtitle_path = job.get("_subtitle_path")
    try:
        check_cancelled(job)
        capacity_estimate = job.get("_capacity_estimate")
        if capacity_estimate is None:
            raise RenderCapacityError(
                "render_capacity_unknown", "Render capacity was not admitted before execution.",
            )
        ensure_render_capacity(runtime.OUTPUT_FOLDER, capacity_estimate)
        subtitle_filename = os.path.basename(subtitle_path or runtime.transcriptions[task_id]["srt_filename"])
        subtitle_filter = build_subtitle_filter(
            subtitle_filename, font_key, font_size, outline_width,
            background, shadow_depth, position, margin_v,
        )
        duration = max(float(capacity_estimate.duration_seconds), 0.001)
        with runtime.state_lock:
            check_cancelled(job)
            runtime.begin_timed_stage(job, "rendering")
            job["logs"].append("กำลังสร้างวิดีโอ MP4 และฝังคำบรรยายด้วย FFmpeg...")
        command = [
            runtime.FFMPEG_EXE, "-y", "-hide_banner", "-loglevel", "error", "-i", input_path,
            "-vf", subtitle_filter, "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", temporary_path,
        ]
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="ignore", env=runtime_environment(runtime, runtime.FFMPEG_EXE),
            cwd=runtime.OUTPUT_FOLDER, **process_options(),
        )
        with runtime.state_lock:
            job["_process"] = process
        if job["_cancel_event"].is_set():
            terminate_process_tree(process)
            raise JobCancelled()
        for raw_line in process.stdout or []:
            check_cancelled(job)
            ensure_render_emergency_capacity(
                runtime.OUTPUT_FOLDER, capacity_estimate.emergency_floor_bytes,
            )
            line = raw_line.strip()
            if line.startswith("out_time_ms="):
                try:
                    elapsed_seconds = int(line.split("=", 1)[1]) / 1_000_000
                    with runtime.state_lock:
                        fraction = min(1, max(0, elapsed_seconds / duration))
                        job["progress"] = min(99, max(0, int(fraction * 100)))
                        runtime.update_eta(job, fraction)
                except ValueError:
                    pass
            elif line and not line.startswith(("frame=", "fps=", "stream_", "bitrate=", "total_size=", "out_time_", "dup_frames=", "drop_frames=", "speed=", "progress=")):
                with runtime.state_lock:
                    append_public_log(job, line)
        return_code = process.wait()
        with runtime.state_lock:
            job["_process"] = None
            check_cancelled(job)
            if return_code != 0 or not os.path.exists(temporary_path):
                raise RuntimeError("FFmpeg ไม่สามารถสร้างวิดีโอพร้อมซับได้")
            os.replace(temporary_path, output_path)
            job.update(status="completed", progress=100, eta_seconds=0, video_filename=f"{render_id}.mp4")
            job["logs"].append("สร้างวิดีโอพร้อมซับเสร็จแล้ว")
    except JobCancelled:
        safe_remove(temporary_path)
        with runtime.state_lock:
            job.update(status="cancelled", error=None, video_filename=None)
            job["logs"].append("ยกเลิกการสร้างวิดีโอและลบไฟล์ชั่วคราวแล้ว")
    except Exception as error:
        safe_remove(temporary_path)
        with runtime.state_lock:
            if job["_cancel_event"].is_set():
                job.update(status="cancelled", error=None, video_filename=None)
                job["logs"].append("ยกเลิกการสร้างวิดีโอและลบไฟล์ชั่วคราวแล้ว")
            else:
                safe_error = redact_diagnostic(error, job)
                job.update(status="failed", error=safe_error, video_filename=None)
                append_public_log(job, f"ERROR: {error}")
    finally:
        terminate_process_tree(job.get("_process"))
        with runtime.state_lock:
            job["_process"] = None
        if owns_input:
            safe_remove(input_path)
        if subtitle_path:
            safe_remove(subtitle_path)
        safe_remove(temporary_path)
