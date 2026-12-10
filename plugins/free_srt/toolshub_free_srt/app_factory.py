"""Factory helpers used by the Tools Hub adapter."""

import os
from flask import Flask

from toolshub_free_srt.runtime import Runtime


def build_runtime_config(**values):
    resource_root = os.path.abspath(values["resource_root"])
    hub_paths = values.get("hub_paths")
    hub_tasks = values.get("hub_tasks")
    if hub_tasks is None and hub_paths is not None:
        hub_tasks = getattr(hub_paths, "tasks", None)
    process_group = values.get("process_group")
    if process_group is None and hub_paths is not None:
        process_group = getattr(hub_paths, "process_group", None)
    return {
        "APP_DIR": os.path.abspath(values["data_root"]),
        "RESOURCE_DIR": resource_root,
        "DATA_FOLDER": os.path.abspath(values["data_root"]),
        "MODEL_FOLDER": os.path.abspath(values["model_root"]),
        "GPU_RUNTIME_FOLDER": os.path.abspath(values["runtime_root"]),
        "UPLOAD_FOLDER": os.path.abspath(values["upload_root"]),
        "OUTPUT_FOLDER": os.path.abspath(values["output_root"]),
        "URL_PREFIX": str(values.get("url_prefix", "")).rstrip("/"),
        "HUB_TASKS": hub_tasks,
        "PROCESS_GROUP": process_group,
    }


def create_runtime(config):
    """Construct the per-app Runtime from the public path configuration."""
    config = dict(config or {})
    app_dir = os.path.abspath(config.get("APP_DIR", os.getcwd()))
    resource_dir = os.path.abspath(config.get("RESOURCE_DIR", os.getcwd()))
    data_dir = os.path.abspath(config.get("DATA_FOLDER", os.path.join(app_dir, "data")))
    runtime = Runtime(
        app_dir=app_dir,
        resource_dir=resource_dir,
        upload_folder=config.get("UPLOAD_FOLDER", os.path.join(app_dir, "uploads")),
        model_folder=config.get("MODEL_FOLDER", os.path.join(app_dir, "models")),
        output_folder=config.get("OUTPUT_FOLDER", os.path.join(app_dir, "outputs")),
        data_folder=data_dir,
        glossary_path=os.path.join(data_dir, "glossary.json"),
        preferences_path=os.path.join(data_dir, "preferences.json"),
        editor_backup_path=os.path.join(data_dir, "editor-backup.json"),
        gpu_runtime_folder=config.get("GPU_RUNTIME_FOLDER", os.path.join(app_dir, "gpu-runtimes")),
        url_prefix=config.get("URL_PREFIX", ""),
        hub_tasks=config.get("HUB_TASKS"),
        process_group=config.get("PROCESS_GROUP"),
    )
    for folder in (runtime.UPLOAD_FOLDER, runtime.MODEL_FOLDER, runtime.OUTPUT_FOLDER, runtime.DATA_FOLDER, runtime.GPU_RUNTIME_FOLDER):
        os.makedirs(folder, exist_ok=True)
    return runtime


def register_routes(target, runtime):
    from toolshub_free_srt.routes.transcription import register_transcription_routes
    from toolshub_free_srt.routes.video import register_video_routes
    from toolshub_free_srt.routes.editor import register_editor_routes

    register_transcription_routes(target, runtime)
    register_video_routes(target, runtime)
    register_editor_routes(target, runtime)


def create_runtime_app(config, *, name):
    runtime = create_runtime(config)
    app = Flask(
        name,
        template_folder=os.path.join(runtime.RESOURCE_DIR, "templates"),
        static_folder=os.path.join(runtime.RESOURCE_DIR, "static"),
        static_url_path=(runtime.URL_PREFIX + "/static") if runtime.URL_PREFIX else "/static",
    )
    register_routes(app, runtime)
    app.extensions["free_srt_runtime"] = runtime
    return app
