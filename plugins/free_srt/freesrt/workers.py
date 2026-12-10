"""Background workers for transcription and video rendering.

Workers receive the Runtime that owns their paths and mutable job state. Stateless
process, file, diagnostic, and subtitle helpers are imported from their modules.
"""

import ctypes
import os
import re
import subprocess
import threading
import time
import unicodedata
from collections import deque
from .jobs import JobCancelled, check_cancelled
from .processes import process_options, runtime_environment, set_active_process, terminate_process_tree
from .encoders import ENCODERS, mark_encoder_failed, select_video_encoder
from .diagnostics import redact_diagnostic
from .engines import model_engine
from .files import safe_remove
from .subtitles import parse_srt, serialize_srt, space_thai_latin_boundaries, write_srt_atomic
from .compute import is_gpu_error
from .capacity import RenderCapacityError, ensure_render_capacity, ensure_render_emergency_capacity
from .subtitle_style import build_subtitle_filter


TRANSCRIPTION_CANCELLED = {"status": "cancelled", "error": None, "srt_filename": None}
RENDER_CANCELLED = {"status": "cancelled", "error": None, "video_filename": None}
TRANSCRIPTION_CANCEL_LOG = "ยกเลิกงานและลบไฟล์ชั่วคราวแล้ว"
RENDER_CANCEL_LOG = "ยกเลิกการสร้างวิดีโอและลบไฟล์ชั่วคราวแล้ว"

_FFMPEG_PROGRESS_PREFIXES = (
    "frame=", "fps=", "stream_", "bitrate=", "total_size=", "out_time_",
    "out_time=", "dup_frames=", "drop_frames=", "speed=", "progress=",
)

_FLASH_ATTN_LOCK = threading.Lock()
_FLASH_ATTN_CACHE = {}

_UTF8_ARGV_LOCK = threading.Lock()
_UTF8_ARGV_CACHE = {}


def _hub_cancel_transcription(runtime, task_id):
    def _cancel():
        status, process = runtime.jobs.cancel("transcription", task_id)
        terminate_process_tree(process)
        if status == "cancelled":
            job = runtime.jobs.job("transcription", task_id) or {}
            runtime.report_hub_task(
                task_id,
                title=job.get("input_name") or "Transcription",
                stage="cancelled",
                status="cancelled",
                progress=job.get("progress", 0),
                eta_seconds=None,
            )
    return _cancel


def _hub_cancel_render(runtime, render_id):
    def _cancel():
        status, process = runtime.jobs.cancel("video_render", render_id)
        terminate_process_tree(process)
        if status == "cancelled":
            job = runtime.jobs.job("video_render", render_id) or {}
            runtime.report_hub_task(
                render_id,
                title=job.get("_download_name") or "Video Render",
                stage="cancelled",
                status="cancelled",
                progress=job.get("progress", 0),
                eta_seconds=None,
            )
    return _cancel


def _report_transcription_task(runtime, task_id, job, *, status=None, stage=None):
    job_status = stage or job.get("status") or "queued"
    hub_status = status or (job_status if job_status in ("completed", "failed", "cancelled") else "running")
    runtime.report_hub_task(
        task_id,
        title=job.get("input_name") or "Transcription",
        stage=job_status,
        status=hub_status,
        progress=job.get("progress", 0),
        eta_seconds=job.get("eta_seconds"),
        cancel_callback=None if hub_status in ("completed", "failed", "cancelled") else _hub_cancel_transcription(runtime, task_id),
    )


def _report_render_task(runtime, render_id, job, *, status=None, stage=None):
    job_status = stage or job.get("status") or "queued"
    hub_status = status or (job_status if job_status in ("completed", "failed", "cancelled") else "running")
    runtime.report_hub_task(
        render_id,
        title=job.get("_download_name") or "Video Render",
        stage=job_status,
        status=hub_status,
        progress=job.get("progress", 0),
        eta_seconds=job.get("eta_seconds"),
        cancel_callback=None if hub_status in ("completed", "failed", "cancelled") else _hub_cancel_render(runtime, render_id),
    )


def _executable_cache_key(executable):
    try:
        stat = os.stat(executable)
        return (os.path.normcase(os.path.abspath(executable)), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return (os.path.normcase(os.path.abspath(executable)), None, None)


def supports_flash_attention(runtime, executable):
    """Probe whether ``executable`` advertises ``-fa`` / ``--flash-attn`` (cached per binary)."""
    if not executable:
        return False
    key = _executable_cache_key(executable)
    with _FLASH_ATTN_LOCK:
        if key in _FLASH_ATTN_CACHE:
            return _FLASH_ATTN_CACHE[key]
    supported = False
    try:
        result = subprocess.run(
            [executable, "-h"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=runtime_environment(runtime, executable),
            cwd=os.path.dirname(executable) or None,
            timeout=10,
            check=False,
            **process_options(),
        )
        raw = b""
        for stream in (result.stdout, result.stderr):
            if isinstance(stream, bytes):
                raw += stream
            elif stream:
                raw += str(stream).encode("utf-8", errors="ignore")
        text = raw.decode("utf-8", errors="ignore").lower()
        supported = ("--flash-attn" in text) or bool(re.search(r"(?:^|\s)-fa(?:\s|,|$)", text))
    except (OSError, subprocess.SubprocessError):
        supported = False
    with _FLASH_ATTN_LOCK:
        _FLASH_ATTN_CACHE[key] = supported
    return supported


def _get_windows_acp():
    if os.name != "nt":
        return 65001
    try:
        return int(ctypes.windll.kernel32.GetACP())
    except Exception:
        return 0


def _executable_supports_utf8_argv(executable):
    if not executable or not os.path.isfile(executable):
        return False
    key = _executable_cache_key(executable)
    with _UTF8_ARGV_LOCK:
        if key in _UTF8_ARGV_CACHE:
            return _UTF8_ARGV_CACHE[key]
    supported = False
    try:
        with open(executable, "rb") as binary:
            data = binary.read()
        supported = (b"activeCodePage" in data) or (b"CommandLineToArgvW" in data) or (b"GetCommandLineW" in data)
    except OSError:
        supported = False
    with _UTF8_ARGV_LOCK:
        _UTF8_ARGV_CACHE[key] = supported
    return supported


def prepare_whisper_prompt(prompt, *, executable=None, is_windows=None, acp=None, supports_utf8_argv=None):
    """Normalize glossary prompt and guard against Windows ANSI argv mangling.

    Returns ``(prepared_prompt, skipped_non_ascii)``.
    """
    if not prompt:
        return "", False
    cleaned = unicodedata.normalize("NFC", str(prompt))
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:1000]
    if not cleaned:
        return "", False
    if cleaned.isascii():
        return cleaned, False

    windows = (os.name == "nt") if is_windows is None else bool(is_windows)
    if not windows:
        return cleaned, False

    code_page = _get_windows_acp() if acp is None else int(acp)
    utf8_ok = (code_page == 65001) or (
        _executable_supports_utf8_argv(executable) if supports_utf8_argv is None else bool(supports_utf8_argv)
    )
    if utf8_ok:
        return cleaned, False

    # On non-UTF-8 Windows code pages with an ANSI whisper-cli.exe, non-ASCII argv
    # characters become '????' or invalid UTF-8 bytes, which degrades transcription.
    # Keep ASCII terms and signal that non-ASCII terms were skipped.
    ascii_terms = [term.strip() for term in cleaned.split(",") if term.strip() and term.strip().isascii()]
    return ", ".join(ascii_terms)[:1000], True


def cpu_fallback(reason):
    return {
        "_compute_backend": "cpu", "compute_backend": "cpu",
        "used_cpu_fallback": True, "fallback_reason": reason,
    }


def run_ffmpeg_conversion(runtime, input_path, output_path, task_id):
    jobs = runtime.jobs
    job = jobs.job("transcription", task_id)
    check_cancelled(job)
    duration = max(float(job.get("_duration_seconds") or 0), 0.001)
    jobs.begin_stage(job, "converting", progress=0, log="กำลังแปลงเสียงเป็น WAV 16 kHz mono ด้วย FFmpeg...")
    _report_transcription_task(runtime, task_id, job)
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
    stderr_tail = deque(maxlen=15)
    last_reported = -1
    for raw_line in progress_lines:
        check_cancelled(job)
        line = raw_line.strip()
        if line.startswith("out_time_ms="):
            try:
                converted_seconds = int(line.split("=", 1)[1]) / 1_000_000
                fraction = min(1, converted_seconds / duration)
                pct = min(14, max(0, int(fraction * 15)))
                jobs.progress(job, pct, fraction)
                if pct != last_reported:
                    last_reported = pct
                    _report_transcription_task(runtime, task_id, job)
            except ValueError:
                pass
        elif line and not line.startswith(_FFMPEG_PROGRESS_PREFIXES):
            stderr_tail.append(line)
    return_code = process.wait()
    jobs.clear_process(job)
    check_cancelled(job)
    if return_code != 0:
        detail = "\n".join(stderr_tail)
        if detail:
            raise RuntimeError(f"FFmpeg ไม่สามารถแปลงไฟล์นี้ได้: {detail}")
        raise RuntimeError("FFmpeg ไม่สามารถแปลงไฟล์นี้ได้ กรุณาตรวจว่าไฟล์มีแทร็กเสียง")
    jobs.update(job, progress=15, eta_seconds=None)
    jobs.log(job, "FFmpeg แปลงไฟล์เสร็จแล้ว")
    _report_transcription_task(runtime, task_id, job)


def transcription_stage_progress(fraction):
    """Map an engine's 0..1 progress onto the job's 15..95 transcription band."""
    return min(95, 15 + int(fraction * 80))


whisper_stage_progress = transcription_stage_progress


def parse_whisper_progress(line):
    """Return whisper's progress in a line as a 0..1 fraction, or None."""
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
    if raw_percent is None:
        return None
    return min(1, max(0, raw_percent) / 100)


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
    elif supports_flash_attention(runtime, executable):
        command.append("-fa")
    raw_prompt = runtime.build_initial_prompt()
    initial_prompt, skipped_non_ascii = prepare_whisper_prompt(raw_prompt, executable=executable)
    if initial_prompt:
        command.extend(["--prompt", initial_prompt])
    label = "CPU" if backend == "cpu" else ("NVIDIA CUDA" if backend == "cuda" else "Vulkan")
    jobs = runtime.jobs
    jobs.begin_stage(
        job, "transcribing", progress=15, compute_backend=backend, log=f"กำลังถอดเสียงด้วย {label}...",
    )
    if skipped_non_ascii:
        jobs.log(job, "ข้ามคำศัพท์ภาษาไทยใน --prompt ชั่วคราวเนื่องจาก code page ของ Windows ไม่ใช่ UTF-8")
    _report_transcription_task(runtime, task_id, job)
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
    output_head = []
    output_tail = deque(maxlen=5)
    error_lines = []
    output_count = 0
    last_reported = 15
    try:
        for raw_line in process.stdout or []:
            check_cancelled(job)
            line = raw_line.strip()
            if line:
                output_count += 1
                if len(output_head) < 5:
                    output_head.append(line)
                output_tail.append(line)
                if line.lower().startswith("error:") and len(error_lines) < 50:
                    error_lines.append(line)
                jobs.log(job, line, public=True)
                fraction = parse_whisper_progress(line)
                if fraction is not None:
                    pct = whisper_stage_progress(fraction)
                    jobs.progress(job, pct, fraction)
                    if pct != last_reported:
                        last_reported = pct
                        _report_transcription_task(runtime, task_id, job)
        return_code = process.wait()
    finally:
        jobs.clear_process(job)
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
        if error_lines:
            detail = "\n".join(error_lines)
        else:
            # No explicit error: lines – show head + tail of output.
            head = output_head
            tail = list(output_tail) if output_count > 10 else []
            detail = "\n".join(head + (["..."] if tail else []) + tail)
        if backend != "cpu":
            raise RuntimeError(f"GPU backend {backend} ล้มเหลว: {detail or 'process returned ' + str(return_code)}")
        raise RuntimeError(f"whisper.cpp หยุดทำงานด้วยรหัส {return_code}: {detail or 'ไม่มีข้อมูลเพิ่มเติม'}")


def run_whisper_transcription(runtime, wav_path, model_path, output_base, language, threads, task_id):
    job = runtime.jobs.job("transcription", task_id)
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
        runtime.jobs.commit(job, **cpu_fallback("GPU ใช้งานไม่ได้ จึงกลับไปใช้ CPU"))
        runtime.jobs.log(job, error, public=True)
        runtime.jobs.log(job, "กำลังลองใหม่ด้วย CPU...")
        _run_whisper_process(
            runtime, job, wav_path, model_path, output_base, language, threads, task_id, "cpu",
        )

_PAXA_PROGRESS_RE = re.compile(r"^PROGRESS\s+(-?\d+)$")


def parse_paxa_progress(line):
    """Return Paxa sidecar progress in a line as a 0..1 fraction, or None."""
    match = _PAXA_PROGRESS_RE.match(str(line or "").strip())
    if not match:
        return None
    raw_percent = int(match.group(1))
    return min(1.0, max(0.0, raw_percent / 100.0))


def run_paxa_transcription(runtime, wav_path, model_dir, srt_path, threads, task_id, boost_path=None):
    jobs = runtime.jobs
    job = jobs.job("transcription", task_id)
    check_cancelled(job)
    engine_runtime = runtime.installed_engine_runtime("paxa")
    if not engine_runtime:
        raise RuntimeError("Paxa ASR runtime ยังไม่พร้อมใช้งาน")
    executable = engine_runtime["executable"]
    command = [
        executable,
        "--model-dir", model_dir,
        "--input", wav_path,
        "--output", srt_path,
        "--weights", "int8",
        "--device", "cpu",
        "--threads", str(threads),
    ]
    if boost_path:
        command.extend(["--boost-file", boost_path])
    jobs.begin_stage(
        job, "transcribing", progress=15, compute_backend="cpu",
        log="กำลังถอดเสียงด้วย Paxa ASR (CPU)...",
    )
    _report_transcription_task(runtime, task_id, job)
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="ignore", env=runtime_environment(runtime, executable),
            cwd=os.path.dirname(executable) or runtime.APP_DIR, **process_options(),
        )
    except OSError as error:
        raise RuntimeError(f"เปิด Paxa ASR ไม่ได้: {error}") from error
    set_active_process(runtime, job, process)
    output_head = []
    output_tail = deque(maxlen=5)
    error_lines = []
    output_count = 0
    last_reported = 15
    try:
        for raw_line in process.stdout or []:
            check_cancelled(job)
            line = raw_line.strip()
            if not line:
                continue
            fraction = parse_paxa_progress(line)
            if fraction is not None:
                pct = transcription_stage_progress(fraction)
                jobs.progress(job, pct, fraction)
                if pct != last_reported:
                    last_reported = pct
                    _report_transcription_task(runtime, task_id, job)
                continue
            output_count += 1
            if len(output_head) < 5:
                output_head.append(line)
            output_tail.append(line)
            if line.lower().startswith("error:") and len(error_lines) < 50:
                error_lines.append(line)
            jobs.log(job, line, public=True)
        return_code = process.wait()
    except JobCancelled:
        terminate_process_tree(process)
        raise
    finally:
        jobs.clear_process(job)
    check_cancelled(job)
    if return_code != 0:
        if error_lines:
            detail = "\n".join(error_lines)
        else:
            head = output_head
            tail = list(output_tail) if output_count > 10 else []
            detail = "\n".join(head + (["..."] if tail else []) + tail)
        raise RuntimeError(f"Paxa ASR หยุดทำงานด้วยรหัส {return_code}: {detail or 'ไม่มีข้อมูลเพิ่มเติม'}")


def transcription_worker(runtime, task_id, input_path, model_filename, language, threads, owns_input=True):
    jobs = runtime.jobs
    job = jobs.job("transcription", task_id)
    engine = job.get("engine") or model_engine(model_filename)
    wav_path = os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.wav")
    output_base = os.path.join(runtime.OUTPUT_FOLDER, task_id)
    srt_path = output_base + ".srt"
    boost_path = None
    try:
        run_ffmpeg_conversion(runtime, input_path, wav_path, task_id)
        if engine == "paxa":
            boost_terms = runtime.build_boost_terms()
            if boost_terms:
                boost_path = os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}.boost.txt")
                with open(boost_path, "w", encoding="utf-8", newline="\n") as boost_file:
                    boost_file.write("\n".join(boost_terms) + "\n")
            run_paxa_transcription(
                runtime, wav_path, os.path.join(runtime.MODEL_FOLDER, model_filename),
                srt_path, threads, task_id, boost_path=boost_path,
            )
        else:
            run_whisper_transcription(
                runtime, wav_path, os.path.join(runtime.MODEL_FOLDER, model_filename),
                output_base, language, threads, task_id,
            )
            if not os.path.exists(srt_path) and job.get("_compute_backend") != "cpu":
                jobs.commit(
                    job, log="GPU ไม่ได้สร้างไฟล์ SRT กำลังลองใหม่ด้วย CPU...",
                    **cpu_fallback("GPU ไม่สร้างไฟล์ SRT จึงกลับไปใช้ CPU"),
                )
                run_whisper_transcription(
                    runtime, wav_path, os.path.join(runtime.MODEL_FOLDER, model_filename),
                    output_base, language, threads, task_id,
                )
        # Run SRT parsing and Thai tokenization OUTSIDE JobRegistry.lock so
        # concurrent status polls and cancellations are never blocked.
        check_cancelled(job)
        if not os.path.exists(srt_path):
            raise RuntimeError("ถอดเสียงเสร็จแล้วแต่ไม่พบไฟล์ SRT")
        with open(srt_path, "r", encoding="utf-8-sig") as generated_srt:
            generated_content = generated_srt.read()
        repaired_zero_duration = False
        try:
            generated_cues = parse_srt(generated_content)
        except ValueError as validation_error:
            if "must end after it starts" not in str(validation_error):
                raise
            generated_cues = parse_srt(generated_content, repair_invalid_ranges=True)
            repaired_zero_duration = True
        if engine == "paxa":
            for cue in generated_cues:
                cue["text"] = space_thai_latin_boundaries(cue["text"])
        raw_original = serialize_srt(generated_cues)
        segmentation = runtime.segment_subtitles(
            generated_cues, language="th" if engine == "paxa" else language,
        )
        if not segmentation.cues:
            raise RuntimeError("Subtitle segmentation produced no cues")
        segmented_content = serialize_srt(segmentation.cues)
        original_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt")
        original_tmp = original_path + ".tmp"
        srt_tmp = srt_path + ".tmp"
        with open(original_tmp, "w", encoding="utf-8") as original_file:
            original_file.write(raw_original)
        with open(srt_tmp, "w", encoding="utf-8") as segmented_file:
            segmented_file.write(segmented_content)

        def publish_subtitles():
            # Runs inside jobs.commit: only cancellation check + atomic file swaps.
            os.replace(original_tmp, original_path)
            os.replace(srt_tmp, srt_path)
            if repaired_zero_duration:
                source_label = "Paxa ASR" if engine == "paxa" else "Whisper"
                jobs.log(job, f"Repaired zero-duration timestamp from {source_label} before segmentation")
            job["segmentation_issues"] = segmentation.issues
            for issue in segmentation.issues:
                jobs.log(
                    job,
                    f"{issue['code']}: cue {issue['cue_index'] + 1} — {issue['message']}",
                )

        jobs.commit(
            job, publish_subtitles,
            status="completed", progress=100, eta_seconds=0, srt_filename=f"{task_id}.srt",
        )
        _report_transcription_task(runtime, task_id, job, status="completed", stage="completed")
    except JobCancelled:
        safe_remove(srt_path)
        safe_remove(srt_path + ".tmp")
        safe_remove(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt.tmp"))
        jobs.settle(job, cancelled=TRANSCRIPTION_CANCELLED, cancel_log=TRANSCRIPTION_CANCEL_LOG)
        _report_transcription_task(runtime, task_id, job, status="cancelled", stage="cancelled")
    except Exception as error:
        safe_remove(srt_path)
        safe_remove(srt_path + ".tmp")
        safe_remove(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt.tmp"))
        jobs.settle(
            job, cancelled=TRANSCRIPTION_CANCELLED, cancel_log=TRANSCRIPTION_CANCEL_LOG,
            failed={"status": "failed", "error": redact_diagnostic(error, job), "srt_filename": None},
            fail_log=f"ERROR: {error}",
        )
        final_status = job.get("status") or "failed"
        _report_transcription_task(runtime, task_id, job, status=final_status, stage=final_status)
    finally:
        terminate_process_tree(job.get("_process"))
        jobs.clear_process(job)
        # Keep completed owned source media so video preview & burn-in can reuse it
        # without re-uploading; JobRegistry eviction cleans it up when evicted.
        if owns_input and job.get("status") != "completed":
            safe_remove(input_path)
        safe_remove(wav_path)
        if boost_path:
            safe_remove(boost_path)


def video_render_worker(runtime, render_id, task_id, input_path, owns_input, font_key, font_size, outline_width=2, background=True, shadow_depth=0, position="bottom", margin_v=48):
    jobs = runtime.jobs
    job = jobs.job("video_render", render_id)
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
        subtitle_filename = os.path.basename(subtitle_path or jobs.job("transcription", task_id)["srt_filename"])
        subtitle_filter = build_subtitle_filter(
            subtitle_filename, font_key, font_size, outline_width,
            background, shadow_depth, position, margin_v,
        )
        duration = max(float(capacity_estimate.duration_seconds), 0.001)
        jobs.begin_stage(
            job, "rendering", check=True, log="กำลังสร้างวิดีโอ MP4 และฝังคำบรรยายด้วย FFmpeg...",
        )
        _report_render_task(runtime, render_id, job)
        encoder_id = select_video_encoder(runtime.FFMPEG_EXE)

        def run_attempt(encoder_args):
            command = [
                runtime.FFMPEG_EXE, "-y", "-hide_banner", "-loglevel", "error", "-i", input_path,
                "-vf", subtitle_filter, *encoder_args,
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-progress", "pipe:1", "-nostats", temporary_path,
            ]
            process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="ignore", env=runtime_environment(runtime, runtime.FFMPEG_EXE),
                cwd=runtime.OUTPUT_FOLDER, **process_options(),
            )
            set_active_process(runtime, job, process)
            stderr_tail = deque(maxlen=15)
            last_disk_check = 0.0
            last_reported = -1
            for raw_line in process.stdout or []:
                check_cancelled(job)
                now = time.monotonic()
                if now - last_disk_check >= 1.0:
                    ensure_render_emergency_capacity(
                        runtime.OUTPUT_FOLDER, capacity_estimate.emergency_floor_bytes,
                    )
                    last_disk_check = now
                line = raw_line.strip()
                if line.startswith("out_time_ms="):
                    try:
                        elapsed_seconds = int(line.split("=", 1)[1]) / 1_000_000
                        fraction = min(1, max(0, elapsed_seconds / duration))
                        pct = min(99, max(0, int(fraction * 100)))
                        jobs.progress(job, pct, fraction)
                        if pct != last_reported:
                            last_reported = pct
                            _report_render_task(runtime, render_id, job)
                    except ValueError:
                        pass
                elif line and not line.startswith(_FFMPEG_PROGRESS_PREFIXES):
                    stderr_tail.append(line)
                    jobs.log(job, line, public=True)
            return_code = process.wait()
            jobs.clear_process(job)
            check_cancelled(job)
            return return_code, list(stderr_tail)

        encoder_args = dict(ENCODERS)[encoder_id]
        return_code, stderr_lines = run_attempt(encoder_args)
        if return_code != 0 and encoder_id != "libx264":
            safe_remove(temporary_path)
            jobs.log(job, f"Video encoder {encoder_id} failed; retrying with libx264.", public=True)
            mark_encoder_failed(runtime.FFMPEG_EXE, encoder_id)
            jobs.begin_stage(job, "rendering", check=True, progress=0)
            _report_render_task(runtime, render_id, job)
            encoder_id = "libx264"
            return_code, stderr_lines = run_attempt(dict(ENCODERS)[encoder_id])
        if return_code != 0:
            detail = "\n".join(stderr_lines)
            if detail:
                raise RuntimeError(f"FFmpeg could not create a video with subtitles: {detail}")
            raise RuntimeError("FFmpeg could not create a video with subtitles")

        def publish_video():
            # Runs inside jobs.commit, after the cancel check and under the registry lock.
            if return_code != 0 or not os.path.exists(temporary_path):
                raise RuntimeError("FFmpeg ไม่สามารถสร้างวิดีโอพร้อมซับได้")
            os.replace(temporary_path, output_path)
        jobs.commit(
            job, publish_video, log="สร้างวิดีโอพร้อมซับเสร็จแล้ว",
            status="completed", progress=100, eta_seconds=0, video_filename=f"{render_id}.mp4",
            video_encoder=encoder_id,
        )
        _report_render_task(runtime, render_id, job, status="completed", stage="completed")
    except JobCancelled:
        safe_remove(temporary_path)
        jobs.settle(job, cancelled=RENDER_CANCELLED, cancel_log=RENDER_CANCEL_LOG)
        _report_render_task(runtime, render_id, job, status="cancelled", stage="cancelled")
    except Exception as error:
        safe_remove(temporary_path)
        jobs.settle(
            job, cancelled=RENDER_CANCELLED, cancel_log=RENDER_CANCEL_LOG,
            failed={"status": "failed", "error": redact_diagnostic(error, job), "video_filename": None},
            fail_log=f"ERROR: {error}",
        )
        final_status = job.get("status") or "failed"
        _report_render_task(runtime, render_id, job, status=final_status, stage=final_status)
    finally:
        terminate_process_tree(job.get("_process"))
        jobs.clear_process(job)
        if owns_input:
            safe_remove(input_path)
        if subtitle_path:
            safe_remove(subtitle_path)
        safe_remove(temporary_path)
