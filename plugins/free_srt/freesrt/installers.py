"""Install what transcription needs: models, GPU runtimes, and engine runtimes.

Each install streams one download into a temporary file, verifies it, and swaps
it into place only through ``jobs.commit``, so a cancel never leaves a half
installed model or runtime behind.
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

import requests

from .compute import GPU_BACKENDS_INFO, sha256_file
from .engines import engine_info, engine_runtime_root, find_engine_executable
from .files import safe_remove
from .jobs import JobCancelled, check_cancelled
from .model_catalog import model_download_info
from .processes import runtime_environment
from .runtime_policy import (
    MAX_ENTRIES,
    MAX_UNPACKED_BYTES,
    RuntimePolicyError,
    copy_zip_entry_bounded,
    extract_runtime_archive,
    normalize_archive_member,
    validate_archive_limits,
)

ALLOW_UNVERIFIED_ENV = "FREESRT_ALLOW_UNVERIFIED_DOWNLOADS"
DOWNLOAD_CANCELLED = {"status": "cancelled", "progress": 0, "error": None}
GPU_BACKEND_MARKERS = {
    "cuda": ("loaded cuda backend", "ggml_cuda", "cuda devices"),
    "vulkan": ("ggml_vulkan: found", "loaded vulkan backend", "vulkan devices"),
}


def _stream_download(jobs, job, url, destination, read_timeout):
    """Stream ``url`` into ``destination``, reporting progress and honouring cancel."""
    response = requests.get(url, stream=True, timeout=(10, read_timeout))
    try:
        response.raise_for_status()
        jobs.update(job, _response=response, total_bytes=int(response.headers.get("content-length", 0)))
        downloaded = 0
        with open(destination, "wb") as target:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                check_cancelled(job)
                if chunk:
                    target.write(chunk)
                    downloaded += len(chunk)
                    jobs.download_progress(job, downloaded)
    finally:
        response.close()
        jobs.update(job, _response=None)


def _settle_failure(jobs, job, error):
    if isinstance(error, JobCancelled):
        jobs.settle(job, cancelled=DOWNLOAD_CANCELLED)
    else:
        jobs.settle(job, cancelled=DOWNLOAD_CANCELLED, failed={"status": "failed", "error": str(error)})


def _allow_unverified_downloads():
    return os.environ.get(ALLOW_UNVERIFIED_ENV, "").strip() == "1"


def _require_expected_sha256(info, artifact_label):
    """Return normalized expected SHA-256 or empty string when dev opt-out is active."""
    expected_hash = str((info or {}).get("sha256") or "").strip().lower()
    if expected_hash:
        return expected_hash
    if _allow_unverified_downloads():
        return ""
    raise RuntimeError(
        f"ไม่พบค่าตรวจสอบความถูกต้อง SHA-256 สำหรับ{artifact_label} "
        f"(ตั้งค่า {ALLOW_UNVERIFIED_ENV}=1 เฉพาะสำหรับการพัฒนาเท่านั้น)"
    )


def _verify_downloaded_sha256(file_path, expected_hash, error_message):
    """Verify ``file_path`` against ``expected_hash`` unless dev opt-out allows unpinned."""
    if not expected_hash:
        if _allow_unverified_downloads():
            return
        raise RuntimeError(error_message)
    if sha256_file(file_path).lower() != expected_hash:
        raise RuntimeError(error_message)


def _extract_zip_safely(archive_path, destination, job=None):
    """Extract a ZIP archive into ``destination`` with path, symlink, entry, and byte caps."""
    destination_root = Path(destination).resolve()
    destination_root.mkdir(parents=True, exist_ok=True)
    before_chunk = (lambda: check_cancelled(job)) if job is not None else None
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            validate_archive_limits(
                infos,
                max_entries=MAX_ENTRIES,
                max_unpacked_bytes=MAX_UNPACKED_BYTES,
            )
            total_written = 0
            for info in infos:
                if job is not None:
                    check_cancelled(job)
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise RuntimePolicyError(f"Archive contains a symlink: {info.filename}")
                member = normalize_archive_member(info.filename)
                if member is None:
                    continue
                target = (destination_root / Path(*member.parts)).resolve()
                try:
                    target.relative_to(destination_root)
                except ValueError as error:
                    raise RuntimePolicyError(f"Archive member escapes destination: {info.filename}") from error
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "wb") as output:
                    total_written = copy_zip_entry_bounded(
                        archive,
                        info,
                        output,
                        total_written,
                        max_unpacked_bytes=MAX_UNPACKED_BYTES,
                        before_chunk=before_chunk,
                    )
    except zipfile.BadZipFile as error:
        raise RuntimeError("ไฟล์ ZIP ไม่ถูกต้องหรือเสียหาย") from error


def _swap_directory_atomically(staging, target):
    backup = None
    if os.path.lexists(target):
        backup = f"{target}.prev-{os.getpid()}-{id(staging)}"
        if os.path.isdir(backup):
            shutil.rmtree(backup, ignore_errors=True)
        elif os.path.lexists(backup):
            safe_remove(backup)
        os.replace(target, backup)
    try:
        os.replace(staging, target)
    except Exception:
        if backup and os.path.lexists(backup) and not os.path.lexists(target):
            try:
                os.replace(backup, target)
            except OSError:
                pass
        raise
    if backup:
        if os.path.isdir(backup):
            shutil.rmtree(backup, ignore_errors=True)
        else:
            safe_remove(backup)


def probe_engine_executable(runtime, executable):
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        result = subprocess.run(
            [executable, "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=runtime_environment(None, executable),
            cwd=os.path.dirname(executable) or None,
            timeout=15,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    if result.returncode == 0:
        return True, None
    output = b""
    for value in (result.stderr, result.stdout):
        if isinstance(value, bytes):
            output += value
        elif value:
            output += str(value).encode("utf-8", errors="ignore")
    detail = output.decode("utf-8", errors="ignore").strip()
    return False, detail[-500:] or f"process returned {result.returncode}"


def download_engine_worker(runtime, engine):
    jobs = runtime.jobs
    job = jobs.job("engine_download", engine)
    archive_path = None
    staging = None

    def cleanup():
        nonlocal staging
        safe_remove(archive_path)
        if staging:
            shutil.rmtree(staging, ignore_errors=True)
            staging = None

    try:
        if engine != "paxa":
            raise ValueError("ไม่รองรับการดาวน์โหลดเอนจินที่เลือก")
        info = engine_info(engine)
        if not info.get("url"):
            raise RuntimeError("ยังไม่ได้ตั้งค่า URL ของเอนจินสำหรับรุ่นนี้")
        if runtime.installed_engine_runtime(engine):
            jobs.update(job, status="completed", progress=100, error=None)
            return
        expected_hash = _require_expected_sha256(info, "เอนจิน")
        version_root = engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, engine)
        parent = os.path.dirname(version_root)
        os.makedirs(parent, exist_ok=True)
        archive_path = os.path.join(parent, f"{info['version']}.tmp.zip")
        _stream_download(jobs, job, info["url"], archive_path, 60)
        check_cancelled(job)
        _verify_downloaded_sha256(archive_path, expected_hash, "ตรวจสอบ checksum ของเอนจินไม่ผ่าน")
        staging = tempfile.mkdtemp(prefix=".engine-runtime-", dir=parent)
        _extract_zip_safely(archive_path, staging, job=job)
        safe_remove(archive_path)
        staged_exe = find_engine_executable(staging, info["executable_name"])
        if not staged_exe:
            raise RuntimeError(f"ไม่พบไฟล์ {info['executable_name']} ในแพ็กเกจเอนจิน")
        ok, detail = probe_engine_executable(runtime, staged_exe)
        if not ok:
            raise RuntimeError(f"ไม่สามารถเริ่มต้นเอนจินที่ดาวน์โหลดได้: {detail}")

        def install():
            nonlocal staging
            _swap_directory_atomically(staging, version_root)
            staging = None

        jobs.commit(job, install, status="completed", progress=100, error=None)
    except Exception as error:
        cleanup()
        _settle_failure(jobs, job, error)
    finally:
        cleanup()


def download_model_worker(runtime, filename):
    jobs = runtime.jobs
    job = jobs.job("download", filename)
    info = model_download_info(filename)
    destination = os.path.join(runtime.MODEL_FOLDER, filename)

    if info.get("archive"):
        archive_path = destination + ".tmp.zip"
        staging = None

        def cleanup():
            nonlocal staging
            safe_remove(archive_path)
            if staging:
                shutil.rmtree(staging, ignore_errors=True)
                staging = None

        try:
            expected_hash = _require_expected_sha256(info, "โมเดล")
            os.makedirs(runtime.MODEL_FOLDER, exist_ok=True)
            _stream_download(jobs, job, info["url"], archive_path, 60)
            check_cancelled(job)
            _verify_downloaded_sha256(archive_path, expected_hash, "ตรวจสอบ checksum ของโมเดลไม่ผ่าน")
            staging = tempfile.mkdtemp(prefix=f".{filename}-", dir=runtime.MODEL_FOLDER)
            _extract_zip_safely(archive_path, staging, job=job)
            safe_remove(archive_path)
            missing = [
                rel for rel in (info.get("required_files") or ())
                if not os.path.isfile(os.path.join(staging, rel))
            ]
            if missing:
                raise RuntimeError(f"แพ็กเกจโมเดลขาดไฟล์ที่จำเป็น: {', '.join(missing)}")

            def install():
                nonlocal staging
                _swap_directory_atomically(staging, destination)
                staging = None

            jobs.commit(job, install, status="completed", progress=100, error=None)
        except Exception as error:
            cleanup()
            _settle_failure(jobs, job, error)
        finally:
            cleanup()
        return

    temporary = destination + ".tmp"
    try:
        expected_hash = _require_expected_sha256(info, "โมเดล")
        os.makedirs(runtime.MODEL_FOLDER, exist_ok=True)
        _stream_download(jobs, job, info["url"], temporary, 30)
        check_cancelled(job)
        _verify_downloaded_sha256(temporary, expected_hash, "ตรวจสอบ checksum ของโมเดลไม่ผ่าน")
        jobs.commit(job, lambda: os.replace(temporary, destination), status="completed", progress=100)
    except Exception as error:
        safe_remove(temporary)
        _settle_failure(jobs, job, error)


def download_gpu_worker(runtime, backend):
    jobs = runtime.jobs
    job = jobs.job("gpu_download", backend)
    info = GPU_BACKENDS_INFO.get(backend)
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
            jobs.update(job, status="completed", progress=100, error=None)
            return
        expected_hash = _require_expected_sha256(info, "GPU runtime")
        archive_path = os.path.join(os.path.dirname(version_root), f"{info['version']}.zip.tmp")
        _stream_download(jobs, job, info["url"], archive_path, 60)
        check_cancelled(job)
        _verify_downloaded_sha256(archive_path, expected_hash, "ตรวจสอบ checksum ของ GPU runtime ไม่ผ่าน")
        staging = tempfile.mkdtemp(prefix=".gpu-runtime-", dir=os.path.dirname(version_root))
        extract_runtime_archive(archive_path, backend, staging)

        def install():
            nonlocal staging
            _swap_directory_atomically(staging, version_root)
            staging = None
        jobs.commit(job, install, status="completed", progress=100, error=None)
    except Exception as error:
        _settle_failure(jobs, job, error)
    finally:
        safe_remove(archive_path)
        if staging:
            shutil.rmtree(staging, ignore_errors=True)


def probe_gpu_backend(runtime, backend):
    """Return ``(available, error)``: does the installed runtime see a usable device?"""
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
    if any(marker in detail.lower() for marker in GPU_BACKEND_MARKERS.get(backend, ())):
        return True, None
    backend_name = "NVIDIA CUDA" if backend == "cuda" else "Vulkan"
    return False, f"เปิด {backend_name} runtime ได้ แต่ไม่พบอุปกรณ์หรือ driver ที่พร้อมใช้งาน"
