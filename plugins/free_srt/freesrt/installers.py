"""Install what transcription needs: Whisper models and GPU runtimes.

Each install streams one download into a temporary file, verifies it, and swaps
it into place only through ``jobs.commit``, so a cancel never leaves a half
installed model or runtime behind.
"""

import os
import shutil
import subprocess
import tempfile

import requests

from .compute import GPU_BACKENDS_INFO, sha256_file
from .files import safe_remove
from .jobs import JobCancelled, check_cancelled
from .model_catalog import MODELS_INFO
from .processes import runtime_environment
from .runtime_policy import extract_runtime_archive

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


def download_model_worker(runtime, filename):
    jobs = runtime.jobs
    job = jobs.job("download", filename)
    destination = os.path.join(runtime.MODEL_FOLDER, filename)
    temporary = destination + ".tmp"
    try:
        _stream_download(jobs, job, MODELS_INFO[filename]["url"], temporary, 30)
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
        archive_path = os.path.join(os.path.dirname(version_root), f"{info['version']}.zip.tmp")
        _stream_download(jobs, job, info["url"], archive_path, 60)
        expected_hash = str(info.get("sha256") or "").lower()
        if expected_hash and sha256_file(archive_path).lower() != expected_hash:
            raise RuntimeError("ตรวจสอบ checksum ของ GPU runtime ไม่ผ่าน")
        staging = tempfile.mkdtemp(prefix=".gpu-runtime-", dir=os.path.dirname(version_root))
        extract_runtime_archive(archive_path, backend, staging)

        def install():
            nonlocal staging
            if os.path.exists(version_root):
                shutil.rmtree(version_root)
            os.replace(staging, version_root)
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
