"""Tools Hub Flask application factory."""

from dataclasses import dataclass, replace
import json
import logging
import os
import queue
import sys
import tempfile
import threading
import uuid
from urllib.parse import urlsplit

from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from werkzeug.exceptions import HTTPException

from hub.plugin_install import (
    PluginInstallError,
    install_plugin_archive,
    recover_interrupted_installs,
    uninstall_plugin,
)
from hub.plugin_loader import PLUGIN_ADAPTER_VERSION, discover_plugins, load_all_plugins
from hub.version import HUB_VERSION
from hub.services.licenses import collect_plugin_licenses, read_plugin_license_file
from hub.services.process import get_default_process_group
from hub.services.storage import cleanup_storage, get_storage_summary, read_log_tail
from hub.services.tasks import HubTaskRegistry
from hub.services.updates import (
    DEFAULT_MANIFEST_URL,
    DOWNLOAD_TIMEOUT_SECONDS,
    MANIFEST_FETCH_TIMEOUT_SECONDS,
    MAX_MANIFEST_BYTES,
    MAX_PLUGIN_DOWNLOAD_BYTES,
    CoreArchiveError,
    CoreUpdateLaunchError,
    HubUpdateService,
    ManifestValidationError,
    UpdateConflictError,
    UpdateDownloadError,
    UpdateIntegrityError,
    UpdateNotFoundError,
    recover_core_updates,
    spawn_detached_core_updater,
)

MAX_PLUGIN_UPLOAD_BYTES = 2 * 1024 ** 3
UPLOAD_CHUNK_BYTES = 256 * 1024

SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SOURCE_DIR)


@dataclass(frozen=True)
class HubPaths:
    resource_root: str
    runtime_root: str
    bundled_plugins: str
    external_plugins: str
    tasks: object = None
    process_group: object = None

    def _under_runtime(self, category, plugin_id):
        path = os.path.abspath(os.path.join(self.runtime_root, category, plugin_id))
        os.makedirs(path, exist_ok=True)
        return path

    def plugin_data(self, plugin_id):
        return self._under_runtime(os.path.join("data", "plugins"), plugin_id)

    def plugin_models(self, plugin_id):
        return self._under_runtime("models", plugin_id)

    def plugin_runtimes(self, plugin_id):
        return self._under_runtime("runtimes", plugin_id)

    def plugin_uploads(self, plugin_id):
        return self._under_runtime("uploads", plugin_id)

    def plugin_outputs(self, plugin_id):
        return self._under_runtime("outputs", plugin_id)


def default_paths():
    frozen = bool(getattr(sys, "frozen", False))
    resource_root = os.path.abspath(getattr(sys, "_MEIPASS", PROJECT_ROOT))
    runtime_root = os.path.dirname(os.path.abspath(sys.executable)) if frozen else PROJECT_ROOT
    bundled_plugins = os.path.join(resource_root, "plugins")
    external_plugins = os.path.join(runtime_root, "plugins") if frozen else os.path.join(runtime_root, "external_plugins")
    if frozen:
        os.makedirs(external_plugins, exist_ok=True)
    return HubPaths(resource_root, runtime_root, bundled_plugins, external_plugins)


def configure_logging(runtime_root):
    logger = logging.getLogger("hub")
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    try:
        file_handler = logging.FileHandler(os.path.join(runtime_root, "hub.log"), encoding="utf-8")
    except OSError:
        file_handler = None
    if file_handler:
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(file_handler)
    if sys.stdout:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(logging.Formatter("[hub] %(message)s"))
        logger.addHandler(console)


def _is_loopback_host(host):
    try:
        parsed = urlsplit(f"//{host}")
    except ValueError:
        return False
    return (
        not parsed.username
        and not parsed.password
        and not parsed.path
        and not parsed.query
        and not parsed.fragment
        and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    )


def _is_trusted_local_request():
    """Block other websites and DNS-rebinding pages from driving privileged Hub endpoints."""
    if not _is_loopback_host(request.host):
        return False
    if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
        return False
    try:
        origin = urlsplit(request.headers.get("Origin", ""))
    except ValueError:
        return False
    if origin.scheme != "http" or origin.netloc.lower() != request.host.lower():
        return False
    return request.headers.get("X-Tools-Hub") == "1"


def _is_same_origin_local_request():
    """Enforce Tier 2 boundary on non-Hub mutating routes (including mounted Plugins)."""
    if not _is_loopback_host(request.host):
        return False
    if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
        return False
    origin = request.headers.get("Origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and parsed.netloc.lower() == request.host.lower()


def _stream_upload_to_file(upload, dest_path, max_bytes):
    total = 0
    stream = upload.stream
    with open(dest_path, "wb") as handle:
        while True:
            chunk = stream.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise OverflowError("Plugin ZIP is larger than 2 GB")
            handle.write(chunk)


def create_app(config=None):
    config = dict(config or {})
    raw_paths = config.pop("HUB_PATHS", default_paths())
    task_registry = config.pop("HUB_TASKS", None) or raw_paths.tasks or HubTaskRegistry()
    process_group = config.pop("HUB_PROCESS_GROUP", None) or raw_paths.process_group or get_default_process_group()
    paths = replace(raw_paths, tasks=task_registry, process_group=process_group)

    flask_app = Flask(
        __name__,
        template_folder=os.path.join(paths.resource_root, "hub", "templates"),
        static_folder=os.path.join(paths.resource_root, "hub", "static"),
    )
    flask_app.config.update(config)
    recover_interrupted_installs(paths.external_plugins)
    last_core_update = recover_core_updates(
        paths.runtime_root,
        result_path=flask_app.config.get("HUB_CORE_UPDATE_RESULT_PATH"),
    )
    plugins = discover_plugins([paths.bundled_plugins, paths.external_plugins])
    load_all_plugins(flask_app, plugins, paths)
    flask_app.extensions["hub_paths"] = paths
    flask_app.extensions["hub_plugins"] = plugins
    flask_app.extensions["hub_tasks"] = task_registry
    flask_app.extensions["hub_process_group"] = process_group

    instance_id = uuid.uuid4().hex
    lifecycle_lock = threading.Lock()
    lifecycle_state = {
        "restart_requested": False,
        "shutdown_requested": False,
        "restart_required": False,
    }

    def _plugin_install_success_payload(manifest, source="upload"):
        with lifecycle_lock:
            lifecycle_state["restart_required"] = True
        task_registry.publish({"type": "hub_state", "restart_required": True})
        updates = flask_app.extensions.get("hub_updates")
        if updates is not None and hasattr(updates, "mark_plugin_pending"):
            updates.mark_plugin_pending(
                manifest["id"],
                manifest["version"],
                staged=bool(manifest.get("_staged")),
            )
        logging.getLogger("hub").info(
            "Installed plugin %s v%s (%s); restart required",
            manifest["id"],
            manifest["version"],
            source,
        )
        payload = {
            "id": manifest["id"],
            "name": manifest.get("name", manifest["id"]),
            "version": manifest["version"],
            "restart_required": True,
        }
        if manifest.get("_staged"):
            payload["staged"] = True
        return payload
    def _plugin_display_name(plugin_id):
        for plugin in plugins:
            if plugin.get("id") == plugin_id:
                return plugin.get("name", plugin_id)
        return plugin_id

    @flask_app.before_request
    def enforce_local_security_boundary():
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return None
        if request.path.startswith("/api/hub/"):
            if not _is_trusted_local_request():
                return jsonify(error="Request refused: privileged Tools Hub actions require a same-origin Hub request"), 403
            return None
        if not _is_same_origin_local_request():
            return jsonify(error="Request refused: cross-origin requests are not allowed"), 403
        return None

    @flask_app.after_request
    def apply_default_framing_headers(response):
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        csp = response.headers.get("Content-Security-Policy")
        if not csp:
            response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        elif "frame-ancestors" not in csp.lower():
            response.headers["Content-Security-Policy"] = f"{csp.rstrip(' ;')}; frame-ancestors 'self'"
        return response

    @flask_app.errorhandler(413)
    def handle_payload_too_large(error):
        if request.path.startswith("/api/hub/"):
            return jsonify(error="Request payload is too large"), 413
        return error

    @flask_app.errorhandler(500)
    def handle_internal_error(error):
        if request.path.startswith("/api/hub/"):
            return jsonify(error="Internal Tools Hub server error"), 500
        return error

    @flask_app.errorhandler(Exception)
    def handle_unexpected_hub_error(error):
        if isinstance(error, HTTPException):
            if request.path.startswith("/api/hub/") and error.code == 413:
                return jsonify(error="Request payload is too large"), 413
            return error
        if request.path.startswith("/api/hub/"):
            logging.getLogger("hub").exception("Unhandled error on %s", request.path)
            return jsonify(error="Internal Tools Hub server error"), 500
        raise error

    @flask_app.route("/")
    def hub_dashboard():
        return render_template("hub.html")

    @flask_app.route("/api/hub/plugins")
    def hub_plugin_list():
        return jsonify([
            {
                "id": plugin.get("id"),
                "name": plugin.get("name", plugin.get("id", "unknown")),
                "description": plugin.get("description", ""),
                "icon": plugin.get("icon", "🔧"),
                "version": plugin.get("version", "0.0.0"),
                "url_prefix": plugin.get("url_prefix", "/"),
                "bundled": plugin.get("bundled", False),
                "loaded": plugin.get("_loaded", False),
                "error": plugin.get("_error"),
                "error_detail": plugin.get("_error_detail"),
            }
            for plugin in plugins
        ])

    @flask_app.post("/api/hub/plugins/install")
    def hub_install_plugin():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: plugins can only be installed from the Tools Hub page"), 403
        if (request.content_length or 0) > MAX_PLUGIN_UPLOAD_BYTES:
            return jsonify(error="Plugin ZIP is larger than 2 GB"), 413
        request.max_content_length = MAX_PLUGIN_UPLOAD_BYTES
        upload = request.files.get("package")
        if upload is None or not upload.filename:
            return jsonify(error="Choose a plugin ZIP file"), 400

        upload_dir = paths.external_plugins if os.path.isdir(paths.external_plugins) else paths.runtime_root
        os.makedirs(upload_dir, exist_ok=True)
        handle, zip_path = tempfile.mkstemp(prefix=".upload-", suffix=".zip", dir=upload_dir)
        os.close(handle)
        try:
            try:
                _stream_upload_to_file(upload, zip_path, MAX_PLUGIN_UPLOAD_BYTES)
            except OverflowError as error:
                return jsonify(error=str(error)), 413
            manifest = install_plugin_archive(zip_path, paths.external_plugins, paths.bundled_plugins)
        except PluginInstallError as error:
            return jsonify(error=str(error)), 400
        finally:
            try:
                os.remove(zip_path)
            except OSError:
                pass

        return jsonify(_plugin_install_success_payload(manifest, source="upload"))

    @flask_app.delete("/api/hub/plugins/<plugin_id>")
    def hub_uninstall_plugin(plugin_id):
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: plugins can only be uninstalled from the Tools Hub page"), 403
        if task_registry.has_active_tasks(plugin_id):
            name = _plugin_display_name(plugin_id)
            return jsonify(error=f"{name} is still working. Let it finish or cancel it before uninstalling."), 409
        try:
            result = uninstall_plugin(plugin_id, paths.external_plugins, paths.bundled_plugins)
        except PluginInstallError as error:
            status = 404 if "not installed" in str(error).lower() else 400
            return jsonify(error=str(error)), status
        with lifecycle_lock:
            lifecycle_state["restart_required"] = True
        task_registry.publish({"type": "hub_state", "restart_required": True})
        logging.getLogger("hub").info("Uninstalled plugin %s; restart required", plugin_id)
        return jsonify(result)

    def _execute_lifecycle_transition(action, callback, state_key, status_value, force=False):
        runtimes = flask_app.extensions.get("plugin_runtimes", {})
        with lifecycle_lock:
            if lifecycle_state[state_key]:
                return {"status": status_value, "instance_id": instance_id}, 200
            prepared, busy = [], []
            try:
                if not force:
                    for plugin in plugins:
                        runtime = runtimes.get(plugin.get("id"))
                        if not callable(getattr(runtime, "prepare_restart", None)):
                            continue
                        if runtime.prepare_restart():
                            prepared.append(runtime)
                        else:
                            busy.append(plugin.get("name", plugin["id"]))
                    for active_pid in task_registry.active_plugin_ids():
                        display = _plugin_display_name(active_pid)
                        if display not in busy:
                            busy.append(display)
                if not busy:
                    callback()
                    lifecycle_state[state_key] = True
                    return {"status": status_value, "instance_id": instance_id}, 200
                payload, status_code = (
                    {"error": f"{', '.join(busy)} is still working. Let it finish or cancel it, then {action}."},
                    409,
                )
            except Exception as error:
                logging.getLogger("hub").exception("%s failed", action.capitalize())
                payload, status_code = {"error": f"Could not {action} Tools Hub: {error}"}, 500
            for runtime in prepared:
                try:
                    runtime.cancel_restart()
                except Exception:
                    logging.getLogger("hub").exception("A plugin could not resume after a cancelled %s", action)
            return payload, status_code

    flask_app.extensions["hub_lifecycle_transition"] = _execute_lifecycle_transition

    def _run_lifecycle_transition(action, callback, state_key, status_value, force=False):
        payload, status_code = _execute_lifecycle_transition(
            action, callback, state_key, status_value, force=force
        )
        return jsonify(payload), status_code

    @flask_app.post("/api/hub/restart")
    def hub_restart():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: Tools Hub can only be restarted from its own page"), 403
        restart = flask_app.config.get("HUB_RESTART")
        if restart is None:
            return jsonify(error="Restart is only available when Tools Hub was started by its launcher"), 501
        return _run_lifecycle_transition("restart", restart, "restart_requested", "restarting")

    @flask_app.post("/api/hub/shutdown")
    def hub_shutdown():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: Tools Hub can only be shut down from its own page"), 403
        shutdown = flask_app.config.get("HUB_SHUTDOWN")
        if shutdown is None:
            return jsonify(error="Shutdown is only available when Tools Hub was started by its launcher"), 501
        body = request.get_json(silent=True) or {}
        force = bool(body.get("force")) if isinstance(body, dict) else False
        return _run_lifecycle_transition("shut down", shutdown, "shutdown_requested", "shutting_down", force=force)

    @flask_app.get("/api/hub/tasks")
    def hub_tasks():
        return jsonify(tasks=task_registry.list_active())

    @flask_app.post("/api/hub/tasks/<plugin_id>/<task_id>/cancel")
    def hub_cancel_task(plugin_id, task_id):
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: tasks can only be cancelled from the Tools Hub page"), 403
        ok, message, status_code = task_registry.cancel(plugin_id, task_id)
        if not ok:
            return jsonify(error=message), status_code
        return jsonify(ok=True, message=message), status_code

    @flask_app.get("/api/hub/events")
    def hub_events():
        once = request.args.get("once") == "1"

        def generate():
            if once:
                with lifecycle_lock:
                    restart_required = lifecycle_state["restart_required"]
                snapshot = {
                    "type": "snapshot",
                    "tasks": task_registry.list_active(),
                    "restart_required": restart_required,
                }
                yield f"event: snapshot\ndata: {json.dumps(snapshot)}\n\n"
                return
            subscriber = task_registry.subscribe()
            try:
                with lifecycle_lock:
                    restart_required = lifecycle_state["restart_required"]
                snapshot = {
                    "type": "snapshot",
                    "tasks": task_registry.list_active(),
                    "restart_required": restart_required,
                }
                yield f"event: snapshot\ndata: {json.dumps(snapshot)}\n\n"
                while True:
                    try:
                        event = subscriber.get(timeout=15.0)
                        if event is None:
                            return
                        event_type = event.get("type", "message")
                        yield f"event: {event_type}\ndata: {json.dumps(event)}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            finally:
                task_registry.unsubscribe(subscriber)

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @flask_app.get("/api/hub/storage")
    def hub_storage():
        return jsonify(get_storage_summary(paths, plugins))

    @flask_app.post("/api/hub/storage/cleanup")
    def hub_storage_cleanup():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: storage cleanup can only be run from the Tools Hub page"), 403
        body = request.get_json(silent=True)
        if body is None:
            body = {}
        if not isinstance(body, dict):
            return jsonify(error="Expected a JSON object"), 400
        plugin_id = body.get("plugin_id")
        categories = body.get("categories", ["outputs", "uploads"])
        max_age_hours = body.get("max_age_hours", 24.0)
        try:
            result = cleanup_storage(
                paths,
                plugin_id=plugin_id,
                categories=categories,
                max_age_hours=max_age_hours,
                active_plugins=task_registry.active_plugin_ids(),
            )
        except ValueError as error:
            return jsonify(error=str(error)), 400
        return jsonify(result)

    @flask_app.get("/api/hub/logs")
    def hub_logs():
        filename = request.args.get("file", "hub.log")
        raw_lines = request.args.get("lines", "200")
        try:
            max_lines = int(raw_lines)
        except ValueError:
            return jsonify(error="lines must be an integer"), 400
        try:
            result = read_log_tail(paths.runtime_root, filename=filename, max_lines=max_lines)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        return jsonify(result)

    @flask_app.get("/api/hub/licenses")
    def hub_licenses():
        return jsonify({"plugins": collect_plugin_licenses(plugins)})

    @flask_app.get("/api/hub/licenses/<plugin_id>/<path:filename>")
    def hub_license_file(plugin_id, filename):
        content, error_code = read_plugin_license_file(plugins, plugin_id, filename)
        if error_code == "invalid_filename":
            return jsonify(error="Invalid license filename"), 400
        if error_code == "not_found":
            return jsonify(error="License file not found"), 404
        return jsonify(plugin_id=plugin_id, filename=filename, content=content)

    hub_version = str(flask_app.config.get("HUB_VERSION") or HUB_VERSION)
    is_testing = bool(flask_app.config.get("TESTING"))
    update_service = flask_app.config.get("HUB_UPDATE_SERVICE") or HubUpdateService(
        hub_version=hub_version,
        adapter_version=PLUGIN_ADAPTER_VERSION,
        plugins_provider=lambda: plugins,
        active_tasks_provider=lambda: [_plugin_display_name(pid) for pid in task_registry.active_plugin_ids()],
        manifest_url=flask_app.config.get("HUB_UPDATE_MANIFEST_URL", DEFAULT_MANIFEST_URL),
        allowed_base_url=flask_app.config.get("HUB_UPDATE_BASE_URL") if is_testing else None,
        allow_test_http=is_testing,
        offline_mode=flask_app.config.get("HUB_UPDATE_OFFLINE"),
        timeout_seconds=flask_app.config.get("HUB_UPDATE_TIMEOUT_SECONDS", MANIFEST_FETCH_TIMEOUT_SECONDS),
        download_timeout_seconds=flask_app.config.get("HUB_UPDATE_DOWNLOAD_TIMEOUT_SECONDS", DOWNLOAD_TIMEOUT_SECONDS),
        max_manifest_bytes=flask_app.config.get("HUB_UPDATE_MAX_MANIFEST_BYTES", MAX_MANIFEST_BYTES),
        max_download_bytes=flask_app.config.get("HUB_UPDATE_MAX_DOWNLOAD_BYTES", MAX_PLUGIN_DOWNLOAD_BYTES),
        is_frozen=flask_app.config.get("HUB_IS_FROZEN"),
        last_core_update=last_core_update,
        runtime_root=paths.runtime_root,
        core_update_result_path=flask_app.config.get("HUB_CORE_UPDATE_RESULT_PATH"),
    )
    flask_app.extensions["hub_updates"] = update_service

    class _CoreLifecycleAbort(Exception):
        def __init__(self, payload, status_code):
            super().__init__(payload.get("error", "Lifecycle transition aborted"))
            self.payload = payload
            self.status_code = status_code

    def _read_saved_port_file():
        try:
            with open(os.path.join(paths.runtime_root, "hub_port.txt"), encoding="utf-8") as handle:
                port_num = int(handle.read().strip())
        except (OSError, ValueError):
            return None
        return port_num if 1 <= port_num <= 65535 else None

    def _resolve_hub_port():
        host_port = None
        if request.host:
            try:
                host_port = urlsplit(f"//{request.host}").port
            except ValueError:
                host_port = None
        for candidate in (
            flask_app.config.get("HUB_PORT"),
            os.environ.get("PORT"),
            _read_saved_port_file(),
            host_port,
            request.environ.get("SERVER_PORT"),
        ):
            if candidate is None or candidate == "":
                continue
            try:
                port_num = int(candidate)
            except (TypeError, ValueError):
                continue
            if 1 <= port_num <= 65535:
                return port_num
        return None

    @flask_app.get("/api/hub/updates/status")
    def hub_updates_status():
        return jsonify(update_service.get_status())

    @flask_app.post("/api/hub/updates/check")
    def hub_updates_check():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: update checks can only be triggered from the Tools Hub page"), 403
        return jsonify(update_service.check_for_updates(force=True))

    @flask_app.post("/api/hub/updates/plugins/<plugin_id>")
    def hub_updates_install_plugin(plugin_id):
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: plugin updates can only be triggered from the Tools Hub page"), 403
        active_pids = task_registry.active_plugin_ids()
        if active_pids:
            names = ", ".join(_plugin_display_name(pid) for pid in active_pids)
            return jsonify(error=f"{names} is still working. Let it finish or cancel it before updating."), 409
        try:
            manifest = update_service.install_plugin_from_catalog(
                plugin_id,
                external_plugins_dir=paths.external_plugins,
                bundled_plugins_dir=paths.bundled_plugins,
                runtime_root=paths.runtime_root,
            )
        except UpdateConflictError as error:
            return jsonify(error=str(error)), 409
        except UpdateNotFoundError as error:
            return jsonify(error=str(error)), 404
        except (ManifestValidationError, UpdateIntegrityError, PluginInstallError) as error:
            return jsonify(error=str(error)), 400
        except UpdateDownloadError as error:
            return jsonify(error=str(error)), 502
        return jsonify(_plugin_install_success_payload(manifest, source="catalog"))

    @flask_app.post("/api/hub/updates/core")
    def hub_updates_apply_core():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: Hub core updates can only be triggered from the Tools Hub page"), 403
        active_pids = task_registry.active_plugin_ids()
        if active_pids:
            names = ", ".join(_plugin_display_name(pid) for pid in active_pids)
            return jsonify(error=f"{names} is still working. Let it finish or cancel it before updating."), 409
        with lifecycle_lock:
            if lifecycle_state["shutdown_requested"]:
                return jsonify(error="Tools Hub is already shutting down."), 409
        if not update_service.is_frozen:
            return jsonify(
                error="Hub core self-update only applies to packaged portable builds (cannot self-update when running from source)."
            ), 409

        handoff_callback = flask_app.config.get("HUB_CORE_UPDATE_HANDOFF")
        shutdown_callback = flask_app.config.get("HUB_SHUTDOWN")
        if handoff_callback is None and not callable(shutdown_callback):
            return jsonify(error="Hub core update is only available when Tools Hub was started by its launcher"), 501

        port = _resolve_hub_port()
        if port is None:
            return jsonify(error="Could not determine Tools Hub listening port for update handoff"), 500

        launch_args = sys.argv[1:] if getattr(sys, "frozen", False) else []

        def execute_handoff(handoff_context):
            def do_handoff():
                if callable(handoff_callback):
                    handoff_callback(handoff_context)
                else:
                    spawn_detached_core_updater(handoff_context)
                if callable(shutdown_callback):
                    shutdown_callback()

            payload, status_code = _execute_lifecycle_transition(
                "update", do_handoff, "shutdown_requested", "shutting_down", force=False
            )
            if status_code != 200:
                raise _CoreLifecycleAbort(payload, status_code)
            return payload

        try:
            handoff_context, lifecycle_payload = update_service.apply_core_update(
                runtime_root=paths.runtime_root,
                resource_root=paths.resource_root,
                port=port,
                launch_args=launch_args,
                result_path=flask_app.config.get("HUB_CORE_UPDATE_RESULT_PATH"),
                handoff_executor=execute_handoff,
            )
        except _CoreLifecycleAbort as error:
            return jsonify(error.payload), error.status_code
        except UpdateConflictError as error:
            return jsonify(error=str(error)), 409
        except UpdateNotFoundError as error:
            return jsonify(error=str(error)), 404
        except (ManifestValidationError, UpdateIntegrityError, CoreArchiveError) as error:
            return jsonify(error=str(error)), 400
        except UpdateDownloadError as error:
            return jsonify(error=str(error)), 502
        except CoreUpdateLaunchError as error:
            return jsonify(error=str(error)), 500

        return jsonify(
            status="updating",
            from_version=handoff_context["from_version"],
            to_version=handoff_context["to_version"],
            instance_id=(lifecycle_payload or {}).get("instance_id", instance_id),
            port=handoff_context["port"],
            staging_dir=handoff_context["staging_dir"],
            restart_required=True,
        )

    @flask_app.route("/api/hub/health")
    def hub_health():
        loaded = [plugin["id"] for plugin in plugins if plugin.get("_loaded")]
        with lifecycle_lock:
            restart_required = lifecycle_state["restart_required"]
        return jsonify(
            app="tools-hub",
            status="ok",
            version=hub_version,
            adapter_version=PLUGIN_ADAPTER_VERSION,
            instance_id=instance_id,
            plugins_loaded=len(loaded),
            loaded_plugin_ids=loaded,
            restart_required=restart_required,
            can_restart=callable(flask_app.config.get("HUB_RESTART")),
            can_shutdown=callable(flask_app.config.get("HUB_SHUTDOWN")),
        )

    return flask_app


_default_app = None
_default_app_lock = threading.Lock()


def __getattr__(name):
    global _default_app
    if name == "app":
        with _default_app_lock:
            if _default_app is None:
                paths = default_paths()
                configure_logging(paths.runtime_root)
                _default_app = create_app({"HUB_PATHS": paths})
            return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
