"""Standalone Flask entry point for FreeSRT."""

import os
import sys

from toolshub_free_srt.app_factory import create_runtime_app


_SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else _SOURCE_DIR


def create_app(config=None):
    """Create an app with isolated Runtime state and configured paths."""
    values = dict(config or {})
    values.setdefault("APP_DIR", _DEFAULT_APP_DIR)
    values.setdefault("RESOURCE_DIR", getattr(sys, "_MEIPASS", _SOURCE_DIR))
    return create_runtime_app(values, name=__name__)


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
