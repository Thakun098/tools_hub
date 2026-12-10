import io
import json
import os
import tempfile
import unittest
import uuid
import zipfile

from hub.app import HubPaths, create_app

LOCAL_HEADERS = {"Origin": "http://localhost", "X-Tools-Hub": "1"}


def plugin_zip(plugin_id="demo", version="1.0.0", package=None, register_body=None, extra=None, manifest_id=None):
    package = package or f"toolshub_demo_{uuid.uuid4().hex[:8]}"
    register_body = register_body or (
        "    bp = Blueprint(manifest['id'], __name__)\n"
        "    bp.add_url_rule('/', 'index', lambda: manifest['version'])\n"
        "    return PluginRegistration(blueprint=bp)\n"
    )
    manifest = {
        "id": manifest_id or plugin_id,
        "name": "Demo",
        "version": version,
        "adapter_version": "1.0.0",
        "url_prefix": f"/{plugin_id}",
        "entry_point": "__init__:register",
        "python_package": package,
    }
    files = {
        f"{plugin_id}/plugin.json": json.dumps(manifest),
        f"{plugin_id}/__init__.py": (
            "from flask import Blueprint\n"
            "from hub.plugin_loader import PluginRegistration\n"
            "def register(plugin_dir, manifest, hub_paths):\n" + register_body
        ),
        f"{plugin_id}/{package}/__init__.py": "",
        **(extra or {}),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class PluginInstallTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = self.temp.name
        self.external = os.path.join(root, "plugins")
        bundled = os.path.join(root, "bundled")
        os.makedirs(bundled)
        self.paths = HubPaths(root, root, bundled, self.external)

    def tearDown(self):
        self.temp.cleanup()

    def client(self):
        return create_app({"HUB_PATHS": self.paths, "TESTING": True}).test_client()

    def install(self, data, headers=LOCAL_HEADERS, base_url="http://localhost"):
        return self.client().post(
            "/api/hub/plugins/install",
            data={"package": (io.BytesIO(data), "plugin.zip")},
            headers=headers,
            base_url=base_url,
        )

    def plugin_entry(self, plugin_id):
        return next(p for p in self.client().get("/api/hub/plugins").get_json() if p["id"] == plugin_id)

    def leftovers(self):
        return sorted(name for name in os.listdir(self.external) if name.startswith("."))

    def test_installed_plugin_loads_after_restart(self):
        response = self.install(plugin_zip(version="1.0.0"))

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json(), {"id": "demo", "name": "Demo", "version": "1.0.0", "restart_required": True})
        self.assertTrue(self.plugin_entry("demo")["loaded"])
        self.assertEqual(self.leftovers(), [])

    def test_reinstall_replaces_previous_version(self):
        self.install(plugin_zip(version="1.0.0", extra={"demo/old.txt": "old"}))
        response = self.install(plugin_zip(version="2.0.0"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.plugin_entry("demo")["version"], "2.0.0")
        self.assertFalse(os.path.exists(os.path.join(self.external, "demo", "old.txt")))
        self.assertEqual(self.leftovers(), [])

    def test_refuses_requests_not_from_the_hub_page(self):
        cases = {
            "no header": {"Origin": "http://localhost"},
            "no origin": {"X-Tools-Hub": "1"},
            "foreign origin": {"Origin": "http://evil.example", "X-Tools-Hub": "1"},
        }
        for label, headers in cases.items():
            with self.subTest(label):
                self.assertEqual(self.install(plugin_zip(), headers=headers).status_code, 403)
        rebinding = self.install(
            plugin_zip(), headers={"Origin": "http://evil.example", "X-Tools-Hub": "1"}, base_url="http://evil.example"
        )
        self.assertEqual(rebinding.status_code, 403)
        self.assertFalse(os.path.exists(os.path.join(self.external, "demo")))

    def test_rejects_unsafe_or_malformed_archives(self):
        cases = {
            "path traversal": (plugin_zip(extra={"demo/../escape.txt": "x"}), "unsafe path"),
            "two roots": (plugin_zip(extra={"other/file.txt": "x"}), "exactly one top-level"),
            "id mismatch": (plugin_zip(manifest_id="other"), "must match"),
            "not a zip": (b"not a zip", "not a valid ZIP"),
        }
        for label, (data, message) in cases.items():
            with self.subTest(label):
                response = self.install(data)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.get_json()["error"])
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, "escape.txt")))
        self.assertEqual(os.listdir(self.external) if os.path.isdir(self.external) else [], [])

    def test_rejects_names_windows_would_rewrite(self):
        cases = {
            "case collision": {"demo/PLUGIN.JSON": "{}"},
            "trailing dot": {"demo/plugin.json.": "{}"},
            "device name": {"demo/con.txt": "x"},
        }
        for label, extra in cases.items():
            with self.subTest(label):
                response = self.install(plugin_zip(extra=extra))
                self.assertEqual(response.status_code, 400)
        self.assertFalse(os.path.exists(self.external))

    def test_unusable_update_keeps_the_working_version(self):
        self.install(plugin_zip(version="1.0.0"))
        package = f"toolshub_demo_{uuid.uuid4().hex[:8]}"
        broken = io.BytesIO()
        with zipfile.ZipFile(broken, "w") as archive, zipfile.ZipFile(io.BytesIO(plugin_zip(version="2.0.0", package=package))) as source:
            for name in source.namelist():
                if name != "demo/__init__.py":
                    archive.writestr(name, source.read(name))

        response = self.install(broken.getvalue())

        self.assertEqual(response.status_code, 400)
        self.assertIn("entry point file", response.get_json()["error"])
        self.assertEqual(self.plugin_entry("demo")["version"], "1.0.0")
        self.assertTrue(self.plugin_entry("demo")["loaded"])

    def test_rejects_url_prefix_owned_by_another_plugin(self):
        self.install(plugin_zip("demo"))
        clash = plugin_zip("other")
        with zipfile.ZipFile(io.BytesIO(clash)) as source:
            files = {name: source.read(name) for name in source.namelist()}
        manifest = json.loads(files["other/plugin.json"])
        manifest["url_prefix"] = "/demo"
        files["other/plugin.json"] = json.dumps(manifest).encode()
        rebuilt = io.BytesIO()
        with zipfile.ZipFile(rebuilt, "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)

        response = self.install(rebuilt.getvalue())

        self.assertEqual(response.status_code, 400)
        self.assertIn("/demo is already used by the Demo plugin", response.get_json()["error"])
        self.assertTrue(self.plugin_entry("demo")["loaded"])

    def test_startup_restores_a_plugin_left_in_backup_by_an_interrupted_update(self):
        self.install(plugin_zip(version="1.0.0"))
        os.replace(os.path.join(self.external, "demo"), os.path.join(self.external, ".backup-demo-1234abcd"))
        os.makedirs(os.path.join(self.external, ".install-demo-1234abcd"))

        entry = self.plugin_entry("demo")

        self.assertTrue(entry["loaded"])
        self.assertEqual(entry["version"], "1.0.0")
        self.assertEqual(self.leftovers(), [])

    def test_restart_requires_hub_page_and_launcher(self):
        app = create_app({"HUB_PATHS": self.paths, "TESTING": True})
        client = app.test_client()
        self.assertEqual(client.post("/api/hub/restart", headers={"Origin": "http://evil.example", "X-Tools-Hub": "1"}).status_code, 403)
        self.assertEqual(client.post("/api/hub/restart", headers=LOCAL_HEADERS).status_code, 501)
        calls = []
        app.config["HUB_RESTART"] = lambda: calls.append(True)
        instance_id = client.get("/api/hub/health").get_json()["instance_id"]

        first = client.post("/api/hub/restart", headers=LOCAL_HEADERS)
        second = client.post("/api/hub/restart", headers=LOCAL_HEADERS)

        self.assertEqual(first.get_json(), {"status": "restarting", "instance_id": instance_id})
        self.assertEqual(second.status_code, 200)
        self.assertEqual(calls, [True])

    def test_restart_refused_while_a_plugin_is_busy(self):
        self.install(plugin_zip(register_body=(
            "    class Busy:\n"
            "        def prepare_restart(self): return False\n"
            "        def cancel_restart(self): pass\n"
            "    bp = Blueprint(manifest['id'], __name__)\n"
            "    return PluginRegistration(blueprint=bp, runtime=Busy())\n"
        )))
        app = create_app({"HUB_PATHS": self.paths, "TESTING": True})
        calls = []
        app.config["HUB_RESTART"] = lambda: calls.append(True)

        response = app.test_client().post("/api/hub/restart", headers=LOCAL_HEADERS)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"], "Demo is still working. Let it finish or cancel it, then restart.")
        self.assertEqual(calls, [])

    def test_failed_restart_can_be_retried(self):
        app = create_app({"HUB_PATHS": self.paths, "TESTING": True})
        calls = []

        def spawn():
            calls.append(True)
            if len(calls) == 1:
                raise OSError("spawn failed")

        app.config["HUB_RESTART"] = spawn
        client = app.test_client()

        first = client.post("/api/hub/restart", headers=LOCAL_HEADERS)
        second = client.post("/api/hub/restart", headers=LOCAL_HEADERS)

        self.assertEqual(first.status_code, 500)
        self.assertIn("spawn failed", first.get_json()["error"])
        self.assertEqual(second.get_json()["status"], "restarting")
        self.assertEqual(calls, [True, True])

    def test_failing_plugin_hook_reopens_the_plugins_already_prepared(self):
        hooks = (
            "    class Hooks:\n"
            "        state = []\n"
            "        def prepare_restart(self):\n"
            "            if manifest['id'] == 'broken': raise RuntimeError('hook failed')\n"
            "            self.state.append('closed'); return True\n"
            "        def cancel_restart(self): self.state.append('reopened')\n"
            "    bp = Blueprint(manifest['id'], __name__)\n"
            "    return PluginRegistration(blueprint=bp, runtime=Hooks())\n"
        )
        self.install(plugin_zip("aaa", register_body=hooks))
        self.install(plugin_zip("broken", register_body=hooks))
        app = create_app({"HUB_PATHS": self.paths, "TESTING": True})
        calls = []
        app.config["HUB_RESTART"] = lambda: calls.append(True)

        response = app.test_client().post("/api/hub/restart", headers=LOCAL_HEADERS)

        self.assertEqual(response.status_code, 500)
        self.assertIn("hook failed", response.get_json()["error"])
        self.assertEqual(app.extensions["plugin_runtimes"]["aaa"].state, ["closed", "reopened"])
        self.assertEqual(calls, [])

    def test_refuses_to_replace_a_bundled_plugin(self):
        bundled_dir = os.path.join(self.paths.bundled_plugins, "demo")
        with zipfile.ZipFile(io.BytesIO(plugin_zip())) as archive:
            archive.extractall(self.paths.bundled_plugins)
        self.assertTrue(os.path.isdir(bundled_dir))

        response = self.install(plugin_zip())

        self.assertEqual(response.status_code, 400)
        self.assertIn("built into Tools Hub", response.get_json()["error"])

    def test_load_failure_exposes_traceback_detail(self):
        self.install(plugin_zip(register_body="    raise RuntimeError('boom at startup')\n"))

        entry = self.plugin_entry("demo")

        self.assertFalse(entry["loaded"])
        self.assertEqual(entry["error"], "boom at startup")
        self.assertIn("Traceback", entry["error_detail"])
        self.assertIn("boom at startup", entry["error_detail"])


if __name__ == "__main__":
    unittest.main()
