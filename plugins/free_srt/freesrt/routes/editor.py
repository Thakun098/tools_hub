"""Routes for preferences, recovery data, glossary, and SRT editing."""

import io
import json
import os

from flask import jsonify, request, send_file, send_from_directory

from . import json_object_body
from ..files import atomic_write_json, read_json_object, safe_remove
from ..glossary import validate_glossary
from ..subtitles import parse_srt, serialize_srt, serialize_txt, write_srt_atomic


def register_editor_routes(app, runtime):
    """Register editor routes against one explicit Runtime and stateless helpers."""

    @app.route("/api/preferences", methods=["GET", "PUT"])
    def preferences():
        if request.method == "GET":
            return jsonify(read_json_object(runtime.PREFERENCES_PATH))
        try:
            current = read_json_object(runtime.PREFERENCES_PATH)
            normalized = runtime.normalize_preferences(request.get_json(silent=True) or {}, current)
            atomic_write_json(runtime.PREFERENCES_PATH, normalized)
            return jsonify(normalized)
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/editor-backup", methods=["GET", "PUT", "DELETE"])
    def editor_backup():
        if request.method == "GET":
            backup = read_json_object(runtime.EDITOR_BACKUP_PATH)
            if not backup:
                return jsonify(available=False)
            return jsonify(
                available=True, saved_at=backup.get("saved_at"), input_name=backup.get("input_name"),
                cue_count=backup.get("cue_count"), dirty=backup.get("dirty", True),
            )
        if request.method == "DELETE":
            safe_remove(runtime.EDITOR_BACKUP_PATH)
            safe_remove(runtime.EDITOR_BACKUP_PATH + ".tmp")
            return jsonify(available=False)
        try:
            backup = runtime.normalize_editor_backup(request.get_json(silent=True) or {})
            atomic_write_json(runtime.EDITOR_BACKUP_PATH, backup)
            return jsonify(
                saved_at=backup["saved_at"], input_name=backup["input_name"],
                cue_count=backup["cue_count"],
            )
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400

    @app.route("/api/editor-backup/restore", methods=["POST"])
    def restore_editor_backup():
        backup = read_json_object(runtime.EDITOR_BACKUP_PATH)
        if not backup:
            return jsonify(error="ไม่พบคำบรรยายสำรอง"), 404
        try:
            cues = parse_srt(str(backup.get("content", "")))
            content = serialize_srt(cues)
            task_id = runtime.restore_editor_backup(
                backup, content, cues[-1]["end_ms"] / 1000, write_srt_atomic,
            )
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
        with runtime.state_lock:
            job = runtime.transcriptions.get(task_id)
            if not job or job["status"] != "completed" or not job["srt_filename"]:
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
        with runtime.state_lock:
            job = runtime.transcriptions.get(task_id)
            if not job or job["status"] != "completed":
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
        with runtime.state_lock:
            job = runtime.transcriptions.get(task_id)
            if not job or job["status"] != "completed" or not job["srt_filename"]:
                return jsonify(error="Result file not found or transcription not completed"), 404
            filename = job["srt_filename"]
        if not os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, filename)):
            return jsonify(error="SRT file does not exist on disk"), 404
        return send_from_directory(runtime.OUTPUT_FOLDER, filename, as_attachment=True, download_name="transcription.srt")

    @app.route("/api/download/<task_id>/txt")
    def download_txt(task_id):
        with runtime.state_lock:
            job = runtime.transcriptions.get(task_id)
            if not job or job["status"] != "completed" or not job["srt_filename"]:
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
                download_name="transcription.txt",
                mimetype="text/plain; charset=utf-8",
            )
        except (ValueError, OSError) as error:
            return jsonify(error=f"Failed to export TXT: {error}"), 500

    @app.route("/api/preview/<task_id>")
    def preview_srt(task_id):
        with runtime.state_lock:
            job = runtime.transcriptions.get(task_id)
            if not job or job["status"] != "completed" or not job["srt_filename"]:
                return jsonify(error="Result file not found or transcription not completed"), 404
            path = os.path.join(runtime.OUTPUT_FOLDER, job["srt_filename"])
        if not os.path.exists(path):
            return jsonify(error="SRT file does not exist on disk"), 404
        try:
            with open(path, "r", encoding="utf-8") as subtitle_file:
                return jsonify(content=subtitle_file.read())
        except OSError as error:
            return jsonify(error=f"Failed to read SRT: {error}"), 500
