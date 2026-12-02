"""Per-application mutable state for FreeSRT."""

import os
import threading
import uuid
import shutil

from .compute import (GPU_BACKENDS_INFO, detect_gpu_vendors, installed_runtime,
                     normalize_compute_mode, normalize_gpu_backend, recommended_backend)
from .files import atomic_write_json, read_json_object, safe_remove
from .jobs import JobRegistry, update_eta
from .glossary import build_initial_prompt as build_prompt_from_entries, validate_glossary
from .model_catalog import MODELS_INFO
from .settings import normalize_editor_backup as normalize_backup_payload
from .settings import normalize_preferences as normalize_preferences_payload
from .subtitle_style import SUBTITLE_FONTS
from .subtitles import parse_srt, serialize_srt, serialize_txt, write_srt_atomic
from .segmentation import SegmentationConfig, segment_cues


class Runtime:
    """Own the paths and registries shared by one FreeSRT app instance."""

    def __init__(
        self, *, app_dir, resource_dir, upload_folder, model_folder, output_folder,
        data_folder, glossary_path, preferences_path, editor_backup_path,
        gpu_runtime_folder, url_prefix="",
    ):
        self.APP_DIR = os.path.abspath(app_dir)
        self.RESOURCE_DIR = os.path.abspath(resource_dir)
        self.UPLOAD_FOLDER = os.path.abspath(upload_folder)
        self.MODEL_FOLDER = os.path.abspath(model_folder)
        self.OUTPUT_FOLDER = os.path.abspath(output_folder)
        self.DATA_FOLDER = os.path.abspath(data_folder)
        self.GLOSSARY_PATH = os.path.abspath(glossary_path)
        self.PREFERENCES_PATH = os.path.abspath(preferences_path)
        self.EDITOR_BACKUP_PATH = os.path.abspath(editor_backup_path)
        self.GPU_RUNTIME_FOLDER = os.path.abspath(gpu_runtime_folder)
        self.URL_PREFIX = str(url_prefix or "").rstrip("/")
        self.MODELS_INFO = MODELS_INFO
        self.GPU_BACKENDS_INFO = GPU_BACKENDS_INFO
        resource_bin = os.path.join(self.RESOURCE_DIR, "bin")
        self.WHISPER_EXE = os.environ.get("WHISPER_EXE", os.path.join(resource_bin, "Release", "whisper-cli.exe"))
        bundled_ffmpeg = os.path.join(resource_bin, "ffmpeg.exe")
        bundled_ffprobe = os.path.join(resource_bin, "ffprobe.exe")
        self.FFMPEG_EXE = os.environ.get("FFMPEG_EXE", bundled_ffmpeg if os.path.exists(bundled_ffmpeg) else (shutil.which("ffmpeg") or "ffmpeg"))
        self.FFPROBE_EXE = os.environ.get("FFPROBE_EXE", bundled_ffprobe if os.path.exists(bundled_ffprobe) else (shutil.which("ffprobe") or "ffprobe"))
        self._dll_directory_handles = []
        self.segmentation_config = SegmentationConfig()
        self.jobs = JobRegistry()
        # Aliases for tests and diagnostics; production code goes through self.jobs.
        self.state_lock = self.jobs.lock
        self.downloads = self.jobs.downloads
        self.gpu_downloads = self.jobs.gpu_downloads
        self.transcriptions = self.jobs.transcriptions
        self.video_renders = self.jobs.video_renders
        self.local_selections = self.jobs.local_selections

    def installed_gpu_runtime(self, backend):
        return installed_runtime(os.path.dirname(self.GPU_RUNTIME_FOLDER), backend)

    def read_glossary(self):
        from .files import read_json_object
        return read_json_object(self.GLOSSARY_PATH, {"entries": []}).get("entries", [])

    def build_initial_prompt(self):
        return build_prompt_from_entries(self.read_glossary())

    def segment_subtitles(self, cues, language=None):
        return segment_cues(cues, self.segmentation_config, language=language)

    def save_glossary(self, entries):
        atomic_write_json(self.GLOSSARY_PATH, {"entries": entries})

    def normalize_preferences(self, payload, existing=None):
        return normalize_preferences_payload(payload, MODELS_INFO, existing)

    def normalize_editor_backup(self, payload):
        return normalize_backup_payload(payload, MODELS_INFO)

    def update_eta(self, job, fraction):
        update_eta(job, fraction)

    def ensure_upload_capacity(self, content_length):
        from .runtime_ops import ensure_upload_capacity
        return ensure_upload_capacity(self, content_length)

    def runtime_preflight(self, whisper_exe=None, job=None):
        from .runtime_ops import runtime_preflight
        return runtime_preflight(self, whisper_exe, job)

    def probe_media(self, path, job=None):
        from .runtime_ops import probe_media
        return probe_media(self, path, job)

    def select_local_media_file(self):
        from .runtime_ops import select_local_media_file
        return select_local_media_file()

    def compute_backend_status(self):
        vendors = detect_gpu_vendors()
        result = []
        from .workers import probe_gpu_backend
        for backend, info in GPU_BACKENDS_INFO.items():
            installed = self.installed_gpu_runtime(backend)
            available, error = probe_gpu_backend(self, backend) if installed else (False, None)
            download = self.jobs.snapshot("gpu_download", backend) or {}
            result.append({"id": backend, "name": info["name"], "description": info["description"], "badge": info["badge"], "version": info["version"], "vendors": info["vendors"], "installed": bool(installed), "available": bool(available), "error": error, "download_available": bool(info.get("url")), "download_size": info.get("size", ""), "download_source": info.get("source", ""), "download_status": download.get("status", "not_downloaded"), "download_progress": download.get("progress", 0), "download_error": download.get("error")})
        return {"hardware": {"gpu_detected": bool(vendors), "vendors": vendors}, "recommended_backend": recommended_backend(vendors), "backends": result}

    def probe_gpu_backend(self, backend):
        from .workers import probe_gpu_backend
        return probe_gpu_backend(self, backend)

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

    def restore_editor_backup(self, backup, content, duration_seconds, write_srt_atomic):
        """Write a recovered subtitle and publish its completed job atomically to callers."""
        task_id = str(uuid.uuid4())
        current_path = os.path.join(self.OUTPUT_FOLDER, f"{task_id}.srt")
        original_path = os.path.join(self.OUTPUT_FOLDER, f"{task_id}.original.srt")
        write_srt_atomic(current_path, content)
        write_srt_atomic(original_path, content)
        job = {
            "status": "completed", "progress": 100, "eta_seconds": 0,
            "logs": ["กู้คืนคำบรรยายจากข้อมูลสำรองแล้ว"], "srt_filename": f"{task_id}.srt",
            "error": None, "has_video": False,
            "input_name": backup.get("input_name") or "Recovered subtitle",
            "_duration_seconds": max(duration_seconds, 0.001),
            "_source_path": None, "_owns_input": False,
            "_cancel_event": threading.Event(), "_process": None,
        }
        self.jobs.add_completed_transcription(task_id, job)
        return task_id

    def download_model_worker(self, filename):
        from .workers import download_model_worker
        return download_model_worker(self, filename)

    def download_gpu_worker(self, backend):
        from .workers import download_gpu_worker
        return download_gpu_worker(self, backend)

    def transcription_worker(self, task_id, input_path, model_filename, language, threads, owns_input=True):
        from .workers import transcription_worker
        return transcription_worker(self, task_id, input_path, model_filename, language, threads, owns_input)

    def video_render_worker(self, render_id, task_id, input_path, owns_input, font_key, font_size, outline_width=2, background=True, shadow_depth=0, position="bottom", margin_v=48):
        from .workers import video_render_worker
        return video_render_worker(
            self, render_id, task_id, input_path, owns_input, font_key, font_size,
            outline_width, background, shadow_depth, position, margin_v,
        )
