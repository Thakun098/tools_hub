"""Side-effect-light factory used by the Hub adapter."""

from dataclasses import dataclass
import os
import threading

from .jobs import JobManager
from .model_catalog import ModelCatalog
from .model_downloads import ModelDownloadManager
from .routes import attach_routes
from .runtime import EngineRunner, RuntimeConfig
from .uploads import UploadStore


@dataclass
class RuntimeContext:
    config: RuntimeConfig
    uploads: UploadStore
    models: ModelDownloadManager
    jobs: JobManager
    plugin_id: str = "image_universal_tools"
    hub_tasks: object = None
    process_group: object = None

    def __post_init__(self):
        self._lifecycle_lock = threading.RLock()

    def prepare_restart(self):
        with self._lifecycle_lock:
            if self.models.has_active_downloads():
                return False
            if not self.jobs.close_admission():
                return False
            if not self.models.close_admission():
                self.jobs.reopen_admission()
                return False
            return True

    def cancel_restart(self):
        with self._lifecycle_lock:
            self.jobs.reopen_admission()
            self.models.reopen_admission()


def build_runtime_config(**values):
    return RuntimeConfig(**{key: os.path.abspath(value) if key != "url_prefix" else value for key, value in values.items()})


def create_runtime_context(
    config,
    *,
    plugin_id="image_universal_tools",
    hub_tasks=None,
    process_group=None,
):
    for path in (
        config.data_root,
        config.model_root,
        config.runtime_root,
        config.upload_root,
        config.output_root,
    ):
        os.makedirs(path, exist_ok=True)
    catalog = ModelCatalog(os.path.join(config.resource_root, "model_catalog.json"))
    uploads = UploadStore(config.upload_root)
    models = ModelDownloadManager(
        catalog,
        config.model_root,
        hub_tasks=hub_tasks,
        plugin_id=plugin_id,
    )
    jobs = JobManager(
        upload_store=uploads,
        model_catalog=catalog,
        model_downloads=models,
        model_root=config.model_root,
        output_root=config.output_root,
        runtime_root=config.runtime_root,
        engine_runner=EngineRunner(config.resource_root),
        hub_tasks=hub_tasks,
        process_group=process_group,
        plugin_id=plugin_id,
    )
    return RuntimeContext(
        config=config,
        uploads=uploads,
        models=models,
        jobs=jobs,
        plugin_id=plugin_id,
        hub_tasks=hub_tasks,
        process_group=process_group,
    )


def register_routes(blueprint, runtime):
    attach_routes(blueprint, runtime)
