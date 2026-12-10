"""Pytest fixtures for FreeSRT backend tests."""

import os
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from toolshub_free_srt.app_factory import build_runtime_config, create_runtime_app  # noqa: E402


@pytest.fixture
def make_app(tmp_path):
    """Create an isolated FreeSRT Flask app and Runtime in a temp directory."""
    def _factory(*, hub_tasks=None, process_group=None, hub_paths=None):
        config = build_runtime_config(
            resource_root=str(PLUGIN_ROOT),
            data_root=str(tmp_path / "data"),
            model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtimes"),
            upload_root=str(tmp_path / "uploads"),
            output_root=str(tmp_path / "outputs"),
            url_prefix="",
            hub_tasks=hub_tasks,
            process_group=process_group,
            hub_paths=hub_paths,
        )
        app = create_runtime_app(config, name="free_srt_test")
        app.config["TESTING"] = True
        runtime = app.extensions["free_srt_runtime"]
        return app, runtime, app.test_client()

    return _factory
