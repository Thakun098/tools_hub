"""Tools Hub Flask application factory."""

from dataclasses import dataclass
import logging
import os
import sys
import tempfile
import threading
import uuid
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request

from hub.plugin_install import PluginInstallError, install_plugin_archive, recover_interrupted_installs
from hub.plugin_loader import discover_plugins, load_all_plugins

MAX_PLUGIN_UPLOAD_BYTES = 2 * 1024 ** 3


SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SOURCE_DIR)


@dataclass(frozen=True)
class HubPaths:
    resource_root: str
    runtime_root: str
    bundled_plugins: str
    external_plugins: str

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


def _is_trusted_local_request():
    """Block other websites and DNS-rebinding pages from driving privileged Hub endpoints."""
    if urlsplit(f"//{request.host}").hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False
    origin = urlsplit(request.headers.get("Origin", ""))
    if origin.scheme != "http" or origin.netloc.lower() != request.host.lower():
        return False
    return request.headers.get("X-Tools-Hub") == "1"


def create_app(config=None):
    config = dict(config or {})
    paths = config.pop("HUB_PATHS", default_paths())
    flask_app = Flask(
        __name__,
        template_folder=os.path.join(paths.resource_root, "hub", "templates"),
        static_folder=os.path.join(paths.resource_root, "hub", "static"),
    )
    flask_app.config.update(config)
    recover_interrupted_installs(paths.external_plugins)
    plugins = discover_plugins([paths.bundled_plugins, paths.external_plugins])
    load_all_plugins(flask_app, plugins, paths)
    flask_app.extensions["hub_paths"] = paths
    flask_app.extensions["hub_plugins"] = plugins
    instance_id = uuid.uuid4().hex
    restart_lock = threading.Lock()
    restart_state = {"requested": False}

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
        handle, zip_path = tempfile.mkstemp(suffix=".zip")
        os.close(handle)
        try:
            upload.save(zip_path)
            manifest = install_plugin_archive(zip_path, paths.external_plugins, paths.bundled_plugins)
        except PluginInstallError as error:
            return jsonify(error=str(error)), 400
        finally:
            os.remove(zip_path)
        logging.getLogger("hub").info("Installed plugin %s v%s; restart required", manifest["id"], manifest["version"])
        return jsonify(
            id=manifest["id"],
            name=manifest.get("name", manifest["id"]),
            version=manifest["version"],
            restart_required=True,
        )

    @flask_app.post("/api/hub/restart")
    def hub_restart():
        if not _is_trusted_local_request():
            return jsonify(error="Request refused: Tools Hub can only be restarted from its own page"), 403
        restart = flask_app.config.get("HUB_RESTART")
        if restart is None:
            return jsonify(error="Restart is only available when Tools Hub was started by its launcher"), 501
        runtimes = flask_app.extensions.get("plugin_runtimes", {})
        with restart_lock:
            if restart_state["requested"]:
                return jsonify(status="restarting", instance_id=instance_id)
            prepared, busy = [], []
            try:
                for plugin in plugins:
                    runtime = runtimes.get(plugin.get("id"))
                    if not callable(getattr(runtime, "prepare_restart", None)):
                        continue
                    if runtime.prepare_restart():
                        prepared.append(runtime)
                    else:
                        busy.append(plugin.get("name", plugin["id"]))
                if not busy:
                    restart()
                    restart_state["requested"] = True
                    return jsonify(status="restarting", instance_id=instance_id)
                response = jsonify(error=f"{', '.join(busy)} is still working. Let it finish or cancel it, then restart."), 409
            except Exception as error:
                logging.getLogger("hub").exception("Restart failed")
                response = jsonify(error=f"Could not restart Tools Hub: {error}"), 500
            for runtime in prepared:
                try:
                    runtime.cancel_restart()
                except Exception:
                    logging.getLogger("hub").exception("A plugin could not resume after a cancelled restart")
            return response

    @flask_app.route("/api/hub/health")
    def hub_health():
        loaded = [plugin["id"] for plugin in plugins if plugin.get("_loaded")]
        return jsonify(
            app="tools-hub", status="ok", instance_id=instance_id, plugins_loaded=len(loaded), loaded_plugin_ids=loaded
        )

    return flask_app


_default_paths = default_paths()
configure_logging(_default_paths.runtime_root)
app = create_app({"HUB_PATHS": _default_paths})
