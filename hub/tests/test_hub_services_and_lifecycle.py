import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
import zipfile

from flask import Flask

from hub import launcher, plugin_install
from hub.app import HubPaths, create_app
from hub.plugin_loader import discover_plugins, load_all_plugins
from hub.services import process as process_service
from hub.services import tray as tray_service
from hub.services.tasks import HubTaskRegistry
from hub.tests.test_plugin_install import LOCAL_HEADERS, plugin_zip


class HubServicesAndLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.external = os.path.join(self.root, "plugins")
        self.bundled = os.path.join(self.root, "bundled")
        os.makedirs(self.bundled)
        self.paths = HubPaths(self.root, self.root, self.bundled, self.external)

    def tearDown(self):
        self.temp.cleanup()

    def make_app(self, extra_config=None):
        cfg = {"HUB_PATHS": self.paths, "TESTING": True}
        if extra_config:
            cfg.update(extra_config)
        return create_app(cfg)

    def test_lazy_app_import_has_no_eager_create_app(self):
        code = (
            "import hub.app as m; "
            "assert m._default_app is None, 'create_app ran eagerly on import'; "
            "print('OK')"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        self.assertIn("OK", result.stdout)

    def test_process_group_kills_child_on_close_and_noop_on_non_windows(self):
        if sys.platform == "win32":
            group = process_service.ProcessGroup()
            self.assertTrue(group.active)
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                self.assertTrue(group.assign_process(child))
                group.close()
                child.wait(timeout=5)
                self.assertIsNotNone(child.poll())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                group.close()

        with mock.patch.object(process_service.sys, "platform", "linux"):
            noop = process_service.ProcessGroup()
            self.assertFalse(noop.active)
            self.assertFalse(noop.assign_process(12345))
            noop.close()

    def test_tray_respects_no_tray_env_and_non_windows(self):
        with mock.patch.dict(os.environ, {"TOOLS_HUB_NO_TRAY": "1"}):
            self.assertIsNone(tray_service.start_tray())
        with mock.patch.object(tray_service.sys, "platform", "linux"):
            self.assertIsNone(tray_service.start_tray())

    def test_task_registry_and_endpoints_and_sse(self):
        app = self.make_app()
        client = app.test_client()
        tasks: HubTaskRegistry = app.extensions["hub_tasks"]
        cancelled = []

        sub = tasks.subscribe()
        try:
            tasks.report(
                "demo",
                "job-1",
                "Transcribing clip",
                stage="whisper",
                status="running",
                progress=42.5,
                eta_seconds=12.0,
                cancel_callback=lambda: cancelled.append("job-1"),
            )
            event = sub.get(timeout=1.0)
            self.assertEqual(event["type"], "task_update")
            self.assertEqual(event["task"]["progress"], 42.5)
            self.assertTrue(event["task"]["cancellable"])
        finally:
            tasks.unsubscribe(sub)

        listed = client.get("/api/hub/tasks").get_json()["tasks"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["task_id"], "job-1")
        self.assertTrue(tasks.has_active_tasks("demo"))

        # SSE snapshot mode
        sse = client.get("/api/hub/events?once=1")
        self.assertEqual(sse.status_code, 200)
        self.assertIn("text/event-stream", sse.content_type)
        body = sse.get_data(as_text=True)
        self.assertIn("event: snapshot", body)
        self.assertIn("job-1", body)

        # Cancel requires trusted local headers
        untrusted = client.post("/api/hub/tasks/demo/job-1/cancel")
        self.assertEqual(untrusted.status_code, 403)

        ok = client.post("/api/hub/tasks/demo/job-1/cancel", headers=LOCAL_HEADERS)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(cancelled, ["job-1"])

        # Mark completed -> no longer active
        tasks.report("demo", "job-1", "Transcribing clip", stage="done", status="completed", progress=100.0)
        self.assertFalse(tasks.has_active_tasks("demo"))
        self.assertEqual(client.get("/api/hub/tasks").get_json()["tasks"], [])
        self.assertEqual(
            client.post("/api/hub/tasks/demo/job-1/cancel", headers=LOCAL_HEADERS).status_code, 409
        )
        self.assertEqual(
            client.post("/api/hub/tasks/demo/missing/cancel", headers=LOCAL_HEADERS).status_code, 404
        )

    def test_active_hub_task_blocks_restart_and_shutdown_until_forced(self):
        app = self.make_app()
        restart_calls = []
        shutdown_calls = []
        app.config["HUB_RESTART"] = lambda: restart_calls.append(True)
        app.config["HUB_SHUTDOWN"] = lambda: shutdown_calls.append(True)
        client = app.test_client()

        health = client.get("/api/hub/health").get_json()
        self.assertTrue(health["can_restart"])
        self.assertTrue(health["can_shutdown"])
        self.assertFalse(health["restart_required"])

        app.extensions["hub_tasks"].report("free_srt", "t1", "Rendering", status="running", progress=50)
        self.assertEqual(client.post("/api/hub/restart", headers=LOCAL_HEADERS).status_code, 409)
        self.assertEqual(client.post("/api/hub/shutdown", headers=LOCAL_HEADERS).status_code, 409)
        self.assertEqual(restart_calls, [])
        self.assertEqual(shutdown_calls, [])

        # Untrusted shutdown rejected
        self.assertEqual(client.post("/api/hub/shutdown").status_code, 403)

        # Force shutdown bypasses busy check
        forced = client.post("/api/hub/shutdown", json={"force": True}, headers=LOCAL_HEADERS)
        self.assertEqual(forced.status_code, 200)
        self.assertEqual(forced.get_json()["status"], "shutting_down")
        self.assertEqual(shutdown_calls, [True])

    def test_storage_summary_cleanup_and_logs(self):
        app = self.make_app()
        client = app.test_client()
        paths = app.extensions["hub_paths"]

        model_file = os.path.join(paths.plugin_models("demo"), "model.bin")
        old_out = os.path.join(paths.plugin_outputs("demo"), "old.srt")
        new_out = os.path.join(paths.plugin_outputs("demo"), "new.srt")
        busy_out = os.path.join(paths.plugin_outputs("busy_plugin"), "work.srt")
        for p, data in ((model_file, b"123456"), (old_out, b"olddata"), (new_out, b"newdata"), (busy_out, b"busy")):
            with open(p, "wb") as f:
                f.write(data)
        old_time = time.time() - 48 * 3600
        os.utime(old_out, (old_time, old_time))
        os.utime(busy_out, (old_time, old_time))

        summary = client.get("/api/hub/storage").get_json()
        demo_entry = next(p for p in summary["plugins"] if p["id"] == "demo")
        self.assertEqual(demo_entry["categories"]["models"]["bytes"], 6)
        self.assertEqual(demo_entry["categories"]["outputs"]["files"], 2)

        # Mark busy_plugin active so cleanup skips it
        app.extensions["hub_tasks"].report("busy_plugin", "b1", "Working", status="running")

        # Cleanup requires trusted headers
        self.assertEqual(client.post("/api/hub/storage/cleanup", json={}).status_code, 403)

        # Models category is rejected
        bad = client.post("/api/hub/storage/cleanup", json={"categories": ["models"]}, headers=LOCAL_HEADERS)
        self.assertEqual(bad.status_code, 400)

        cleaned = client.post(
            "/api/hub/storage/cleanup",
            json={"categories": ["outputs"], "max_age_hours": 24},
            headers=LOCAL_HEADERS,
        )
        self.assertEqual(cleaned.status_code, 200)
        payload = cleaned.get_json()
        self.assertEqual(payload["deleted_files"], 1)
        self.assertEqual(payload["freed_bytes"], len(b"olddata"))
        self.assertEqual(payload["skipped_plugins"], ["busy_plugin"])
        self.assertFalse(os.path.exists(old_out))
        self.assertTrue(os.path.exists(new_out))
        self.assertTrue(os.path.exists(busy_out))
        self.assertTrue(os.path.exists(model_file))

        # Logs endpoint
        with open(os.path.join(self.root, "hub.log"), "w", encoding="utf-8") as f:
            f.write("line1\nline2\nline3\n")
        logs = client.get("/api/hub/logs?lines=2").get_json()
        self.assertTrue(logs["exists"])
        self.assertEqual(logs["lines"], ["line2", "line3"])
        self.assertEqual(client.get("/api/hub/logs?file=../secret.txt").status_code, 400)

    def test_storage_cleanup_rejects_non_finite_max_age_hours(self):
        app = self.make_app()
        client = app.test_client()
        paths = app.extensions["hub_paths"]

        recent_upload = os.path.join(paths.plugin_uploads("demo"), "recent.bin")
        recent_output = os.path.join(paths.plugin_outputs("demo"), "recent.srt")
        for path, data in ((recent_upload, b"upload"), (recent_output, b"output")):
            with open(path, "wb") as handle:
                handle.write(data)

        for raw_value in ("NaN", "Infinity", "-Infinity", '"NaN"', '"Infinity"', '"-Infinity"'):
            with self.subTest(max_age_hours=raw_value):
                response = client.post(
                    "/api/hub/storage/cleanup",
                    data=f'{{"categories": ["outputs", "uploads"], "max_age_hours": {raw_value}}}',
                    content_type="application/json",
                    headers=LOCAL_HEADERS,
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())
                self.assertTrue(os.path.exists(recent_upload))
                self.assertTrue(os.path.exists(recent_output))

        zero_response = client.post(
            "/api/hub/storage/cleanup",
            json={"categories": ["outputs", "uploads"], "max_age_hours": 0},
            headers=LOCAL_HEADERS,
        )
        self.assertEqual(zero_response.status_code, 200)
        self.assertEqual(zero_response.get_json()["deleted_files"], 2)
        self.assertFalse(os.path.exists(recent_upload))
        self.assertFalse(os.path.exists(recent_output))

    def test_staged_windows_upgrade_and_recovery_before_load(self):
        app = self.make_app()
        client = app.test_client()
        r1 = client.post(
            "/api/hub/plugins/install",
            data={"package": (io.BytesIO(plugin_zip(version="1.0.0")), "v1.zip")},
            headers=LOCAL_HEADERS,
            base_url="http://localhost",
        )
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(client.get("/api/hub/health").get_json()["restart_required"])

        # Simulate Windows PermissionError when replacing target -> backup during v2 upgrade
        real_replace = os.replace
        target_dir = os.path.join(self.external, "demo")

        def locked_replace(src, dst):
            if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(target_dir)):
                raise PermissionError("DLL locked")
            return real_replace(src, dst)

        with mock.patch("hub.plugin_install.os.replace", side_effect=locked_replace):
            r2 = client.post(
                "/api/hub/plugins/install",
                data={"package": (io.BytesIO(plugin_zip(version="2.0.0")), "v2.zip")},
                headers=LOCAL_HEADERS,
                base_url="http://localhost",
            )
        self.assertEqual(r2.status_code, 200, r2.get_json())
        self.assertTrue(r2.get_json().get("staged"))
        self.assertTrue(os.path.isdir(os.path.join(self.external, ".pending-demo")))

        # Next boot applies staged upgrade before load_all_plugins()
        restarted_app = self.make_app()
        plugins = restarted_app.test_client().get("/api/hub/plugins").get_json()
        demo = next(p for p in plugins if p["id"] == "demo")
        self.assertTrue(demo["loaded"])
        self.assertEqual(demo["version"], "2.0.0")
        self.assertFalse(os.path.exists(os.path.join(self.external, ".pending-demo")))

    def test_recovery_guards_oserror_on_locked_backup(self):
        os.makedirs(os.path.join(self.external, ".backup-demo-1234abcd"))
        with mock.patch("hub.plugin_install.os.replace", side_effect=PermissionError("locked")):
            plugin_install.recover_interrupted_installs(self.external)

    def test_actual_decompressed_bytes_enforces_limit(self):
        data = plugin_zip(version="1.0.0", extra={"demo/payload.txt": "A" * 2048})
        with mock.patch.object(plugin_install, "MAX_UNPACKED_BYTES", 512):
            app = self.make_app()
            resp = app.test_client().post(
                "/api/hub/plugins/install",
                data={"package": (io.BytesIO(data), "big.zip")},
                headers=LOCAL_HEADERS,
                base_url="http://localhost",
            )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("more than 4 GB", resp.get_json()["error"])

    def test_uninstall_endpoint_and_pending_delete_fallback(self):
        app = self.make_app()
        client = app.test_client()
        client.post(
            "/api/hub/plugins/install",
            data={"package": (io.BytesIO(plugin_zip("demo", version="1.0.0")), "demo.zip")},
            headers=LOCAL_HEADERS,
            base_url="http://localhost",
        )
        # Untrusted refused
        self.assertEqual(client.delete("/api/hub/plugins/demo").status_code, 403)

        # Locked delete stages .pending-delete-demo
        with mock.patch("hub.plugin_install.shutil.rmtree", side_effect=PermissionError("locked")):
            resp = client.delete("/api/hub/plugins/demo", headers=LOCAL_HEADERS)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["pending_delete"])
        self.assertTrue(os.path.exists(os.path.join(self.external, ".pending-delete-demo")))

        # Next boot completes staged delete
        restarted = self.make_app()
        plugins = restarted.test_client().get("/api/hub/plugins").get_json()
        self.assertEqual([p for p in plugins if p["id"] == "demo"], [])
        self.assertFalse(os.path.exists(os.path.join(self.external, "demo")))
        self.assertFalse(os.path.exists(os.path.join(self.external, ".pending-delete-demo")))

    def test_plugin_loader_cleans_sibling_modules_on_rollback(self):
        plugin_dir = os.path.join(self.external, "sib")
        pkg_dir = os.path.join(plugin_dir, "sib_pkg")
        os.makedirs(pkg_dir)
        with open(os.path.join(pkg_dir, "__init__.py"), "w", encoding="utf-8") as f:
            f.write("")
        with open(os.path.join(plugin_dir, "sib_helper_xyz.py"), "w", encoding="utf-8") as f:
            f.write("X = 1\n")
        with open(os.path.join(plugin_dir, "__init__.py"), "w", encoding="utf-8") as f:
            f.write(
                "import importlib.util, os, sys\n"
                "def register(plugin_dir, manifest, hub_paths):\n"
                "    spec = importlib.util.spec_from_file_location('sib_helper_xyz', os.path.join(plugin_dir, 'sib_helper_xyz.py'))\n"
                "    mod = importlib.util.module_from_spec(spec)\n"
                "    sys.modules['sib_helper_xyz'] = mod\n"
                "    spec.loader.exec_module(mod)\n"
                "    raise RuntimeError('rollback test')\n"
            )
        with open(os.path.join(plugin_dir, "plugin.json"), "w", encoding="utf-8") as f:
            json.dump({
                "id": "sib",
                "name": "Sib",
                "version": "1.0.0",
                "adapter_version": "1.0.0",
                "url_prefix": "/sib",
                "entry_point": "__init__:register",
                "python_package": "sib_pkg",
            }, f)

        plugins = discover_plugins([self.external])
        app = Flask(__name__)
        load_all_plugins(app, plugins, self.paths)
        self.assertFalse(plugins[0]["_loaded"])
        self.assertNotIn("sib_helper_xyz", sys.modules)

    def test_hub_json_error_handlers(self):
        app = self.make_app({"TESTING": False, "PROPAGATE_EXCEPTIONS": False})

        @app.get("/api/hub/boom")
        def boom():
            raise RuntimeError("kaboom")

        client = app.test_client()
        resp = client.get("/api/hub/boom")
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.get_json(), {"error": "Internal Tools Hub server error"})

    def test_launcher_restart_env_and_graceful_server_lifecycle(self):
        # Hub-injected PORT is stripped on restart; user-supplied PORT is preserved
        with mock.patch.dict(os.environ, {"PORT": "51234", "TOOLS_HUB_PORT_AUTO": "1"}, clear=True):
            env = launcher._restart_env()
            self.assertEqual(env["TOOLS_HUB_RESTARTING"], "1")
            self.assertNotIn("PORT", env)
            self.assertNotIn("TOOLS_HUB_PORT_AUTO", env)

        with mock.patch.dict(os.environ, {"PORT": "51234"}, clear=True):
            env = launcher._restart_env()
            self.assertEqual(env["PORT"], "51234")
            self.assertEqual(env["TOOLS_HUB_RESTARTING"], "1")

        # wait_for_server fails fast if server thread already exited
        dead_thread = threading.Thread(target=lambda: None)
        dead_thread.start()
        dead_thread.join()
        start = time.monotonic()
        self.assertFalse(launcher.wait_for_server("http://127.0.0.1:1/", timeout=5, server_thread=dead_thread))
        self.assertLess(time.monotonic() - start, 1.0)

        # Real server start + health check + graceful stop_server()
        app = self.make_app()
        port = launcher.find_port()
        server_thread = threading.Thread(target=launcher.run_server, args=(app, port), daemon=True)
        server_thread.start()
        try:
            self.assertTrue(launcher.wait_for_server(f"http://127.0.0.1:{port}/", timeout=5, server_thread=server_thread))
            launcher.stop_server()
            server_thread.join(timeout=5)
            self.assertFalse(server_thread.is_alive())
        finally:
            launcher.stop_server()

    def test_launcher_logs_invalid_port_under_runtime_dir(self):
        with (
            mock.patch.object(launcher, "runtime_dir", return_value=self.root),
            mock.patch.dict(os.environ, {"PORT": "not-a-number"}, clear=False),
        ):
            with self.assertRaises(ValueError):
                launcher.main()
        log_path = os.path.join(self.root, "hub_startup.log")
        self.assertTrue(os.path.isfile(log_path))
        with open(log_path, encoding="utf-8") as f:
            self.assertIn("ValueError", f.read())


if __name__ == "__main__":
    unittest.main()
