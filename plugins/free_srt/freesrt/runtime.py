"""Per-application mutable state for FreeSRT."""

import os
import shutil
import sys
import threading
import uuid

from .compute import (GPU_BACKENDS_INFO, detect_gpu_vendors, installed_runtime,
                     normalize_compute_mode, normalize_gpu_backend, recommended_backend)
from .engines import (
    DEFAULT_ENGINE,
    engine_info,
    installed_engine_runtime as find_installed_engine_runtime,
)
from .files import atomic_write_json, read_json_object, safe_remove
from .glossary import (
    build_initial_prompt as build_prompt_from_entries,
    extract_boost_terms as extract_boost_terms_from_entries,
)
from .jobs import JobRegistry
from .model_catalog import MODELS_INFO, is_model_ready
from .runtime_ops import ensure_upload_capacity, probe_media, runtime_preflight
from .segmentation import SegmentationConfig, segment_cues
from .settings import normalize_editor_backup, normalize_preferences
from .subtitles import parse_srt, serialize_srt, write_srt_atomic
from .installers import probe_gpu_backend


class Runtime:
    """Own the paths, executables, stored data and job registry of one FreeSRT app instance."""

    def __init__(
        self, *, app_dir, resource_dir, upload_folder, model_folder, output_folder,
        data_folder, glossary_path, preferences_path, editor_backup_path,
        gpu_runtime_folder, url_prefix="", hub_tasks=None, process_group=None,
    ):
        self.APP_DIR = os.path.abspath(app_dir)
        self.RESOURCE_DIR = os.path.abspath(resource_dir)
        self.UPLOAD_FOLDER = os.path.abspath(upload_folder)
        self.MODEL_FOLDER = os.path.abspath(model_folder)
        self.OUTPUT_FOLDER = os.path.abspath(output_folder)
        self.DATA_FOLDER = os.path.abspath(data_folder)
        self.GPU_RUNTIME_FOLDER = os.path.abspath(gpu_runtime_folder)
        self.URL_PREFIX = str(url_prefix or "").rstrip("/")
        self.hub_tasks = hub_tasks
        self.process_group = process_group
        self._glossary_path = os.path.abspath(glossary_path)
        self._preferences_path = os.path.abspath(preferences_path)
        self._editor_backup_path = os.path.abspath(editor_backup_path)
        resource_bin = os.path.join(self.RESOURCE_DIR, "bin")
        self.WHISPER_EXE = os.environ.get("WHISPER_EXE", os.path.join(resource_bin, "Release", "whisper-cli.exe"))
        bundled_ffmpeg = os.path.join(resource_bin, "ffmpeg.exe")
        bundled_ffprobe = os.path.join(resource_bin, "ffprobe.exe")
        self.FFMPEG_EXE = os.environ.get("FFMPEG_EXE", bundled_ffmpeg if os.path.exists(bundled_ffmpeg) else (shutil.which("ffmpeg") or "ffmpeg"))
        self.FFPROBE_EXE = os.environ.get("FFPROBE_EXE", bundled_ffprobe if os.path.exists(bundled_ffprobe) else (shutil.which("ffprobe") or "ffprobe"))
        self._dll_directory_handles = []
        self._dll_directories = set()
        self._dll_lock = threading.Lock()
        self._gpu_probe_cache = {}
        self._gpu_probe_lock = threading.RLock()
        self.segmentation_config = SegmentationConfig()
        self.jobs = JobRegistry()

    def model_path(self, filename):
        return os.path.join(self.MODEL_FOLDER, filename)

    def has_model(self, filename):
        return is_model_ready(self.MODEL_FOLDER, filename, MODELS_INFO)

    def installed_engine_runtime(self, engine):
        return find_installed_engine_runtime(self.GPU_RUNTIME_FOLDER, engine)

    def prepare_restart(self):
        """Hub restart hook: stop taking jobs, or return False while one is running."""
        return self.jobs.close_admission()

    def cancel_restart(self):
        self.jobs.reopen_admission()

    def installed_gpu_runtime(self, backend):
        installed = installed_runtime(self.GPU_RUNTIME_FOLDER, backend)
        if not installed:
            with self._gpu_probe_lock:
                self._gpu_probe_cache.pop(backend, None)
        return installed

    def add_dll_directory(self, directory):
        """Load DLLs from directory for this process; deduplicate to prevent OS handle leaks."""
        if not directory:
            return
        normalized = os.path.normcase(os.path.abspath(directory))
        with self._dll_lock:
            if normalized in self._dll_directories:
                return
            try:
                handle = os.add_dll_directory(directory)
            except OSError:
                return
            self._dll_directories.add(normalized)
            self._dll_directory_handles.append(handle)

    def report_hub_task(
        self, task_id, *, title, stage, status, progress, eta_seconds=None, cancel_callback=None,
    ):
        """Report task progress to Tools Hub's optional global task registry."""
        if self.hub_tasks is None:
            return
        try:
            self.hub_tasks.report(
                "free_srt",
                task_id,
                title=title,
                stage=stage,
                status=status,
                progress=progress,
                eta_seconds=eta_seconds,
                cancel_callback=cancel_callback,
            )
        except Exception:
            pass

    def read_glossary(self):
        return read_json_object(self._glossary_path, {"entries": []}).get("entries", [])

    def save_glossary(self, entries):
        atomic_write_json(self._glossary_path, {"entries": entries})

    def build_initial_prompt(self):
        return build_prompt_from_entries(self.read_glossary())

    def build_boost_terms(self):
        return extract_boost_terms_from_entries(self.read_glossary())

    def segment_subtitles(self, cues, language=None):
        return segment_cues(cues, self.segmentation_config, language=language)

    def read_preferences(self):
        prefs = read_json_object(self._preferences_path)
        if not prefs.get("engine"):
            prefs["engine"] = DEFAULT_ENGINE
        return prefs

    def save_preferences(self, payload):
        normalized = normalize_preferences(payload, MODELS_INFO, self.read_preferences())
        atomic_write_json(self._preferences_path, normalized)
        return normalized

    def read_editor_backup(self):
        return read_json_object(self._editor_backup_path)

    def save_editor_backup(self, payload):
        backup = normalize_editor_backup(payload, MODELS_INFO)
        atomic_write_json(self._editor_backup_path, backup)
        return backup

    def clear_editor_backup(self):
        safe_remove(self._editor_backup_path)
        safe_remove(self._editor_backup_path + ".tmp")

    def restore_editor_backup(self, backup):
        """Write the backup's subtitle as a new completed transcription and return its task id."""
        cues = parse_srt(str(backup.get("content", "")))
        content = serialize_srt(cues)
        task_id = str(uuid.uuid4())
        write_srt_atomic(os.path.join(self.OUTPUT_FOLDER, f"{task_id}.srt"), content)
        write_srt_atomic(os.path.join(self.OUTPUT_FOLDER, f"{task_id}.original.srt"), content)
        job = {
            "status": "completed", "progress": 100, "eta_seconds": 0,
            "logs": ["กู้คืนคำบรรยายจากข้อมูลสำรองแล้ว"], "srt_filename": f"{task_id}.srt",
            "error": None, "has_video": False,
            "input_name": backup.get("input_name") or "Recovered subtitle",
            "_duration_seconds": max(cues[-1]["end_ms"] / 1000, 0.001),
            "_source_path": None, "_owns_input": False,
            "_cancel_event": threading.Event(), "_process": None,
        }
        self.jobs.add_completed_transcription(task_id, job)
        return task_id

    def ensure_upload_capacity(self, content_length):
        return ensure_upload_capacity(self, content_length)

    def runtime_preflight(self, whisper_exe=None, job=None, engine="whisper"):
        return runtime_preflight(self, whisper_exe, job, engine=engine)

    def probe_media(self, path, job=None):
        return probe_media(self, path, job)

    def probe_gpu_backend(self, backend, refresh=False):
        installed = self.installed_gpu_runtime(backend)
        if not installed:
            return False, "ยังไม่ได้ติดตั้ง GPU runtime"
        executable = installed["executable"]
        try:
            stat = os.stat(executable)
        except OSError:
            return probe_gpu_backend(self, backend)
        key = (backend, executable, stat.st_mtime_ns, stat.st_size)
        with self._gpu_probe_lock:
            cached = self._gpu_probe_cache.get(backend)
            if not refresh and cached and cached[0] == key:
                return cached[1]
            result = probe_gpu_backend(self, backend)
            self._gpu_probe_cache[backend] = (key, result)
            return result

    def engine_status(self):
        engines = []
        for engine_id in ("whisper", "paxa"):
            info = engine_info(engine_id)
            builtin = engine_id == "whisper"
            if builtin:
                installed = os.path.isfile(self.WHISPER_EXE)
                source = "bundled" if installed else None
                version = info.get("version", "")
                download = {}
            else:
                installed_runtime = self.installed_engine_runtime(engine_id)
                installed = bool(installed_runtime)
                source = installed_runtime.get("source") if installed_runtime else None
                version = installed_runtime.get("version") if installed_runtime else info.get("version", "")
                download = self.jobs.snapshot("engine_download", engine_id) or {}
            engines.append({
                "id": engine_id,
                "name": info["name"],
                "description": info["description"],
                "hint": info["hint"],
                "supports_gpu": bool(info.get("supports_gpu")),
                "supports_language_selection": bool(info.get("supports_language_selection")),
                "builtin": builtin,
                "installed": installed,
                "version": version,
                "source": source,
                "license": info.get("license"),
                "attribution": info.get("attribution"),
                "source_url": info.get("source_url"),
                "commercial_use_allowed": bool(info.get("commercial_use_allowed")),
                "download_available": False if builtin else bool(info.get("url")),
                "download_size": "" if builtin else info.get("size", ""),
                "download_status": (
                    "installed" if installed
                    else ("not_downloaded" if builtin else download.get("status", "not_downloaded"))
                ),
                "download_progress": 100 if installed else (0 if builtin else download.get("progress", 0)),
                "download_error": None if (builtin or installed) else download.get("error"),
            })
        return {"default_engine": DEFAULT_ENGINE, "engines": engines}

    def compute_backend_status(self):
        vendors = detect_gpu_vendors()
        result = []
        for backend, info in GPU_BACKENDS_INFO.items():
            installed = self.installed_gpu_runtime(backend)
            available, error = self.probe_gpu_backend(backend) if installed else (False, None)
            download = self.jobs.snapshot("gpu_download", backend) or {}
            result.append({"id": backend, "name": info["name"], "description": info["description"], "badge": info["badge"], "version": info["version"], "vendors": info["vendors"], "installed": bool(installed), "available": bool(available), "error": error, "download_available": bool(info.get("url")), "download_size": info.get("size", ""), "download_source": info.get("source", ""), "download_status": download.get("status", "not_downloaded"), "download_progress": download.get("progress", 0), "download_error": download.get("error")})
        return {"hardware": {"gpu_detected": bool(vendors), "vendors": vendors}, "recommended_backend": recommended_backend(vendors), "backends": result}

    def resolve_compute_backend(self, mode="cpu", backend="auto"):
        mode = normalize_compute_mode(mode)
        backend = normalize_gpu_backend(backend)
        if mode == "cpu":
            return "cpu"
        candidates = [backend] if backend != "auto" else ["cuda", "vulkan"]
        for candidate in candidates:
            if self.installed_gpu_runtime(candidate) and self.probe_gpu_backend(candidate)[0]:
                return candidate
        return "cpu"

    def diagnostics(self):
        return {
            "frozen": bool(getattr(sys, "frozen", False)), "app_dir": self.APP_DIR, "resource_dir": self.RESOURCE_DIR,
            "ffmpeg": {"path": self.FFMPEG_EXE, "exists": os.path.isfile(self.FFMPEG_EXE)},
            "ffprobe": {"path": self.FFPROBE_EXE, "exists": os.path.isfile(self.FFPROBE_EXE)},
            "whisper": {"path": self.WHISPER_EXE, "exists": os.path.isfile(self.WHISPER_EXE)},
            "compute": self.compute_backend_status(),
            "model_dir": {"path": self.MODEL_FOLDER, "exists": os.path.isdir(self.MODEL_FOLDER)},
            "writable": {
                "uploads": os.access(self.UPLOAD_FOLDER, os.W_OK),
                "outputs": os.access(self.OUTPUT_FOLDER, os.W_OK),
                "data": os.access(self.DATA_FOLDER, os.W_OK),
            },
        }
