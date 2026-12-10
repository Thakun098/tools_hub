"""Shared in-memory job reservation and cancellation helpers.

The application intentionally remains single-process. These helpers keep the
existing dictionary registries while making reservation and terminal-state
rules explicit.
"""

from __future__ import annotations

import os
import threading
import time
import uuid

from .files import safe_remove


class JobCancelled(Exception):
    """Raised when an in-flight operation observes its cancellation token."""


def check_cancelled(job):
    if job["_cancel_event"].is_set():
        raise JobCancelled()


TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
RESERVATION_TTL_SECONDS = 5 * 60
LOG_LIMIT = 500
MAX_FINISHED_JOBS = 12


def parse_since(value):
    if value is None:
        return None
    if not value or not value.isascii() or not value.isdigit():
        raise ValueError("since must be a non-negative integer")
    return int(value)


def logs_since(job, since):
    logs = job.get("logs", [])
    total = job.get("log_total", len(logs))
    first_index = total - len(logs)
    return logs[max(0, since - first_index):] if since < total else []


def append_log(job, line, *, public=False):
    from .diagnostics import redact_diagnostic
    logs = job.setdefault("logs", [])
    if "log_total" not in job:
        job["log_total"] = len(logs)
    logs.append(redact_diagnostic(line, job) if public else line)
    job["log_total"] += 1
    del logs[:-LOG_LIMIT]


def append_logs(job, lines):
    for line in lines:
        append_log(job, line)


class ReservationError(ValueError):
    """A stable API error raised while claiming a reservation."""

    def __init__(self, code, message, http_status=409):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def read_request_form_files(http_request):
    """Parse multipart data once so routes can terminalize parser failures."""

    return http_request.form, http_request.files


def save_upload_cancellable(file_storage, destination, job, cancelled_error, chunk_size=1024 * 1024):
    """Copy a Werkzeug upload while checking the job token between chunks."""

    stream = file_storage.stream
    with open(destination, "wb") as output:
        while True:
            if job["_cancel_event"].is_set():
                raise cancelled_error()
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            output.write(chunk)
    if job["_cancel_event"].is_set():
        raise cancelled_error()


ACTIVE_TRANSCRIPTION_STATUSES = frozenset({
    "reserved", "uploading", "preflighting", "starting", "queued",
    "converting", "transcribing", "cancelling",
})
ACTIVE_RENDER_STATUSES = frozenset({
    "reserved", "uploading", "preflighting", "queued", "rendering", "cancelling",
})
DOWNLOAD_ACTIVE_STATUSES = frozenset({"downloading", "cancelling"})
LOCAL_SELECTION_TTL_SECONDS = 15 * 60


def update_eta(job, fraction):
    fraction = max(0.0, min(1.0, float(fraction)))
    started = job.get("_stage_started_at")
    elapsed = time.monotonic() - started if started else 0
    if elapsed < 2 or fraction < 0.02 or fraction >= 1:
        job["eta_seconds"] = None
        return
    estimate = max(0, elapsed * (1 - fraction) / fraction)
    previous = job.get("_eta_smoothed")
    smoothed = estimate if previous is None else previous * 0.72 + estimate * 0.28
    job["_eta_smoothed"] = smoothed
    job["eta_seconds"] = int(round(smoothed))


class JobRegistry:
    """Own one app's job dictionaries and the lock that guards them.

    Callers change job state only through these methods and never take the
    lock. ``claim`` and ``job`` hand out live records; callers pass them back
    here to change them.
    """

    def __init__(self, max_finished_jobs=MAX_FINISHED_JOBS):
        self.lock = threading.RLock()
        self.downloads = {}
        self.gpu_downloads = {}
        self.engine_downloads = {}
        self.transcriptions = {}
        self.video_renders = {}
        self.local_selections = {}
        self.admission_closed = False
        self._max_finished_jobs = max(1, int(max_finished_jobs))
        self._finish_seq = 0

    def _mark_finished(self, job):
        if job.get("status") in TERMINAL_STATUSES and "_finish_seq" not in job:
            self._finish_seq += 1
            job["_finish_seq"] = self._finish_seq

    def _evict_finished(self, kind):
        if kind not in ("transcription", "video_render"):
            return
        registry = self._registry(kind)
        finished = [
            (identifier, job)
            for identifier, job in registry.items()
            if job.get("status") in TERMINAL_STATUSES
        ]
        if len(finished) <= self._max_finished_jobs:
            return
        finished.sort(key=lambda item: (item[1].get("_finish_seq", 0), item[0]))
        to_evict = finished[:len(finished) - self._max_finished_jobs]
        evicted_jobs = []
        for identifier, _ in to_evict:
            removed = registry.pop(identifier, None)
            if removed is not None:
                evicted_jobs.append(removed)
        remaining_sources = {
            os.path.normcase(os.path.abspath(j["_source_path"]))
            for reg in (self.transcriptions, self.video_renders)
            for j in reg.values()
            if j.get("_source_path")
        }
        for job in evicted_jobs:
            source_path = job.get("_source_path")
            if job.get("_owns_input") and source_path:
                norm = os.path.normcase(os.path.abspath(source_path))
                if norm not in remaining_sources:
                    safe_remove(source_path)

    def is_model_in_use(self, filename):
        """Return True if any active transcription or model download uses ``filename``."""
        with self.lock:
            self._expire_reservations(self.transcriptions)
            dl = self.downloads.get(filename)
            if dl and dl.get("status") in DOWNLOAD_ACTIVE_STATUSES:
                return True
            for job in self.transcriptions.values():
                if job.get("status") in ACTIVE_TRANSCRIPTION_STATUSES:
                    if job.get("_model_filename") == filename or job.get("model") == filename:
                        return True
            return False

    def clear_finished_download(self, kind, key):
        with self.lock:
            registry = self._registry(kind)
            existing = registry.get(key)
            if existing and existing.get("status") not in DOWNLOAD_ACTIVE_STATUSES:
                registry.pop(key, None)

    def referenced_output_files(self):
        """Return basenames of output files currently referenced by active or recent jobs."""
        with self.lock:
            referenced = set()
            for task_id, job in self.transcriptions.items():
                srt_name = job.get("srt_filename")
                if srt_name:
                    referenced.add(os.path.basename(srt_name))
                referenced.add(f"{task_id}.srt")
                referenced.add(f"{task_id}.original.srt")
            for render_id, job in self.video_renders.items():
                video_name = job.get("video_filename")
                if video_name:
                    referenced.add(os.path.basename(video_name))
                subtitle_path = job.get("_subtitle_path")
                if subtitle_path:
                    referenced.add(os.path.basename(subtitle_path))
                referenced.add(f"{render_id}.mp4")
                referenced.add(f"{render_id}.tmp.mp4")
                referenced.add(f"{render_id}.render.srt")
            return referenced

    def _registry(self, kind):
        return {
            "transcription": self.transcriptions, "video_render": self.video_renders,
            "download": self.downloads, "gpu_download": self.gpu_downloads,
            "engine_download": self.engine_downloads,
        }[kind]

    # Lookups and snapshots

    def job(self, kind, identifier):
        """Return the live job record, or None."""
        with self.lock:
            return self._registry(kind).get(identifier)

    def snapshot(self, kind, identifier):
        """Return the public JSON view of one job, or None."""
        from .files import public_state
        with self.lock:
            job = self._registry(kind).get(identifier)
            return public_state(job) if job else None

    def snapshots(self, kind):
        from .files import public_state
        with self.lock:
            return {name: public_state(job) for name, job in self._registry(kind).items()}

    def completed_transcription(self, task_id):
        """Return a copy of a completed transcription that has subtitles, or None."""
        with self.lock:
            job = self.transcriptions.get(task_id)
            if not job or job.get("status") != "completed" or not job.get("srt_filename"):
                return None
            return dict(job)

    def completed_render(self, render_id):
        with self.lock:
            job = self.video_renders.get(render_id)
            if not job or job.get("status") != "completed" or not job.get("video_filename"):
                return None
            return dict(job)

    def add_completed_transcription(self, task_id, job):
        with self.lock:
            if "log_total" not in job:
                initial_logs = job.get("logs", [])
                job["logs"] = []
                job["log_total"] = 0
                append_logs(job, initial_logs)
            job.setdefault("_kind", "transcription")
            self.transcriptions[task_id] = job
            self._mark_finished(job)
            self._evict_finished("transcription")

    # Exclusive processing slot

    def _expire_reservations(self, registry, now=None):
        """Mark unclaimed expired reservations cancelled while retaining status."""
        current = time.monotonic() if now is None else now
        expired_kinds = set()
        for job in registry.values():
            if (
                job.get("status") == "reserved"
                and not job.get("_claimed")
                and float(job.get("_reservation_expires_at") or 0) <= current
            ):
                job["_cancel_event"].set()
                job["_expired"] = True
                job.update(status="cancelled", error=None)
                self._mark_finished(job)
                if job.get("_kind"):
                    expired_kinds.add(job["_kind"])
        for kind in expired_kinds:
            self._evict_finished(kind)

    def _reserve(self, kind, parent_task_id=None, ttl_seconds=RESERVATION_TTL_SECONDS):
        registry = self._registry(kind)
        self._expire_reservations(registry)
        identifier = str(uuid.uuid4())
        registry[identifier] = {
            "id": identifier,
            "kind": kind,
            "status": "reserved",
            "progress": 0,
            "eta_seconds": None,
            "logs": [],
            "log_total": 0,
            "error": None,
            "_kind": kind,
            "_parent_task_id": parent_task_id,
            "_claimed": False,
            "_reservation_expires_at": time.monotonic() + ttl_seconds,
            "_cancel_event": threading.Event(),
            "_process": None,
            "_private_paths": [],
        }
        return identifier

    def _busy(self, exclude_transcription=None, exclude_render=None):
        self._expire_reservations(self.transcriptions)
        self._expire_reservations(self.video_renders)
        return any(
            identifier != exclude_transcription and job["status"] in ACTIVE_TRANSCRIPTION_STATUSES
            for identifier, job in self.transcriptions.items()
        ) or any(
            identifier != exclude_render and job["status"] in ACTIVE_RENDER_STATUSES
            for identifier, job in self.video_renders.items()
        )

    def is_busy(self, exclude_transcription=None, exclude_render=None):
        with self.lock:
            return self._busy(exclude_transcription, exclude_render)

    def close_admission(self):
        """Refuse new jobs from now on; return False and stay open when a job is active."""
        with self.lock:
            if self._busy():
                return False
            self.admission_closed = True
            return True

    def reopen_admission(self):
        with self.lock:
            self.admission_closed = False

    def reserve_transcription(self):
        """Reserve the processing slot; return the task id, or None when busy."""
        with self.lock:
            if self.admission_closed or self._busy():
                return None
            return self._reserve("transcription")

    def reserve_render(self, task_id):
        """Return ``(render_id, None)`` or ``(None, reason)``.

        ``reason`` is ``"not_ready"``, ``"no_video"`` or ``"busy"``.
        """
        with self.lock:
            task = self.transcriptions.get(task_id)
            if not task or task.get("status") != "completed" or not task.get("srt_filename"):
                return None, "not_ready"
            if not task.get("has_video"):
                return None, "no_video"
            if self.admission_closed or self._busy():
                return None, "busy"
            return self._reserve("video_render", parent_task_id=task_id), None

    def claim(self, kind, identifier, parent_task_id=None, initial_status="uploading"):
        if not identifier:
            raise ReservationError(
                "reservation_required",
                "Create a reservation before starting this job.",
                428,
            )
        with self.lock:
            registry = self._registry(kind)
            self._expire_reservations(registry)
            job = registry.get(identifier)
            if not job:
                raise ReservationError("reservation_not_found", "Reservation not found.")
            if job.get("_kind") != kind or job.get("_parent_task_id") != parent_task_id:
                raise ReservationError("reservation_mismatch", "Reservation does not match this job.")
            if job.get("_expired"):
                raise ReservationError("reservation_expired", "Reservation expired.")
            if job.get("status") == "cancelled":
                raise ReservationError("reservation_cancelled", "Reservation was cancelled.")
            if job.get("status") != "reserved" or job.get("_claimed"):
                raise ReservationError("reservation_claimed", "Reservation was already claimed.")
            job["_claimed"] = True
            job["status"] = initial_status
            return job

    def cancel(self, kind, identifier):
        """Request cancellation; return ``(status, process)``, status None if unknown."""
        with self.lock:
            job = self._registry(kind).get(identifier)
            if not job:
                return None, None
            if job.get("status") in TERMINAL_STATUSES:
                return job.get("status"), None
            job["_cancel_event"].set()
            process = job.get("_process")
            if job.get("status") == "reserved":
                job.update(status="cancelled", error=None)
                self._mark_finished(job)
                self._evict_finished(kind)
            else:
                job["status"] = "cancelling"
            return job.get("status"), process

    # Transitions on a live job

    def update(self, job, **fields):
        with self.lock:
            job.update(fields)

    def commit(self, job, action=None, *, log=None, **fields):
        """Check cancellation, run ``action`` and apply ``fields`` as one step.

        Raises JobCancelled before ``action`` runs when the job was cancelled,
        so a cancel request can never land between the check and the output.
        """
        with self.lock:
            check_cancelled(job)
            result = action() if action else None
            initial_logs = fields.pop("logs", None)
            job.update(fields)
            if initial_logs is not None:
                append_logs(job, initial_logs)
            if log:
                append_log(job, log)
            self._mark_finished(job)
            if job.get("status") in TERMINAL_STATUSES and job.get("_kind"):
                self._evict_finished(job["_kind"])
            return result

    def log(self, job, line, public=False):
        from .diagnostics import append_public_log
        with self.lock:
            if public:
                append_public_log(job, line)
            else:
                append_log(job, line)

    def begin_stage(self, job, status, *, check=False, log=None, **fields):
        with self.lock:
            if check:
                check_cancelled(job)
            job.update(status=status, eta_seconds=None, _eta_smoothed=None,
                       _stage_started_at=time.monotonic(), **fields)
            if log:
                append_log(job, log)

    def progress(self, job, progress, fraction=None):
        with self.lock:
            job["progress"] = progress
            if fraction is not None:
                update_eta(job, fraction)

    def set_process(self, job, process):
        with self.lock:
            job["_process"] = process

    def clear_process(self, job, process=None):
        """Forget the job's process; with ``process``, only while it is still current."""
        with self.lock:
            if process is None or job.get("_process") is process:
                job["_process"] = None

    def set_prestart_status(self, job, status):
        with self.lock:
            if job.get("status") not in TERMINAL_STATUSES and not job["_cancel_event"].is_set():
                job["status"] = status

    def finish_prestart(self, job, status, error=None):
        """Finalize request-side work without turning a late cancel into failure."""
        with self.lock:
            if job.get("status") in TERMINAL_STATUSES:
                return job.get("status")
            if job["_cancel_event"].is_set() or status == "cancelled":
                job.update(status="cancelled", error=None)
            else:
                job.update(status=status, error=error)
            job["_process"] = None
            self._mark_finished(job)
            if job.get("_kind"):
                self._evict_finished(job["_kind"])
            return job.get("status")

    def settle(self, job, *, cancelled, failed=None, cancel_log=None, fail_log=None):
        """Record a worker's terminal state after it stopped early.

        A set cancel token wins over ``failed``: a cancel that lands while the
        worker fails is reported as a cancellation.
        """
        from .diagnostics import append_public_log
        with self.lock:
            if failed is None or job["_cancel_event"].is_set():
                job.update(cancelled)
                if cancel_log:
                    append_log(job, cancel_log)
            else:
                job.update(failed)
                if fail_log:
                    append_public_log(job, fail_log)
            self._mark_finished(job)
            if job.get("_kind"):
                self._evict_finished(job["_kind"])

    # Model and GPU runtime downloads

    def start_download(self, kind, key):
        """Register a download; return the running status if one is active, else None."""
        registry = self._registry(kind)
        with self.lock:
            existing = registry.get(key)
            if existing and existing["status"] in DOWNLOAD_ACTIVE_STATUSES:
                return existing["status"]
            registry[key] = {
                "status": "downloading", "progress": 0, "bytes_downloaded": 0,
                "total_bytes": 0, "error": None, "_cancel_event": threading.Event(), "_response": None,
            }
            return None

    def cancel_download(self, kind, key):
        """Return ``(status, response)``; status None if unknown. The caller closes ``response``."""
        with self.lock:
            job = self._registry(kind).get(key)
            if not job:
                return None, None
            if job["status"] not in DOWNLOAD_ACTIVE_STATUSES:
                return job["status"], None
            job["status"] = "cancelling"
            job["_cancel_event"].set()
            return "cancelling", job.get("_response")

    def download_progress(self, job, downloaded):
        with self.lock:
            total = job["total_bytes"]
            job["bytes_downloaded"] = downloaded
            job["progress"] = int(downloaded * 100 / total) if total else 0

    # Local file selections

    def _expire_selections(self):
        now = time.monotonic()
        for selection_id, selection in list(self.local_selections.items()):
            if selection["expires_at"] <= now:
                self.local_selections.pop(selection_id, None)

    def add_selection(self, path):
        selection_id = str(uuid.uuid4())
        with self.lock:
            self._expire_selections()
            self.local_selections[selection_id] = {
                "path": path, "expires_at": time.monotonic() + LOCAL_SELECTION_TTL_SECONDS,
            }
        return selection_id

    def selection_path(self, selection_id, consume=False):
        """Return the selected path, or None when unknown or expired."""
        with self.lock:
            self._expire_selections()
            selections = self.local_selections
            selection = selections.pop(selection_id, None) if consume else selections.get(selection_id)
            return selection["path"] if selection else None
