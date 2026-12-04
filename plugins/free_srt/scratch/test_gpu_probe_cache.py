import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from toolshub_free_srt.app_factory import create_runtime_app
from toolshub_free_srt import installers


class GpuProbeCacheTestCase(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        app = create_runtime_app({"APP_DIR": temp}, name=__name__)
        app.config.update(TESTING=True)
        self.runtime = app.extensions["free_srt_runtime"]
        self.client = app.test_client()

        self.executable = Path(self.runtime.GPU_RUNTIME_FOLDER) / "vulkan" / "whisper-cli.exe"
        self.executable.parent.mkdir()
        self.executable.write_bytes(b"fake whisper-cli")
        installed = {"executable": str(self.executable)}
        self.enterContext(patch.object(
            self.runtime, "installed_gpu_runtime", side_effect={"vulkan": installed}.get,
        ))
        self.enterContext(patch.object(installers, "runtime_environment", return_value={}))
        self.run_probe = self.enterContext(patch.object(installers.subprocess, "run"))
        self.run_probe.return_value = subprocess.CompletedProcess(
            [str(self.executable), "-h"], 0, b"", b"ggml_vulkan: Found 1 Vulkan devices",
        )

    def vulkan_status(self):
        status = self.runtime.compute_backend_status()
        backend = next(item for item in status["backends"] if item["id"] == "vulkan")
        return backend["installed"], backend["available"], backend["error"]

    def test_compute_backend_status_reuses_probe(self):
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 1)
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 1)

    def test_executable_mtime_change_reprobes_once(self):
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 1)

        stat = self.executable.stat()
        os.utime(self.executable, ns=(stat.st_atime_ns, stat.st_mtime_ns - 2_000_000_000))
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 2)
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 2)

    def test_resolve_compute_backend_reuses_status_probe(self):
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 1)
        self.assertEqual(self.runtime.resolve_compute_backend("gpu", "vulkan"), "vulkan")
        self.assertEqual(self.run_probe.call_count, 1)

    def test_probe_endpoint_always_probes_and_refreshes_cache(self):
        self.assertEqual(self.vulkan_status(), (True, True, None))
        self.assertEqual(self.run_probe.call_count, 1)

        response = self.client.post("/api/compute/backends/vulkan/probe")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"backend": "vulkan", "available": True, "error": None})
        self.assertEqual(self.run_probe.call_count, 2)

        self.run_probe.return_value = subprocess.CompletedProcess(
            [str(self.executable), "-h"], 1, b"", b"Vulkan device unavailable",
        )
        response = self.client.post("/api/compute/backends/vulkan/probe")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "backend": "vulkan", "available": False, "error": "Vulkan device unavailable",
        })
        self.assertEqual(self.run_probe.call_count, 3)

        self.assertEqual(self.vulkan_status(), (True, False, "Vulkan device unavailable"))
        self.assertEqual(self.run_probe.call_count, 3)
