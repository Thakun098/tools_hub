"""Routes for model management, media selection, and transcription jobs."""

import os
import threading
import time
import uuid
import sys

from flask import jsonify, render_template, request
from werkzeug.exceptions import BadRequest, ClientDisconnected

from . import json_object_body
from ..compute import normalize_compute_mode, normalize_gpu_backend
from ..diagnostics import redact_diagnostic
from ..files import public_state, safe_media_extension, safe_remove
from ..jobs import (
    JobCancelled, ReservationError, check_cancelled, claim_reservation, expire_reservations, finish_prestart,
    read_request_form_files, request_cancel, reserve_job, save_upload_cancellable,
    set_prestart_status,
)
from ..processes import terminate_process_tree


def register_transcription_routes(app, runtime):
    @app.route("/")
    def index():
        return render_template("index.html", base_url=runtime.URL_PREFIX)

    @app.route("/api/compute/backends")
    def get_compute_backends():
        return jsonify(runtime.compute_backend_status())

    @app.route("/api/compute/backends/<backend>/download", methods=["POST"])
    def start_gpu_download(backend):
        if backend not in runtime.GPU_BACKENDS_INFO:
            return jsonify(error="ไม่รองรับ GPU backend ที่เลือก"), 400
        info = runtime.GPU_BACKENDS_INFO[backend]
        if not info.get("url"):
            return jsonify(error="ยังไม่ได้เปิดให้ดาวน์โหลด GPU runtime รุ่นนี้"), 503
        with runtime.state_lock:
            existing = runtime.gpu_downloads.get(backend)
            if existing and existing["status"] in {"downloading", "cancelling"}:
                return jsonify(status=existing["status"])
            runtime.gpu_downloads[backend] = {
                "status": "downloading", "progress": 0, "bytes_downloaded": 0,
                "total_bytes": 0, "error": None, "_cancel_event": threading.Event(), "_response": None,
            }
        threading.Thread(target=runtime.download_gpu_worker, args=(backend,), daemon=True).start()
        return jsonify(status="downloading", backend=backend)

    @app.route("/api/compute/backends/<backend>/probe", methods=["POST"])
    def probe_gpu_download(backend):
        if backend not in runtime.GPU_BACKENDS_INFO:
            return jsonify(error="ไม่รองรับ GPU backend ที่เลือก"), 400
        available, error = runtime.probe_gpu_backend(backend)
        return jsonify(backend=backend, available=available, error=error)
    @app.route("/api/compute/backends/<backend>/cancel", methods=["POST"])
    def cancel_gpu_download(backend):
        if backend not in runtime.GPU_BACKENDS_INFO:
            return jsonify(error="ไม่รองรับ GPU backend ที่เลือก"), 400
        with runtime.state_lock:
            job = runtime.gpu_downloads.get(backend)
            if not job:
                return jsonify(status="not_downloaded")
            if job["status"] not in {"downloading", "cancelling"}:
                return jsonify(status=job["status"])
            job["status"] = "cancelling"
            job["_cancel_event"].set()
            response = job.get("_response")
        if response is not None:
            response.close()
        return jsonify(status="cancelling")

    @app.route("/api/compute/backends/download-status")
    def get_gpu_download_status():
        with runtime.state_lock:
            return jsonify({name: public_state(job) for name, job in runtime.gpu_downloads.items()})
    @app.route("/api/models")
    def get_models():
        result = []
        with runtime.state_lock:
            for filename, info in runtime.MODELS_INFO.items():
                model_job = runtime.downloads.get(filename)
                exists = os.path.exists(os.path.join(runtime.MODEL_FOLDER, filename))
                status, progress = ("downloaded", 100) if exists else ("not_downloaded", 0)
                if not exists and model_job:
                    status, progress = model_job["status"], model_job["progress"]
                result.append({**info, "filename": filename, "status": status, "progress": progress})
        return jsonify(result)

    @app.route("/api/models/download", methods=["POST"])
    def start_model_download():
        try:
            filename = json_object_body().get("filename")
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not isinstance(filename, str) or filename not in runtime.MODELS_INFO:
            return jsonify(error="Invalid model filename"), 400
        if os.path.exists(os.path.join(runtime.MODEL_FOLDER, filename)):
            return jsonify(message="Model already downloaded", status="downloaded")
        with runtime.state_lock:
            existing = runtime.downloads.get(filename)
            if existing and existing["status"] in {"downloading", "cancelling"}:
                return jsonify(message="Download already in progress", status=existing["status"])
            runtime.downloads[filename] = {
                "status": "downloading", "progress": 0, "bytes_downloaded": 0,
                "total_bytes": 0, "error": None, "_cancel_event": threading.Event(), "_response": None,
            }
        threading.Thread(target=runtime.download_model_worker, args=(filename,), daemon=True).start()
        return jsonify(message="Download started", status="downloading")

    @app.route("/api/models/<filename>/cancel", methods=["POST"])
    def cancel_model_download(filename):
        if filename not in runtime.MODELS_INFO:
            return jsonify(error="Invalid model filename"), 400
        with runtime.state_lock:
            job = runtime.downloads.get(filename)
            if not job:
                return jsonify(status="not_downloaded", message="No active download")
            if job["status"] not in {"downloading", "cancelling"}:
                return jsonify(status=job["status"], message="Download is not active")
            job["status"] = "cancelling"
            job["_cancel_event"].set()
            response = job.get("_response")
        if response is not None:
            response.close()
        return jsonify(status="cancelling", message="Cancellation requested")

    @app.route("/api/models/download-status")
    def get_download_status():
        with runtime.state_lock:
            return jsonify({name: public_state(job) for name, job in runtime.downloads.items()})

    @app.route("/api/local-selection", methods=["POST"])
    def choose_local_media():
        try:
            selected_path = runtime.select_local_media_file()
        except RuntimeError as error:
            return jsonify(error=str(error)), 500
        if not selected_path:
            return jsonify(cancelled=True)
        try:
            metadata = runtime.probe_media(selected_path)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        selection_id = str(uuid.uuid4())
        with runtime.state_lock:
            runtime.cleanup_expired_selections()
            runtime.local_selections[selection_id] = {
                "path": selected_path,
                "expires_at": time.monotonic() + runtime.LOCAL_SELECTION_TTL_SECONDS,
            }
        return jsonify(
            selection_id=selection_id, name=os.path.basename(selected_path),
            size=os.path.getsize(selected_path), preflight=metadata,
        )

    @app.route("/api/local-selection/<selection_id>/preflight")
    def preflight_local_selection(selection_id):
        with runtime.state_lock:
            runtime.cleanup_expired_selections()
            selection = runtime.local_selections.get(selection_id)
        if not selection:
            return jsonify(error="การเลือกไฟล์หมดอายุแล้ว กรุณาเลือกใหม่"), 404
        try:
            return jsonify(runtime.probe_media(selection["path"]))
        except ValueError as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/transcribe/reservations", methods=["POST"])
    def reserve_transcription():
        with runtime.state_lock:
            expire_reservations(runtime.transcriptions)
            expire_reservations(runtime.video_renders)
            if runtime.has_active_transcription() or runtime.has_active_render():
                return jsonify(error="Another processing job is active.", code="transcription_busy"), 409
            task_id = reserve_job(runtime.transcriptions, runtime.state_lock, "transcription")
        return jsonify(task_id=task_id, status="reserved"), 201

    @app.route("/api/transcribe", methods=["POST"])
    def start_transcription():
        task_id = request.args.get("task_id") or request.headers.get("X-FreeSRT-Job-ID")
        try:
            job = claim_reservation(
                runtime.transcriptions, runtime.state_lock, task_id, "transcription",
            )
        except ReservationError as error:
            return jsonify(error={"code": error.code, "message": str(error)}), error.http_status

        input_path = None
        owns_input = False

        def fail_prestart(message, code="preflight_failed", http_status=400):
            if owns_input:
                safe_remove(input_path)
            safe_message = redact_diagnostic(message, job)
            finish_prestart(job, runtime.state_lock, "failed", safe_message)
            return jsonify(error=safe_message, code=code, task_id=task_id), http_status

        def cancel_disconnected_request():
            if owns_input:
                safe_remove(input_path)
            finish_prestart(job, runtime.state_lock, "cancelled")
            return jsonify(task_id=task_id, status="cancelled"), 409

        try:
            check_cancelled(job)
            with runtime.state_lock:
                expire_reservations(runtime.video_renders)
                if runtime.has_active_transcription(exclude_id=task_id) or runtime.has_active_render():
                    return fail_prestart("Another processing job is active.", "transcription_busy", 409)
            try:
                runtime.ensure_upload_capacity(request.content_length)
            except ValueError as error:
                return fail_prestart(error, "upload_too_large", 413)

            form, files = read_request_form_files(request)
            selection_id = form.get("selection_id")
            uploaded_file = files.get("file")
            if bool(selection_id) == bool(uploaded_file and uploaded_file.filename):
                return fail_prestart("Choose exactly one input source.", "invalid_source")

            display_name = None
            with runtime.state_lock:
                runtime.cleanup_expired_selections()
                if selection_id:
                    selection = runtime.local_selections.pop(selection_id, None)
                    if not selection:
                        return fail_prestart("Local file selection expired.", "selection_expired", 404)
                    input_path = selection["path"]
                    display_name = os.path.basename(input_path)
                elif uploaded_file and uploaded_file.filename:
                    extension = safe_media_extension(uploaded_file.filename)
                    input_path = os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}_orig{extension}")
                    owns_input = True
                    display_name = uploaded_file.filename
                else:
                    return fail_prestart("No input file was selected.", "invalid_source")
                job.update(
                    _source_path=input_path if not owns_input else None,
                    _owns_input=owns_input,
                    _private_paths=[input_path] if not owns_input else [],
                )

            if owns_input:
                try:
                    save_upload_cancellable(
                        uploaded_file, input_path, job, JobCancelled,
                    )
                except OSError as error:
                    return fail_prestart(error, "upload_failed", 507)

            check_cancelled(job)
            set_prestart_status(job, runtime.state_lock, "preflighting")
            media_info = runtime.probe_media(input_path, job=job)
            runtime.runtime_preflight(job=job)
            check_cancelled(job)

            model = form.get("model", "ggml-large-v3-turbo.bin")
            language = form.get("language", "auto")
            try:
                compute_mode = normalize_compute_mode(form.get("compute_mode", "cpu"))
                gpu_backend = normalize_gpu_backend(form.get("gpu_backend", "auto"))
            except ValueError as error:
                return fail_prestart(error, "invalid_compute")
            if model not in runtime.MODELS_INFO or not os.path.exists(os.path.join(runtime.MODEL_FOLDER, model)):
                return fail_prestart("The selected model is not ready.", "model_not_ready")
            try:
                threads = int(form.get("threads") or os.cpu_count() or 4)
            except ValueError:
                return fail_prestart("CPU threads must be a number.", "invalid_threads")
            threads = max(1, min(64, threads))
            selected_backend = runtime.resolve_compute_backend(compute_mode, gpu_backend)
            with runtime.state_lock:
                check_cancelled(job)
                job.update(
                    status="queued", progress=0, eta_seconds=None, logs=["Job queued"],
                    input_name=display_name, has_video=media_info["has_video"],
                    _duration_seconds=media_info["duration_seconds"], compute_mode=compute_mode,
                    gpu_backend=gpu_backend, compute_backend=selected_backend,
                    used_cpu_fallback=False, fallback_reason=None, _compute_backend=selected_backend,
                )
            threading.Thread(
                target=runtime.transcription_worker,
                args=(task_id, input_path, model, language, threads, owns_input), daemon=True,
            ).start()
            return jsonify(task_id=task_id, status="queued")
        except JobCancelled:
            if owns_input:
                safe_remove(input_path)
            finish_prestart(job, runtime.state_lock, "cancelled")
            return jsonify(task_id=task_id, status="cancelled"), 409
        except ClientDisconnected:
            return cancel_disconnected_request()
        except BadRequest as error:
            return fail_prestart(error, "request_parse_failed", 400)
        except (ValueError, RuntimeError) as error:
            return fail_prestart(error)
    @app.route("/api/transcribe/<task_id>/cancel", methods=["POST"])
    def cancel_transcription(task_id):
        job, process = request_cancel(
            runtime.transcriptions, runtime.state_lock, task_id,
        )
        if not job:
            return jsonify(error="Task not found"), 404
        terminate_process_tree(process)
        status = job.get("status")
        message = "Cancellation requested" if status == "cancelling" else "Task is not active"
        return jsonify(status=status, message=message)
    @app.route("/api/transcribe/status/<task_id>")
    def get_transcription_status(task_id):
        with runtime.state_lock:
            job = runtime.transcriptions.get(task_id)
            return (jsonify(public_state(job)), 200) if job else (jsonify(error="Task not found"), 404)

    @app.route("/api/diagnostics")
    def diagnostics():
        return jsonify(
            frozen=bool(getattr(sys, "frozen", False)), app_dir=runtime.APP_DIR, resource_dir=runtime.RESOURCE_DIR,
            ffmpeg={"path": runtime.FFMPEG_EXE, "exists": os.path.isfile(runtime.FFMPEG_EXE)},
            ffprobe={"path": runtime.FFPROBE_EXE, "exists": os.path.isfile(runtime.FFPROBE_EXE)},
            whisper={"path": runtime.WHISPER_EXE, "exists": os.path.isfile(runtime.WHISPER_EXE)},
            compute=runtime.compute_backend_status(),
            model_dir={"path": runtime.MODEL_FOLDER, "exists": os.path.isdir(runtime.MODEL_FOLDER)},
            writable={
                "uploads": os.access(runtime.UPLOAD_FOLDER, os.W_OK),
                "outputs": os.access(runtime.OUTPUT_FOLDER, os.W_OK),
                "data": os.access(runtime.DATA_FOLDER, os.W_OK),
            },
        )
