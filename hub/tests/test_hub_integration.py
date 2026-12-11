import os
import tempfile
import unittest

from hub.app import HubPaths, PROJECT_ROOT, create_app


class HubIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        paths = HubPaths(
            resource_root=PROJECT_ROOT,
            runtime_root=self.temp.name,
            bundled_plugins=os.path.join(PROJECT_ROOT, "plugins"),
            external_plugins=os.path.join(self.temp.name, "external_plugins"),
        )
        self.app = create_app({"TESTING": True, "HUB_PATHS": paths})
        self.client = self.app.test_client()

    def tearDown(self):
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


if __name__ == "__main__":
    unittest.main()
