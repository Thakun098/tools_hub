"""Routes for preferences, recovery data, glossary, and SRT editing."""

import io
import json
import os
import re
import threading
import uuid

from flask import jsonify, request, send_file, send_from_directory

from . import json_object_body
from ..compute import GPU_BACKENDS_INFO
from ..files import safe_media_extension, safe_remove
from ..glossary import validate_glossary
from ..model_catalog import MODELS_INFO
from ..subtitles import parse_srt, serialize_srt, serialize_txt, write_srt_atomic


def _export_download_name(job, extension):
    """Derive ``{stem}.{ext}`` from ``job['input_name']`` with safe filename characters."""
    raw = os.path.basename(str(job.get("input_name") or "").strip())
    stem = os.path.splitext(raw)[0].strip()
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", stem).strip(" ._")
    if not stem:
        stem = "transcription"
    return f"{stem}.{extension.lstrip('.')}"


def _dir_size_bytes(path):
    total = 0
    if not path or not os.path.isdir(path):
        return 0
    for root, _, files in os.walk(path):
        for filename in files:
            try:
                total += os.path.getsize(os.path.join(root, filename))
            except OSError:
                pass
    return total


def _is_prunable_output(filename):
    lower = filename.lower()
    return lower.endswith((".mp4", ".srt", ".tmp"))


def register_editor_routes(app, runtime):
    """Register editor routes against one explicit Runtime and stateless helpers."""

    @app.route("/api/preferences", methods=["GET", "PUT", "POST"])
    def preferences():
        if request.method == "GET":
            return jsonify(runtime.read_preferences())
        try:
            return jsonify(runtime.save_preferences(request.get_json(silent=True) or {}))
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/editor-backup", methods=["GET", "PUT", "DELETE"])
    def editor_backup():
        if request.method == "GET":
            backup = runtime.read_editor_backup()
            if not backup:
                return jsonify(available=False)
            return jsonify(
                available=True, saved_at=backup.get("saved_at"), input_name=backup.get("input_name"),
                cue_count=backup.get("cue_count"), dirty=backup.get("dirty", True),
            )
        if request.method == "DELETE":
            runtime.clear_editor_backup()
            return jsonify(available=False)
        try:
            backup = runtime.save_editor_backup(request.get_json(silent=True) or {})
            return jsonify(
                saved_at=backup["saved_at"], input_name=backup["input_name"],
                cue_count=backup["cue_count"],
            )
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/editor-backup/restore", methods=["POST"])
    def restore_editor_backup():
        backup = runtime.read_editor_backup()
        if not backup:
            return jsonify(error="ไม่พบคำบรรยายสำรอง"), 404
        try:
            task_id = runtime.restore_editor_backup(backup)
            return jsonify(
                task_id=task_id, has_video=False, input_name=backup.get("input_name"),
                subtitle_style=backup.get("subtitle_style"), dirty=backup.get("dirty", True),
            )
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/glossary/export")
    def export_glossary():
        payload = json.dumps({"entries": runtime.read_glossary()}, ensure_ascii=False, indent=2).encode("utf-8")
        return send_file(
            io.BytesIO(payload), as_attachment=True, download_name="free-srt-glossary.json",
            mimetype="application/json",
        )

    @app.route("/api/glossary", methods=["GET", "PUT"])
    def glossary():
        if request.method == "GET":
            return jsonify(entries=runtime.read_glossary())
        try:
            entries = validate_glossary(json_object_body().get("entries"))
            runtime.save_glossary(entries)
            return jsonify(entries=entries, message="Glossary saved")
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/subtitles/<task_id>", methods=["GET", "PUT"])
    def subtitles(task_id):
        job = runtime.jobs.completed_transcription(task_id)
        if not job:
            return jsonify(error="Completed task not found"), 404
        current_path = os.path.join(runtime.OUTPUT_FOLDER, job["srt_filename"])
        original_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt")
        if request.method == "GET":
            try:
                with open(current_path, "r", encoding="utf-8-sig") as current_file:
                    current = current_file.read()
                with open(original_path if os.path.exists(original_path) else current_path, "r", encoding="utf-8-sig") as original_file:
                    original = original_file.read()
                return jsonify(content=current, original_content=original)
            except OSError as error:
                return jsonify(error=str(error)), 500
        try:
            content = json_object_body().get("content", "")
            if not isinstance(content, str):
                raise ValueError("Subtitle content must be text")
            normalized = serialize_srt(parse_srt(content))
            if not os.path.exists(original_path):
                with open(current_path, "r", encoding="utf-8-sig") as current_file:
                    original_content = serialize_srt(parse_srt(current_file.read()))
                write_srt_atomic(original_path, original_content)
            write_srt_atomic(current_path, normalized)
            return jsonify(content=normalized, message="Subtitles saved")
        except (ValueError, OSError) as error:
            safe_remove(current_path + ".tmp")
            return jsonify(error=str(error)), 400

    @app.route("/api/subtitles/<task_id>/reset", methods=["POST"])
    def reset_subtitles(task_id):
        job = runtime.jobs.completed_transcription(task_id)
        if not job:
            return jsonify(error="Completed task not found"), 404
        current_path = os.path.join(runtime.OUTPUT_FOLDER, job["srt_filename"])
        original_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt")
        if not os.path.exists(original_path):
            return jsonify(error="Original subtitles not found"), 404
        try:
            with open(original_path, "r", encoding="utf-8-sig") as original_file:
                normalized = serialize_srt(parse_srt(original_file.read()))
            write_srt_atomic(current_path, normalized)
            return jsonify(content=normalized, message="Original restored")
        except ValueError as error:
            safe_remove(current_path + ".tmp")
            return jsonify(error=str(error)), 400
        except OSError as error:
            safe_remove(current_path + ".tmp")
            return jsonify(error=str(error)), 500

    @app.route("/api/download/<task_id>")
    def download_srt(task_id):
        job = runtime.jobs.completed_transcription(task_id)
        if not job:
            return jsonify(error="Result file not found or transcription not completed"), 404
        filename = job["srt_filename"]
        if not os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, filename)):
            return jsonify(error="SRT file does not exist on disk"), 404
        return send_from_directory(
            runtime.OUTPUT_FOLDER,
            filename,
            as_attachment=True,
            download_name=_export_download_name(job, "srt"),
        )

    @app.route("/api/download/<task_id>/txt")
    def download_txt(task_id):
        job = runtime.jobs.completed_transcription(task_id)
        if not job:
            return jsonify(error="Result file not found or transcription not completed"), 404
        path = os.path.join(runtime.OUTPUT_FOLDER, job["srt_filename"])
        if not os.path.exists(path):
            return jsonify(error="SRT file does not exist on disk"), 404
        try:
            with open(path, "r", encoding="utf-8-sig") as subtitle_file:
                cues = parse_srt(subtitle_file.read())
            payload = serialize_txt(cues).encode("utf-8-sig")
            return send_file(
                io.BytesIO(payload),
                as_attachment=True,
                download_name=_export_download_name(job, "txt"),
                mimetype="text/plain; charset=utf-8",
            )
        except (ValueError, OSError) as error:
            return jsonify(error=f"Failed to export TXT: {error}"), 500

    @app.route("/api/preview/<task_id>")
    def preview_srt(task_id):
        job = runtime.jobs.completed_transcription(task_id)
        if not job:
            return jsonify(error="Result file not found or transcription not completed"), 404
        path = os.path.join(runtime.OUTPUT_FOLDER, job["srt_filename"])
        if not os.path.exists(path):
            return jsonify(error="SRT file does not exist on disk"), 404
        try:
            with open(path, "r", encoding="utf-8-sig") as subtitle_file:
                return jsonify(content=subtitle_file.read())
        except OSError as error:
            return jsonify(error=f"Failed to read SRT: {error}"), 500

    @app.route("/api/editor/import", methods=["POST"])
    def import_srt_session():
        """Import an existing .srt (with optional media) directly into an editable session."""
        raw_content = None
        filename = None
        selection_id = None
        media_upload = None

        if request.is_json:
            try:
                body = json_object_body()
            except ValueError as error:
                return jsonify(error=str(error)), 400
            raw_content = body.get("content")
            if not isinstance(raw_content, str):
                return jsonify(error="Subtitle content must be text"), 400
            filename = str(body.get("filename") or "imported.srt").strip() or "imported.srt"
            selection_id = body.get("local_selection_id") or body.get("selection_id")
        else:
            srt_file = request.files.get("srt") or request.files.get("file")
            if srt_file and srt_file.filename:
                try:
                    raw_content = srt_file.read().decode("utf-8-sig")
                except UnicodeDecodeError:
                    return jsonify(error="SRT file must be valid UTF-8 text"), 400
                filename = srt_file.filename
            elif "content" in request.form:
                raw_content = request.form.get("content", "")
                filename = request.form.get("filename") or "imported.srt"
            else:
                return jsonify(error="Provide an SRT file or subtitle content"), 400
            selection_id = request.form.get("local_selection_id") or request.form.get("selection_id")
            media_upload = request.files.get("media")

        try:
            cues = parse_srt(raw_content)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        normalized = serialize_srt(cues)

        task_id = str(uuid.uuid4())
        source_path = None
        owns_input = False
        has_video = False
        duration_seconds = max(cues[-1]["end_ms"] / 1000, 0.001)
        input_name = os.path.basename(filename or "imported.srt")

        if selection_id:
            selected_path = runtime.jobs.selection_path(selection_id, consume=False)
            if not selected_path:
                return jsonify(error="Local file selection expired.", code="selection_expired"), 404
            try:
                media_info = runtime.probe_media(selected_path)
            except ValueError as error:
                return jsonify(error=str(error)), 400
            source_path = selected_path
            has_video = bool(media_info.get("has_video"))
            duration_seconds = max(float(media_info.get("duration_seconds") or 0), duration_seconds)
            if not filename or filename == "imported.srt":
                input_name = os.path.basename(selected_path)
        elif media_upload and media_upload.filename:
            extension = safe_media_extension(media_upload.filename)
            media_dest = os.path.join(runtime.UPLOAD_FOLDER, f"{task_id}_orig{extension}")
            try:
                media_upload.save(media_dest)
                media_info = runtime.probe_media(media_dest)
            except (ValueError, OSError) as error:
                safe_remove(media_dest)
                return jsonify(error=str(error)), 400
            source_path = media_dest
            owns_input = True
            has_video = bool(media_info.get("has_video"))
            duration_seconds = max(float(media_info.get("duration_seconds") or 0), duration_seconds)
            if not filename or filename == "imported.srt":
                input_name = os.path.basename(media_upload.filename)

        srt_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt")
        original_path = os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.original.srt")
        try:
            write_srt_atomic(srt_path, normalized)
            write_srt_atomic(original_path, normalized)
        except OSError as error:
            safe_remove(srt_path)
            safe_remove(original_path)
            if owns_input:
                safe_remove(source_path)
            return jsonify(error=f"Failed to save imported SRT: {error}"), 500

        job = {
            "id": task_id,
            "kind": "transcription",
            "status": "completed",
            "progress": 100,
            "eta_seconds": 0,
            "logs": ["นำเข้าไฟล์คำบรรยาย .srt เรียบร้อยแล้ว"],
            "srt_filename": f"{task_id}.srt",
            "error": None,
            "has_video": has_video,
            "input_name": input_name,
            "_kind": "transcription",
            "_duration_seconds": duration_seconds,
            "_source_path": source_path,
            "_owns_input": owns_input,
            "_private_paths": [source_path] if (source_path and not owns_input) else [],
            "_cancel_event": threading.Event(),
            "_process": None,
        }
        runtime.jobs.add_completed_transcription(task_id, job)
        return jsonify(
            task_id=task_id,
            status="completed",
            input_name=input_name,
            has_video=has_video,
            cue_count=len(cues),
            content=normalized,
            media_available=bool(source_path),
        ), 201

    @app.route("/api/storage/summary")
    def storage_summary():
        """Return disk usage across installed Whisper models, GPU runtimes, outputs, and uploads."""
        models = []
        models_total = 0
        for filename, info in MODELS_INFO.items():
            path = runtime.model_path(filename)
            if os.path.isfile(path):
                try:
                    size_bytes = os.path.getsize(path)
                except OSError:
                    size_bytes = 0
            elif os.path.isdir(path):
                size_bytes = _dir_size_bytes(path)
            else:
                continue
            models_total += size_bytes
            models.append({
                "filename": filename,
                "name": info.get("name", filename),
                "size_bytes": size_bytes,
                "in_use": runtime.jobs.is_model_in_use(filename),
            })

        runtimes = []
        runtimes_total = 0
        for backend, info in GPU_BACKENDS_INFO.items():
            installed = runtime.installed_gpu_runtime(backend)
            backend_dir = os.path.join(runtime.GPU_RUNTIME_FOLDER, backend)
            size_bytes = _dir_size_bytes(backend_dir) if os.path.isdir(backend_dir) else 0
            runtimes_total += size_bytes
            runtimes.append({
                "id": backend,
                "name": info.get("name", backend),
                "version": info.get("version", ""),
                "installed": bool(installed),
                "size_bytes": size_bytes,
            })

        referenced = runtime.jobs.referenced_output_files()
        output_count = 0
        output_bytes = 0
        prunable_count = 0
        prunable_bytes = 0
        if os.path.isdir(runtime.OUTPUT_FOLDER):
            for entry in os.scandir(runtime.OUTPUT_FOLDER):
                if not entry.is_file():
                    continue
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                output_count += 1
                output_bytes += size
                if _is_prunable_output(entry.name) and entry.name not in referenced:
                    prunable_count += 1
                    prunable_bytes += size

        upload_count = 0
        upload_bytes = 0
        if os.path.isdir(runtime.UPLOAD_FOLDER):
            for entry in os.scandir(runtime.UPLOAD_FOLDER):
                if not entry.is_file():
                    continue
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                upload_count += 1
                upload_bytes += size

        return jsonify(
            models=models,
            models_total_bytes=models_total,
            runtimes=runtimes,
            runtimes_total_bytes=runtimes_total,
            outputs={
                "file_count": output_count,
                "total_bytes": output_bytes,
                "prunable_count": prunable_count,
                "prunable_bytes": prunable_bytes,
            },
            uploads={
                "file_count": upload_count,
                "total_bytes": upload_bytes,
            },
            total_bytes=models_total + runtimes_total + output_bytes + upload_bytes,
        )

    @app.route("/api/models/<filename>", methods=["DELETE"])
    def delete_model(filename):
        """Delete an installed Whisper model unless an active transcription/download uses it."""
        if filename not in MODELS_INFO:
            return jsonify(error="Invalid model filename"), 400
        if runtime.jobs.is_model_in_use(filename):
            return jsonify(
                error="ไม่สามารถลบโมเดลที่กำลังใช้งานหรือกำลังดาวน์โหลดอยู่ได้",
                code="model_in_use",
            ), 409
        path = runtime.model_path(filename)
        if not os.path.exists(path):
            return jsonify(error="Model is not installed", code="model_not_found"), 404
        try:
            if os.path.isdir(path):
                freed_bytes = _dir_size_bytes(path)
                import shutil
                shutil.rmtree(path)
            else:
                freed_bytes = os.path.getsize(path)
                os.remove(path)
        except OSError as error:
            return jsonify(error=f"Failed to delete model: {error}"), 500
        safe_remove(path + ".tmp")
        safe_remove(path + ".tmp.zip")
        runtime.jobs.clear_finished_download("download", filename)
        return jsonify(deleted=True, filename=filename, freed_bytes=freed_bytes)

    @app.route("/api/storage/prune-outputs", methods=["POST"])
    def prune_outputs():
        """Remove old rendered .mp4/.srt/.tmp files in OUTPUT_FOLDER not tied to active/recent jobs."""
        referenced = runtime.jobs.referenced_output_files()
        deleted_files = []
        freed_bytes = 0
        if os.path.isdir(runtime.OUTPUT_FOLDER):
            for entry in os.scandir(runtime.OUTPUT_FOLDER):
                if not entry.is_file():
                    continue
                if not _is_prunable_output(entry.name) or entry.name in referenced:
                    continue
                try:
                    size = entry.stat().st_size
                    os.remove(entry.path)
                    freed_bytes += size
                    deleted_files.append(entry.name)
                except OSError:
                    pass
        return jsonify(
            deleted_count=len(deleted_files),
            freed_bytes=freed_bytes,
            deleted_files=deleted_files,
        )
