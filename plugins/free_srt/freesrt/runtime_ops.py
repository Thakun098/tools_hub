"""Path-dependent operations owned by a single FreeSRT Runtime."""

import ctypes
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes

from .jobs import JobCancelled, check_cancelled
from .processes import assign_to_process_group, process_options, runtime_environment, terminate_process_tree

WAV_BYTES_PER_SECOND = 16_000 * 2
PREFLIGHT_MARGIN_BYTES = 512 * 1024 * 1024
OFN_EXPLORER = 0x00080000
OFN_FILEMUSTEXIST = 0x00001000
OFN_NOCHANGEDIR = 0x00000008

_FILE_DIALOG_LOCK = threading.Lock()


class FileDialogBusyError(RuntimeError):
    """Raised when a native file-selection dialog is already open."""


def run_cancellable_probe(runtime, command, executable, cwd, timeout, job=None, text=False):
    kwargs = {"stdout": subprocess.PIPE if text else subprocess.DEVNULL, "stderr": subprocess.PIPE,
              "text": text, "encoding": "utf-8" if text else None,
              "errors": "ignore" if text else None, "env": runtime_environment(runtime, executable), "cwd": cwd}
    if job is None:
        return subprocess.run(command, timeout=timeout, check=False, **kwargs)
    check_cancelled(job)
    process = subprocess.Popen(command, **kwargs, **process_options())
    assign_to_process_group(runtime, process)
    runtime.jobs.set_process(job, process)
    deadline = time.monotonic() + timeout
    try:
        while True:
            check_cancelled(job)
            try:
                stdout, stderr = process.communicate(timeout=0.1)
                return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    terminate_process_tree(process)
                    raise
    except JobCancelled:
        terminate_process_tree(process)
        raise
    finally:
        runtime.jobs.clear_process(job, process)


def runtime_preflight(runtime, whisper_exe=None, job=None, engine="whisper"):
    checks = [
        (runtime.FFMPEG_EXE, "FFmpeg", ["-version"], os.path.dirname(runtime.FFMPEG_EXE) or None),
        (runtime.FFPROBE_EXE, "ffprobe", ["-version"], os.path.dirname(runtime.FFPROBE_EXE) or None),
    ]
    if engine == "whisper":
        whisper_exe = whisper_exe or runtime.WHISPER_EXE
        checks.append((whisper_exe, "whisper.cpp", ["-h"], runtime.APP_DIR))
    for executable, label, arguments, cwd in checks:
        if not os.path.isfile(executable):
            raise RuntimeError(f"ไม่พบ {label} ใน portable package: {executable}")
        try:
            result = run_cancellable_probe(runtime, [executable, *arguments], executable, cwd, 15, job=job)
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"เปิด {label} ไม่ได้ ({executable}): {error}") from error
        if result.returncode != 0:
            detail = (result.stderr or b"").decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"เปิด {label} ไม่ได้ ({executable}): {detail or 'process returned an error'}")


def ensure_upload_capacity(runtime, content_length):
    if content_length is None:
        raise ValueError("ไม่สามารถตรวจสอบขนาดไฟล์อัปโหลดได้ กรุณาลองเลือกไฟล์ใหม่")
    try:
        content_length = int(content_length)
    except (TypeError, ValueError) as error:
        raise ValueError("ขนาดไฟล์อัปโหลดไม่ถูกต้อง") from error
    if content_length < 0:
        raise ValueError("ขนาดไฟล์อัปโหลดไม่ถูกต้อง")
    upload_root, temporary_root = os.path.abspath(runtime.UPLOAD_FOLDER), os.path.abspath(tempfile.gettempdir())
    upload_free, temporary_free = shutil.disk_usage(upload_root).free, shutil.disk_usage(temporary_root).free
    same_volume = os.path.splitdrive(upload_root)[0].casefold() == os.path.splitdrive(temporary_root)[0].casefold()
    enough_space = upload_free >= content_length * 2 + PREFLIGHT_MARGIN_BYTES if same_volume else (upload_free >= content_length + PREFLIGHT_MARGIN_BYTES and temporary_free >= content_length + PREFLIGHT_MARGIN_BYTES)
    if not enough_space:
        raise ValueError("พื้นที่ว่างไม่พอสำหรับรับไฟล์นี้ กรุณาเพิ่มพื้นที่ว่างหรือใช้การเลือกไฟล์โดยตรง")


def build_windows_open_file_dialog(ctypes, wintypes):
    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND), ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", wintypes.LPCWSTR), ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD), ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR), ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR), ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR), ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD), ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD), ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM), ("lpfnHook", wintypes.LPVOID), ("lpTemplateName", wintypes.LPCWSTR), ("pvReserved", wintypes.LPVOID), ("dwReserved", wintypes.DWORD), ("FlagsEx", wintypes.DWORD)]
    file_buffer = ctypes.create_unicode_buffer(32768)
    filters = "ไฟล์สื่อ\0*.mp4;*.mov;*.mkv;*.avi;*.webm;*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg\0ทุกไฟล์\0*.*\0\0"
    dialog = OPENFILENAMEW(
        lStructSize=ctypes.sizeof(OPENFILENAMEW),
        lpstrFilter=filters,
        lpstrFile=ctypes.cast(file_buffer, wintypes.LPWSTR),
        nMaxFile=len(file_buffer),
        lpstrTitle="เลือกไฟล์เสียงหรือวิดีโอ",
        Flags=OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_NOCHANGEDIR,
    )
    return dialog, file_buffer, OPENFILENAMEW


def select_local_media_file():
    if os.name != "nt":
        raise RuntimeError("การเลือกไฟล์โดยตรงรองรับเฉพาะ Windows portable mode")
    if not _FILE_DIALOG_LOCK.acquire(blocking=False):
        raise FileDialogBusyError("หน้าต่างเลือกไฟล์เปิดอยู่แล้ว กรุณาเลือกหรือปิดหน้าต่างเดิมก่อน")
    try:
        dialog, file_buffer, dialog_type = build_windows_open_file_dialog(ctypes, wintypes)
        get_open_file_name = ctypes.windll.comdlg32.GetOpenFileNameW
        get_open_file_name.argtypes = [ctypes.POINTER(dialog_type)]
        get_open_file_name.restype = wintypes.BOOL
        if get_open_file_name(ctypes.byref(dialog)):
            return file_buffer.value
        extended_error = ctypes.windll.comdlg32.CommDlgExtendedError()
        if extended_error:
            raise OSError(f"Common Dialog error 0x{extended_error:04X}")
        return ""
    except FileDialogBusyError:
        raise
    except Exception as error:
        raise RuntimeError(f"ไม่สามารถเปิดหน้าต่างเลือกไฟล์ของ Windows ได้: {error}") from error
    finally:
        _FILE_DIALOG_LOCK.release()


def probe_media(runtime, path, job=None):
    if not os.path.isfile(path) or not os.access(path, os.R_OK):
        raise ValueError("ไม่พบไฟล์ต้นฉบับ หรือไม่สามารถอ่านไฟล์ได้แล้ว กรุณาเลือกใหม่")
    command = [runtime.FFPROBE_EXE, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", path]
    try:
        result = run_cancellable_probe(runtime, command, runtime.FFPROBE_EXE, os.path.dirname(runtime.FFPROBE_EXE) or None, 30, job=job, text=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"ตรวจไฟล์ด้วย ffprobe ไม่สำเร็จ: {error}") from error
    if result.returncode != 0:
        raise ValueError("ไม่สามารถอ่านข้อมูลไฟล์สื่อนี้ได้ กรุณาตรวจสอบไฟล์อีกครั้ง")
    try:
        metadata = json.loads(result.stdout or "{}")
        duration = float(metadata.get("format", {}).get("duration", 0))
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError("ไม่พบระยะเวลาที่ใช้ได้ในไฟล์สื่อนี้") from error
    streams = metadata.get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
    if duration <= 0 or not any(stream.get("codec_type") == "audio" for stream in streams):
        raise ValueError("ไฟล์นี้ไม่มีแทร็กเสียงที่ถอดได้")
    wav_bytes = int(duration * WAV_BYTES_PER_SECOND)
    required = wav_bytes + PREFLIGHT_MARGIN_BYTES
    upload_free, output_free = shutil.disk_usage(runtime.UPLOAD_FOLDER).free, shutil.disk_usage(runtime.OUTPUT_FOLDER).free
    if upload_free < required or output_free < PREFLIGHT_MARGIN_BYTES:
        raise ValueError("พื้นที่ว่างไม่พอสำหรับสร้างไฟล์เสียงชั่วคราว กรุณาเพิ่มพื้นที่ว่างแล้วลองใหม่")
    return {"duration_seconds": round(duration, 1), "has_video": bool(video), "width": int(video.get("width") or 0), "height": int(video.get("height") or 0), "estimated_wav_bytes": wav_bytes, "recommended_free_bytes": required, "upload_free_bytes": upload_free, "output_free_bytes": output_free}
