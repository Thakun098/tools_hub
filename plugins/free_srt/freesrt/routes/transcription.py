"""Routes for model management, media selection, and transcription jobs."""

import os
import threading

from flask import jsonify, render_template, request

from . import json_object_body
from .prestart import Prestart
from ..compute import GPU_BACKENDS_INFO, normalize_compute_mode, normalize_gpu_backend
from ..engines import ENGINES_INFO, engine_info, model_engine
from ..files import safe_media_extension
from ..jobs import JobCancelled, logs_since, parse_since, read_request_form_files, save_upload_cancellable
from ..model_catalog import MODELS_INFO, model_download_info
from ..processes import terminate_process_tree
from ..runtime_ops import FileDialogBusyError, select_local_media_file
from ..installers import download_engine_worker, download_gpu_worker, download_model_worker
from ..workers import _report_transcription_task, transcription_worker


def default_cpu_threads():
    """Return a physical-core-friendly default thread count instead of oversubscribing SMT."""
    return max(1, (os.cpu_count() or 4) // 2)


def register_transcription_routes(app, runtime):
    @app.route("/")
    def index():
        return render_template("index.html", base_url=runtime.URL_PREFIX)

    @app.route("/api/engines")
    def get_engines():
        return jsonify(runtime.engine_status())

    @app.route("/api/engines/<engine>/download", methods=["POST"])
    def start_engine_download(engine):
        if engine not in ENGINES_INFO or engine == "whisper":
            return jsonify(error="ไม่รองรับการดาวน์โหลดเอนจินที่เลือก"), 400
        info = engine_info(engine)
        if not info.get("url"):
            return jsonify(error="ยังไม่ได้เปิดให้ดาวน์โหลดเอนจินรุ่นนี้"), 503
        if runtime.installed_engine_runtime(engine):
            return jsonify(status="installed", engine=engine)
        running = runtime.jobs.start_download("engine_download", engine)
        if running:
            return jsonify(status=running, engine=engine)
        threading.Thread(target=download_engine_worker, args=(runtime, engine), daemon=True).start()
        return jsonify(status="downloading", engine=engine)

    @app.route("/api/engines/<engine>/cancel", methods=["POST"])
    def cancel_engine_download(engine):
        if engine not in ENGINES_INFO:
            return jsonify(error="ไม่รองรับเอนจินที่เลือก"), 400
        status, response = runtime.jobs.cancel_download("engine_download", engine)
        if status is None:
            return jsonify(status="not_downloaded")
        if response is not None:
            response.close()
        return jsonify(status=status)

    @app.route("/api/engines/download-status")
    def get_engine_download_status():
        return jsonify(runtime.jobs.snapshots("engine_download"))

    @app.route("/api/compute/backends")
    def get_compute_backends():
        return jsonify(runtime.compute_backend_status())

    @app.route("/api/compute/backends/<backend>/download", methods=["POST"])
    def start_gpu_download(backend):
        if backend not in GPU_BACKENDS_INFO:
            return jsonify(error="ไม่รองรับ GPU backend ที่เลือก"), 400
        info = GPU_BACKENDS_INFO[backend]
        if not info.get("url"):
            return jsonify(error="ยังไม่ได้เปิดให้ดาวน์โหลด GPU runtime รุ่นนี้"), 503
        running = runtime.jobs.start_download("gpu_download", backend)
        if running:
            return jsonify(status=running)
        threading.Thread(target=download_gpu_worker, args=(runtime, backend), daemon=True).start()
        return jsonify(status="downloading", backend=backend)

    @app.route("/api/compute/backends/<backend>/probe", methods=["POST"])
    def probe_gpu_download(backend):
        if backend not in GPU_BACKENDS_INFO:
            return jsonify(error="ไม่รองรับ GPU backend ที่เลือก"), 400
        available, error = runtime.probe_gpu_backend(backend, refresh=True)
        return jsonify(backend=backend, available=available, error=error)
    @app.route("/api/compute/backends/<backend>/cancel", methods=["POST"])
    def cancel_gpu_download(backend):
        if backend not in GPU_BACKENDS_INFO:
            return jsonify(error="ไม่รองรับ GPU backend ที่เลือก"), 400
        status, response = runtime.jobs.cancel_download("gpu_download", backend)
        if status is None:
            return jsonify(status="not_downloaded")
        if response is not None:
            response.close()
        return jsonify(status=status)

    @app.route("/api/compute/backends/download-status")
    def get_gpu_download_status():
        return jsonify(runtime.jobs.snapshots("gpu_download"))
    @app.route("/api/models")
    def get_models():
        result = []
        downloads = runtime.jobs.snapshots("download")
        for filename in MODELS_INFO:
            info = model_download_info(filename)
            model_job = downloads.get(filename)
            exists = runtime.has_model(filename)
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
        if not isinstance(filename, str) or filename not in MODELS_INFO:
            return jsonify(error="Invalid model filename"), 400
        if runtime.has_model(filename):
            return jsonify(message="Model already downloaded", status="downloaded")
        running = runtime.jobs.start_download("download", filename)
        if running:
            return jsonify(message="Download already in progress", status=running)
        threading.Thread(target=download_model_worker, args=(runtime, filename), daemon=True).start()
        return jsonify(message="Download started", status="downloading")

    @app.route("/api/models/<filename>/cancel", methods=["POST"])
    def cancel_model_download(filename):
        if filename not in MODELS_INFO:
            return jsonify(error="Invalid model filename"), 400
        status, response = runtime.jobs.cancel_download("download", filename)
        if status is None:
            return jsonify(status="not_downloaded", message="No active download")
        if status != "cancelling":
            return jsonify(status=status, message="Download is not active")
        if response is not None:
            response.close()
        return jsonify(status="cancelling", message="Cancellation requested")

    @app.route("/api/models/download-status")
    def get_download_status():
        return jsonify(runtime.jobs.snapshots("download"))

    @app.route("/api/local-selection", methods=["POST"])
    def choose_local_media():
        try:
            selected_path = select_local_media_file()
        except FileDialogBusyError as error:
            return jsonify(error=str(error), code="file_dialog_busy"), 409
        except RuntimeError as error:
            return jsonify(error=str(error)), 500
        if not selected_path:
            return jsonify(cancelled=True)
        try:
            metadata = runtime.probe_media(selected_path)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        selection_id = runtime.jobs.add_selection(selected_path)
        return jsonify(
            selection_id=selection_id, name=os.path.basename(selected_path),
            size=os.path.getsize(selected_path), preflight=metadata,
        )

    @app.route("/api/local-selection/<selection_id>/preflight")
    def preflight_local_selection(selection_id):
        selected_path = runtime.jobs.selection_path(selection_id)
        if not selected_path:
            return jsonify(error="การเลือกไฟล์หมดอายุแล้ว กรุณาเลือกใหม่"), 404
        try:
            return jsonify(runtime.probe_media(selected_path))
        except ValueError as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/transcribe/reservations", methods=["POST"])
    def reserve_transcription():
        task_id = runtime.jobs.reserve_transcription()
        if task_id is None:
            return jsonify(error="Another processing job is active.", code="transcription_busy"), 409
        return jsonify(task_id=task_id, status="reserved"), 201

    @app.route("/api/transcribe", methods=["POST"])
    def start_transcription():
        task_id = request.args.get("task_id") or request.headers.get("X-FreeSRT-Job-ID")
        prestart, refused = Prestart.claim(
            runtime.jobs, "transcription", task_id, id_key="task_id", default_code="preflight_failed",
        )
        if refused:
            return refused
        job = prestart.job

        def body():
            prestart.check()
            if runtime.jobs.is_busy(exclude_transcription=task_id):
                return prestart.fail("Another processing job is active.", "transcription_busy", 409)
            try:
                runtime.ensure_upload_capacity(request.content_length)
            except ValueError as error:
                return prestart.fail(error, "upload_too_large", 413)

            form, files = read_request_form_files(request)
            selection_id = form.get("selection_id")
            uploaded_file = files.get("file")
            if bool(selection_id) == bool(uploaded_file and uploaded_file.filename):
                return prestart.fail("Choose exactly one input source.", "invalid_source")

            owns_input = False
            if selection_id:
                input_path = runtime.jobs.selection_path(selection_id, consume=False)
                if not input_path:
                    return prestart.fail("Local file selection expired.", "selection_expired", 404)
                display_name = os.path.basename(input_path)
            elif uploaded_file and uploaded_file.filename:
                extension = safe_media_extension(uploaded_file.filename)
                input_path = os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}_orig{extension}")
                owns_input = True
                prestart.own(input_path)
                display_name = uploaded_file.filename
            else:
                return prestart.fail("No input file was selected.", "invalid_source")
            runtime.jobs.update(
                job,
                _source_path=input_path,
                _owns_input=owns_input,
                _private_paths=[input_path] if not owns_input else [],
            )

            if owns_input:
                try:
                    save_upload_cancellable(uploaded_file, input_path, job, JobCancelled)
                except OSError as error:
                    return prestart.fail(error, "upload_failed", 507)

            model = form.get("model", "ggml-large-v3-turbo.bin")
            engine = model_engine(model)

            prestart.preflighting()
            media_info = runtime.probe_media(input_path, job=job)
            if engine == "whisper":
                runtime.runtime_preflight(job=job)
            else:
                runtime.runtime_preflight(job=job, engine=engine)
            prestart.check()

            if not runtime.has_model(model):
                return prestart.fail("The selected model is not ready.", "model_not_ready")

            if engine == "paxa":
                if not runtime.installed_engine_runtime("paxa"):
                    return prestart.fail("The Paxa ASR runtime is not ready.", "engine_runtime_not_ready")
                language = "th"
                compute_mode = "cpu"
                gpu_backend = "auto"
                selected_backend = "cpu"
            else:
                language = form.get("language", "auto")
                try:
                    compute_mode = normalize_compute_mode(form.get("compute_mode", "cpu"))
                    gpu_backend = normalize_gpu_backend(form.get("gpu_backend", "auto"))
                except ValueError as error:
                    return prestart.fail(error, "invalid_compute")
                selected_backend = runtime.resolve_compute_backend(compute_mode, gpu_backend)
            try:
                threads = int(form.get("threads") or default_cpu_threads())
            except ValueError:
                return prestart.fail("CPU threads must be a number.", "invalid_threads")
            threads = max(1, min(64, threads))
            response = prestart.launch(
                transcription_worker,
                (runtime, task_id, input_path, model, language, threads, owns_input),
                progress=0, eta_seconds=None, logs=["Job queued"],
                input_name=display_name, has_video=media_info["has_video"],
                model=model, engine=engine, _model_filename=model,
                _duration_seconds=media_info["duration_seconds"], compute_mode=compute_mode,
                gpu_backend=gpu_backend, compute_backend=selected_backend,
                used_cpu_fallback=False, fallback_reason=None, _compute_backend=selected_backend,
            )
            _report_transcription_task(runtime, task_id, job, status="running", stage="queued")
            return response

        def classify(error):
            if isinstance(error, (ValueError, RuntimeError)):
                return "preflight_failed", 400
            return None

        return prestart.run(body, classify)

    @app.route("/api/transcribe/<task_id>/cancel", methods=["POST"])
    def cancel_transcription(task_id):
        status, process = runtime.jobs.cancel("transcription", task_id)
        if status is None:
            return jsonify(error="Task not found"), 404
        terminate_process_tree(process)
        if status == "cancelled":
            job = runtime.jobs.job("transcription", task_id) or {}
            _report_transcription_task(runtime, task_id, job, status="cancelled", stage="cancelled")
        message = "Cancellation requested" if status == "cancelling" else "Task is not active"
        return jsonify(status=status, message=message)
    @app.route("/api/transcribe/status/<task_id>")
    def get_transcription_status(task_id):
        try:
            since = parse_since(request.args.get("since"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        job = runtime.jobs.snapshot("transcription", task_id)
        if job and since is not None:
            job["logs"] = logs_since(job, since)
        return (jsonify(job), 200) if job else (jsonify(error="Task not found"), 404)

    @app.route("/api/diagnostics")
    def diagnostics():
        return jsonify(runtime.diagnostics())
