import hashlib
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from toolshub_image_universal_tools.model_downloads import ModelDownloadManager
from toolshub_image_universal_tools.runtime import RestartPreparedError


class FakeHubTasks:
    def __init__(self):
        self.events = []
        self.callbacks = {}
        self._lock = threading.Lock()

    def report(self, plugin_id, task_id, title, stage="", status="running", progress=0.0, eta_seconds=None, cancel_callback=None):
        with self._lock:
            self.events.append({
                "plugin_id": plugin_id,
                "task_id": task_id,
                "title": title,
                "stage": stage,
                "status": status,
                "progress": progress,
            })
            if cancel_callback is not None:
                self.callbacks[(plugin_id, task_id)] = cancel_callback
            elif status in {"completed", "failed", "cancelled"}:
                self.callbacks.pop((plugin_id, task_id), None)

    def cancel(self, plugin_id, task_id):
        with self._lock:
            cb = self.callbacks.get((plugin_id, task_id))
        if cb:
            cb()


class FakeCatalog:
    def __init__(self, model):
        self.model = model

    def get(self, model_id):
        if model_id != self.model["id"]:
            raise KeyError(model_id)
        return dict(self.model)

    def all(self):
        return [dict(self.model)]

    @staticmethod
    def model_path(root, model):
        return str(Path(root) / model["file_name"])


class ModelDownloadTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source.onnx"
        self.source.write_bytes(b"model-payload" * 1000)
        payload = self.source.read_bytes()
        self.model = {
            "id": "test-model",
            "file_name": "installed.onnx",
            "size_bytes": len(payload),
            "checksum": f"md5:{hashlib.md5(payload).hexdigest()}",
            "url": self.source.as_uri(),
            "tier": "Test",
        }
        self.destination = self.root / "models"
        self.destination.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _wait(self, manager):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = manager.list_models()[0]
            if state["download_status"] != "downloading":
                return state
            time.sleep(.02)
        self.fail("model download did not finish")

    def test_atomic_verified_download(self):
        manager = ModelDownloadManager(FakeCatalog(self.model), str(self.destination))
        manager.start("test-model")
        state = self._wait(manager)
        self.assertEqual(state["download_status"], "completed")
        self.assertTrue(state["installed"])
        self.assertTrue(manager.verify("test-model"))
        self.assertFalse((self.destination / "installed.onnx.part").exists())

    def test_bad_checksum_never_installs(self):
        model = dict(self.model, checksum="md5:" + "0" * 32)
        hub_tasks = FakeHubTasks()
        manager = ModelDownloadManager(FakeCatalog(model), str(self.destination), hub_tasks=hub_tasks)
        manager.start("test-model")
        state = self._wait(manager)
        self.assertEqual(state["download_status"], "failed")
        self.assertFalse(state["installed"])
        self.assertFalse((self.destination / "installed.onnx").exists())
        self.assertEqual(hub_tasks.events[-1]["status"], "failed")

    def test_download_reports_progress_and_can_be_cancelled_from_hub_tasks(self):
        hub_tasks = FakeHubTasks()
        manager = ModelDownloadManager(FakeCatalog(self.model), str(self.destination), hub_tasks=hub_tasks)
        started_evt = threading.Event()
        release_evt = threading.Event()
        payload = self.source.read_bytes()
        half = len(payload) // 2

        class SlowStream:
            def __init__(self):
                self._chunks = [payload[:half], payload[half:], b""]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _size=-1):
                chunk = self._chunks.pop(0)
                if len(self._chunks) == 1:
                    started_evt.set()
                    release_evt.wait(timeout=5)
                return chunk

        with mock.patch("toolshub_image_universal_tools.model_downloads.urllib.request.urlopen", return_value=SlowStream()):
            try:
                manager.start("test-model")
                self.assertTrue(started_evt.wait(timeout=3))
                self.assertFalse(manager.close_admission())
                self.assertTrue(any(e["status"] == "running" for e in hub_tasks.events))
                hub_tasks.cancel("image_universal_tools", "model:test-model")
            finally:
                release_evt.set()
            state = self._wait(manager)

        self.assertEqual(state["download_status"], "cancelled")
        self.assertEqual(hub_tasks.events[-1]["status"], "cancelled")
        self.assertTrue(manager.close_admission())
        with self.assertRaises(RestartPreparedError):
            manager.start("test-model")
        manager.reopen_admission()
        manager.start("test-model")
        self.assertEqual(self._wait(manager)["download_status"], "completed")
        self.assertEqual(hub_tasks.events[-1]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
