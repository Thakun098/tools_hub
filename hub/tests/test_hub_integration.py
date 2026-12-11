import io
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.request

from hub import launcher
from hub.app import HubPaths, PROJECT_ROOT, create_app
from hub.tests.test_plugin_install import LOCAL_HEADERS


_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc```\x00\x00"
    b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _SpyProcessGroup:
    def __init__(self):
        self.assigned = []

    def assign_process(self, process):
        self.assigned.append(process)
        return True

    def close(self):
        pass


class HubIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.process_group = _SpyProcessGroup()
        paths = HubPaths(
            resource_root=PROJECT_ROOT,
            runtime_root=self.temp.name,
            bundled_plugins=os.path.join(PROJECT_ROOT, "plugins"),
            external_plugins=os.path.join(self.temp.name, "external_plugins"),
            process_group=self.process_group,
        )
        self.app = create_app({"TESTING": True, "HUB_PATHS": paths})
        self.client = self.app.test_client()

    def tearDown(self):
        runtime = self.app.extensions.get("plugin_runtimes", {}).get("image_universal_tools")
        if runtime:
            runtime.jobs.shutdown()
            runtime.uploads.close()
        self.temp.cleanup()

    def test_dashboard_manifest_health_and_prefixed_assets(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        plugins = self.client.get("/api/hub/plugins").get_json()
        free_srt = next(plugin for plugin in plugins if plugin["id"] == "free_srt")
        self.assertTrue(free_srt["loaded"])
        self.assertEqual(free_srt["url_prefix"], "/srt")
        health = self.client.get("/api/hub/health").get_json()
        self.assertIn("free_srt", health["loaded_plugin_ids"])
        self.assertEqual(self.client.get("/srt/").status_code, 200)
        self.assertEqual(self.client.get("/srt/api/models").status_code, 200)
        self.assertEqual(self.client.get("/srt/static/app.js").status_code, 200)
        self.assertEqual(self.client.get("/srt/static/styles.css").status_code, 200)
        self.assertEqual(self.client.get("/api/models").status_code, 404)
        page = self.client.get("/srt/").get_data(as_text=True)
        self.assertIn('data-base-url="/srt"', page)
        self.assertIn('src="static/app.js"', page)

    def test_preferences_glossary_and_backup_round_trips(self):
        response = self.client.put("/srt/api/preferences", json={"theme": "dark"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/srt/api/preferences").get_json()["theme"], "dark")

        entries = [{"from": "teh", "to": "the"}]
        response = self.client.put("/srt/api/glossary", json={"entries": entries})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/srt/api/glossary").get_json()["entries"], entries)

        content = "1\n00:00:00,000 --> 00:00:01,000\nhello\n"
        response = self.client.put(
            "/srt/api/editor-backup",
            json={"content": content, "input_name": "test", "dirty": True},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get("/srt/api/editor-backup").get_json()["available"])
        plugin_runtime = self.app.extensions["plugin_runtimes"]["free_srt"]
        runtime = plugin_runtime
        restored = self.client.post("/srt/api/editor-backup/restore")
        self.assertEqual(restored.status_code, 200)
        task_id = restored.get_json()["task_id"]
        self.assertEqual(runtime.jobs.transcriptions[task_id]["status"], "completed")
        self.assertIsNone(runtime.jobs.transcriptions[task_id]["_source_path"])
        self.assertTrue(os.path.exists(os.path.join(runtime.OUTPUT_FOLDER, f"{task_id}.srt")))
        self.assertEqual(self.client.delete("/srt/api/editor-backup").status_code, 200)
        self.assertFalse(self.client.get("/srt/api/editor-backup").get_json()["available"])

    def test_two_tier_trusted_local_request_boundary(self):
        # Tier 1: /api/hub/* mutations require loopback Host, http same-origin Origin, and X-Tools-Hub: 1
        for label, kwargs in (
            ("missing header", {"headers": {"Origin": "http://localhost"}}),
            ("missing origin", {"headers": {"X-Tools-Hub": "1"}}),
            ("foreign origin", {"headers": {"Origin": "http://evil.example", "X-Tools-Hub": "1"}}),
            (
                "non-loopback host",
                {
                    "base_url": "http://evil.example",
                    "headers": {"Origin": "http://evil.example", "X-Tools-Hub": "1"},
                },
            ),
            (
                "cross-site fetch metadata",
                {"headers": {"Origin": "http://localhost", "Sec-Fetch-Site": "cross-site", "X-Tools-Hub": "1"}},
            ),
        ):
            with self.subTest(tier1=label):
                resp = self.client.post("/api/hub/storage/cleanup", json={"categories": ["outputs"]}, **kwargs)
                self.assertEqual(resp.status_code, 403)

        ok_hub = self.client.post(
            "/api/hub/storage/cleanup",
            json={"categories": ["outputs"]},
            headers={"Origin": "http://localhost", "X-Tools-Hub": "1"},
        )
        self.assertEqual(ok_hub.status_code, 200)

        # Tier 2: Mounted plugins reject cross-origin / cross-site / non-loopback mutations with 403
        for path, method, payload in (
            ("/srt/api/preferences", "PUT", {"theme": "dark"}),
            ("/image-tools/api/uploads/discard", "POST", {"upload_ids": []}),
        ):
            for label, kwargs in (
                ("cross-site header", {"headers": {"Sec-Fetch-Site": "cross-site"}}),
                ("foreign origin", {"headers": {"Origin": "https://evil.example"}}),
                ("mismatched port origin", {"headers": {"Origin": "http://localhost:9999"}}),
                ("null origin", {"headers": {"Origin": "null"}}),
                ("non-loopback host", {"base_url": "http://evil.example", "headers": {"Origin": "http://evil.example"}}),
                ("non-loopback host no origin", {"base_url": "http://evil.example"}),
            ):
                with self.subTest(tier2=label, path=path):
                    resp = self.client.open(path, method=method, json=payload, **kwargs)
                    self.assertEqual(resp.status_code, 403)

            # Same-origin plugin requests work WITHOUT X-Tools-Hub header
            same_origin = self.client.open(
                path,
                method=method,
                json=payload,
                base_url="http://127.0.0.1:8765",
                headers={"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(same_origin.status_code, 200)

            ipv6_origin = self.client.open(
                path,
                method=method,
                json=payload,
                base_url="http://[::1]:8765",
                headers={"Origin": "http://[::1]:8765"},
            )
            self.assertEqual(ipv6_origin.status_code, 200)

        # Safe read-only methods (GET/HEAD/OPTIONS) are not blocked by Tier 2 mutation guard
        self.assertEqual(
            self.client.get(
                "/srt/api/models",
                headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
            ).status_code,
            200,
        )

    def test_same_origin_iframe_framing_headers(self):
        # Register probe routes before the app serves its first request
        @self.app.get("/_test/custom-csp-no-ancestors")
        def custom_csp_no_ancestors():
            return ("ok", 200, {"Content-Security-Policy": "default-src 'self';"})

        @self.app.get("/_test/explicit-deny")
        def explicit_deny():
            return (
                "ok",
                200,
                {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"},
            )

        for path in ("/", "/srt/", "/image-tools/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("X-Frame-Options"), "SAMEORIGIN")
                csp = response.headers.get("Content-Security-Policy", "")
                self.assertIn("frame-ancestors 'self'", csp)
                self.assertNotIn("frame-ancestors 'none'", csp)

        image_csp = self.client.get("/image-tools/").headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", image_csp)

        appended = self.client.get("/_test/custom-csp-no-ancestors")
        self.assertEqual(appended.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(
            appended.headers.get("Content-Security-Policy"),
            "default-src 'self'; frame-ancestors 'self'",
        )

        preserved = self.client.get("/_test/explicit-deny")
        self.assertEqual(preserved.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(preserved.headers.get("Content-Security-Policy"), "frame-ancestors 'none'")

    def test_sse_subscriber_cap_eviction_responsiveness_and_shutdown_wakeup(self):
        port = launcher.find_port()
        server_thread = threading.Thread(target=launcher.run_server, args=(self.app, port), daemon=True)
        server_thread.start()
        streams = []
        try:
            base = f"http://127.0.0.1:{port}"
            self.assertTrue(launcher.wait_for_server(base, timeout=5, server_thread=server_thread))
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def open_sse():
                resp = opener.open(f"{base}/api/hub/events", timeout=5)
                lines = []
                while True:
                    line = resp.readline().decode("utf-8", errors="replace")
                    lines.append(line)
                    if line in ("", "\n", "\r\n"):
                        break
                self.assertIn("event: snapshot", "".join(lines))
                return resp

            # Saturate the 8-subscriber SSE cap
            for _ in range(8):
                streams.append(open_sse())

            # Normal Hub and Plugin HTTP requests remain responsive while SSE cap is saturated
            for path in ("/api/hub/health", "/api/hub/tasks", "/api/hub/plugins", "/srt/", "/srt/api/models"):
                with opener.open(f"{base}{path}", timeout=2) as resp:
                    self.assertEqual(resp.status, 200, path)

            # 9th SSE subscriber evicts the oldest subscriber so its stream closes promptly
            ninth = open_sse()
            streams.append(ninth)
            eof_result = []

            def read_until_eof(resp):
                eof_result.append(resp.read())

            reader = threading.Thread(target=read_until_eof, args=(streams[0],), daemon=True)
            reader.start()
            reader.join(timeout=3.0)
            self.assertFalse(reader.is_alive(), "Evicted oldest SSE stream did not close promptly")
            self.assertEqual(eof_result, [b""])

            # Stopping the Hub server wakes all remaining 8 SSE streams cleanly without hanging teardown
            launcher.stop_server()
            for active in streams[1:]:
                drain = threading.Thread(target=active.read, daemon=True)
                drain.start()
                drain.join(timeout=3.0)
                self.assertFalse(drain.is_alive(), "Active SSE stream hung on server shutdown")
            server_thread.join(timeout=5.0)
            self.assertFalse(server_thread.is_alive(), "Server thread did not exit promptly after stop_server()")
        finally:
            for s in streams:
                try:
                    s.close()
                except Exception:
                    pass
            launcher.stop_server()

    def _write_fake_image_engine(self, gate_file):
        script_path = os.path.join(self.temp.name, "fake_image_engine.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(
                "import json, os, sys, time\n"
                f"GATE = {gate_file!r}\n"
                "for line in sys.stdin:\n"
                "    req_path = line.strip()\n"
                "    if not req_path:\n"
                "        continue\n"
                "    with open(req_path, 'r', encoding='utf-8') as f:\n"
                "        req = json.load(f)\n"
                "    while os.path.exists(GATE):\n"
                "        time.sleep(0.02)\n"
                "    with open(req['output_path'], 'wb') as out:\n"
                "        out.write(b'PNG_OUT')\n"
                "    print(json.dumps({'ok': True}), flush=True)\n"
            )
        return script_path

    def _upload_image(self, filename="sample.png"):
        resp = self.client.post(
            "/image-tools/api/uploads",
            data={"files": (io.BytesIO(_TINY_PNG), filename)},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["uploads"][0]["id"]

    def test_image_tools_process_group_tasks_and_lifecycle_guards(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        free_srt_runtime = self.app.extensions["plugin_runtimes"]["free_srt"]
        self.assertIs(runtime.hub_tasks, self.app.extensions["hub_tasks"])
        self.assertIs(runtime.process_group, self.process_group)

        gate_file = os.path.join(self.temp.name, "hold.gate")
        with open(gate_file, "w", encoding="utf-8") as handle:
            handle.write("hold")
        script_path = self._write_fake_image_engine(gate_file)

        restart_calls = []
        shutdown_calls = []
        self.app.config["HUB_RESTART"] = lambda: restart_calls.append(True)
        self.app.config["HUB_SHUTDOWN"] = lambda: shutdown_calls.append(True)

        # Create an old output file for image_universal_tools and another plugin to verify cleanup behavior
        paths = self.app.extensions["hub_paths"]
        old_img_out = os.path.join(paths.plugin_outputs("image_universal_tools"), "old.png")
        old_srt_out = os.path.join(paths.plugin_outputs("free_srt"), "old.srt")
        for path in (old_img_out, old_srt_out):
            with open(path, "wb") as handle:
                handle.write(b"stale")
            old_ts = time.time() - 48 * 3600
            os.utime(path, (old_ts, old_ts))

        with mock.patch.object(runtime.jobs.engine_runner, "service_process_args", return_value=[sys.executable, script_path]):
            upload_id = self._upload_image("busy.png")
            created = self.client.post(
                "/image-tools/api/jobs",
                json={"upload_ids": [upload_id], "operation": "convert", "settings": {"format": "PNG", "quality": 90, "background": "transparent"}},
            )
            self.assertEqual(created.status_code, 201)
            job_id = created.get_json()["jobs"][0]["id"]

            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not self.process_group.assigned:
                time.sleep(0.02)
            self.assertTrue(self.process_group.assigned, "persistent engine process was not assigned to Hub process_group")

            tasks = self.client.get("/api/hub/tasks").get_json()["tasks"]
            img_task = next((t for t in tasks if t["plugin_id"] == "image_universal_tools"), None)
            self.assertIsNotNone(img_task)
            self.assertEqual(img_task["task_id"], f"job:{job_id}")
            self.assertTrue(img_task["cancellable"])

            # Non-forced restart/shutdown and uninstall are refused while active, and other plugins reopen
            self.assertEqual(self.client.post("/api/hub/restart", headers=LOCAL_HEADERS).status_code, 409)
            self.assertEqual(self.client.post("/api/hub/shutdown", headers=LOCAL_HEADERS).status_code, 409)
            self.assertFalse(free_srt_runtime.jobs.admission_closed)
            self.assertEqual(self.client.delete("/api/hub/plugins/image_universal_tools", headers=LOCAL_HEADERS).status_code, 409)
            self.assertEqual(restart_calls, [])
            self.assertEqual(shutdown_calls, [])

            # Storage cleanup skips image_universal_tools while active
            cleanup = self.client.post(
                "/api/hub/storage/cleanup",
                json={"categories": ["outputs"], "max_age_hours": 24},
                headers=LOCAL_HEADERS,
            )
            self.assertEqual(cleanup.status_code, 200)
            self.assertIn("image_universal_tools", cleanup.get_json()["skipped_plugins"])
            self.assertTrue(os.path.exists(old_img_out))
            self.assertFalse(os.path.exists(old_srt_out))

            # Cancel via Hub task endpoint
            cancel_resp = self.client.post(
                f"/api/hub/tasks/image_universal_tools/{img_task['task_id']}/cancel",
                headers=LOCAL_HEADERS,
            )
            self.assertEqual(cancel_resp.status_code, 200)

            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                jobs = self.client.get("/image-tools/api/jobs").get_json()["jobs"]
                if jobs[0]["status"] == "cancelled":
                    break
                time.sleep(0.02)
            self.assertEqual(self.client.get("/image-tools/api/jobs").get_json()["jobs"][0]["status"], "cancelled")
            self.assertEqual(self.client.get("/api/hub/tasks").get_json()["tasks"], [])

        # Once idle, storage cleanup cleans image_universal_tools and restart succeeds
        cleanup_idle = self.client.post(
            "/api/hub/storage/cleanup",
            json={"categories": ["outputs"], "max_age_hours": 24},
            headers=LOCAL_HEADERS,
        )
        self.assertEqual(cleanup_idle.status_code, 200)
        self.assertEqual(cleanup_idle.get_json()["skipped_plugins"], [])
        self.assertFalse(os.path.exists(old_img_out))

        # Once idle, uninstall passes active-task check (returns 400 bundled instead of 409 busy) and restart succeeds
        uninstall_idle = self.client.delete("/api/hub/plugins/image_universal_tools", headers=LOCAL_HEADERS)
        self.assertEqual(uninstall_idle.status_code, 400)

        restart_ok = self.client.post("/api/hub/restart", headers=LOCAL_HEADERS)
        self.assertEqual(restart_ok.status_code, 200)
        self.assertEqual(restart_calls, [True])

    def test_image_tools_model_download_blocks_lifecycle_and_cancels_from_hub(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        started = threading.Event()
        release = threading.Event()

        class SlowResponse:
            def __init__(self):
                self._chunks = [b"chunk-1", b"chunk-2", b""]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _size=-1):
                chunk = self._chunks.pop(0)
                if len(self._chunks) == 2:
                    started.set()
                    release.wait(timeout=5)
                return chunk

        restart_calls = []
        shutdown_calls = []
        self.app.config["HUB_RESTART"] = lambda: restart_calls.append(True)
        self.app.config["HUB_SHUTDOWN"] = lambda: shutdown_calls.append(True)

        with mock.patch("toolshub_image_universal_tools.model_downloads.urllib.request.urlopen", return_value=SlowResponse()):
            try:
                resp = self.client.post("/image-tools/api/models/fast-u2netp/download")
                self.assertEqual(resp.status_code, 202)
                self.assertTrue(started.wait(timeout=3))

                tasks = self.client.get("/api/hub/tasks").get_json()["tasks"]
                dl_task = next((t for t in tasks if t["plugin_id"] == "image_universal_tools"), None)
                self.assertIsNotNone(dl_task)
                self.assertEqual(dl_task["task_id"], "model:fast-u2netp")
                self.assertTrue(dl_task["cancellable"])

                self.assertEqual(self.client.post("/api/hub/restart", headers=LOCAL_HEADERS).status_code, 409)
                self.assertEqual(self.client.post("/api/hub/shutdown", headers=LOCAL_HEADERS).status_code, 409)
                self.assertEqual(self.client.delete("/api/hub/plugins/image_universal_tools", headers=LOCAL_HEADERS).status_code, 409)
                self.assertEqual(restart_calls, [])
                self.assertEqual(shutdown_calls, [])

                cancel_resp = self.client.post(
                    f"/api/hub/tasks/image_universal_tools/{dl_task['task_id']}/cancel",
                    headers=LOCAL_HEADERS,
                )
                self.assertEqual(cancel_resp.status_code, 200)
            finally:
                release.set()

            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                models = self.client.get("/image-tools/api/models").get_json()["models"]
                m = next(item for item in models if item["id"] == "fast-u2netp")
                if m["download_status"] != "downloading":
                    break
                time.sleep(0.02)
            models = self.client.get("/image-tools/api/models").get_json()["models"]
            m = next(item for item in models if item["id"] == "fast-u2netp")
            self.assertEqual(m["download_status"], "cancelled")
            self.assertEqual(self.client.get("/api/hub/tasks").get_json()["tasks"], [])

        # When another plugin refuses restart, image_universal_tools reopens via cancel_restart()
        free_srt_runtime = self.app.extensions["plugin_runtimes"]["free_srt"]
        with mock.patch.object(free_srt_runtime, "prepare_restart", return_value=False):
            self.assertEqual(self.client.post("/api/hub/restart", headers=LOCAL_HEADERS).status_code, 409)
        upload_id = self._upload_image("after-cancel-restart.png")
        with mock.patch.object(runtime.jobs.engine_service, "process_request", return_value={"ok": True}):
            resumed = self.client.post(
                "/image-tools/api/jobs",
                json={"upload_ids": [upload_id], "operation": "convert", "settings": {"format": "PNG", "quality": 90, "background": "transparent"}},
            )
            self.assertEqual(resumed.status_code, 201)


if __name__ == "__main__":
    unittest.main()
