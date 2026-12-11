import hashlib
import http.server
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid
import zipfile

from hub import __version__ as hub_package_version
from hub.app import HubPaths, PROJECT_ROOT, create_app
from hub.plugin_loader import PLUGIN_ADAPTER_VERSION
from hub.services import updates as updates_module
from hub.tests.test_plugin_install import LOCAL_HEADERS, plugin_zip


SAMPLE_SHA256 = "a" * 64
SAMPLE_SHA256_B = "b" * 64


def _make_dummy_plugin(root, plugin_id, name="Demo Plugin", version="1.0.0", adapter_version="1.0.0"):
    plugin_dir = os.path.join(root, plugin_id)
    pkg = f"toolshub_test_{plugin_id}_{uuid.uuid4().hex[:8]}"
    os.makedirs(os.path.join(plugin_dir, pkg), exist_ok=True)
    with open(os.path.join(plugin_dir, pkg, "__init__.py"), "w", encoding="utf-8") as handle:
        handle.write("")
    with open(os.path.join(plugin_dir, "__init__.py"), "w", encoding="utf-8") as handle:
        handle.write(
            "from flask import Blueprint\n"
            "from hub.plugin_loader import PluginRegistration\n"
            "def register(plugin_dir, manifest, hub_paths):\n"
            f"    bp = Blueprint('{plugin_id}_test_bp', __name__)\n"
            "    bp.add_url_rule('/', 'index', lambda: 'ok')\n"
            "    return PluginRegistration(blueprint=bp)\n"
        )
    with open(os.path.join(plugin_dir, "plugin.json"), "w", encoding="utf-8") as handle:
        json.dump(
            {
                "id": plugin_id,
                "name": name,
                "description": f"{name} description",
                "icon": "T",
                "version": version,
                "adapter_version": adapter_version,
                "url_prefix": f"/{plugin_id}",
                "entry_point": "__init__:register",
                "python_package": pkg,
                "bundled": False,
            },
            handle,
        )


def _sample_manifest(
    base_url,
    *,
    hub_version="0.2.0",
    plugins=None,
    schema_version=1,
):
    base = base_url.rstrip("/")
    if plugins is None:
        plugins = {
            "demo_up": {
                "id": "demo_up",
                "name": "Demo Up",
                "description": "Up to date plugin",
                "icon": "U",
                "version": "1.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-demo_up-v1.0.0",
                "asset_name": "toolshub-plugin-demo_up-1.0.0.zip",
                "download_url": f"{base}/plugin-demo_up-v1.0.0/toolshub-plugin-demo_up-1.0.0.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 1024,
                "release_url": f"{base}/plugin-demo_up-v1.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
            "demo_upd": {
                "id": "demo_upd",
                "name": "Demo Update",
                "description": "Has update",
                "icon": "D",
                "version": "1.2.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-demo_upd-v1.2.0",
                "asset_name": "toolshub-plugin-demo_upd-1.2.0.zip",
                "download_url": f"{base}/plugin-demo_upd-v1.2.0/toolshub-plugin-demo_upd-1.2.0.zip",
                "sha256": SAMPLE_SHA256_B,
                "size_bytes": 2048,
                "release_url": f"{base}/plugin-demo_upd-v1.2.0",
                "published_at": "2026-12-02T00:00:00Z",
            },
        }
    return {
        "schema_version": schema_version,
        "generated_at": "2026-12-10T00:00:00Z",
        "hub": {
            "version": hub_version,
            "tag": f"v{hub_version}",
            "asset_name": f"ToolsHub-{hub_version}-win-x64.zip",
            "download_url": f"{base}/v{hub_version}/ToolsHub-{hub_version}-win-x64.zip",
            "sha256": SAMPLE_SHA256,
            "size_bytes": 1048576,
            "release_url": f"{base}/v{hub_version}",
            "published_at": "2026-12-10T00:00:00Z",
        },
        "plugins": plugins,
    }


class _CatalogServer:
    def __init__(self):
        self.routes = {}
        self.requests = []
        self.lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                with parent.lock:
                    parent.requests.append(self.path)
                    spec = parent.routes.get(self.path)
                if spec is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                if callable(spec):
                    spec(self)
                    return
                status, headers, body = spec
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self):
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/releases/download/"

    @property
    def manifest_url(self):
        return f"{self.base_url}catalog/release-manifest.json"

    def set_json(self, path, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        with self.lock:
            self.routes[path] = (status, {"Content-Type": "application/json", "Content-Length": str(len(body))}, body)

    def set_raw(self, path, body, status=200, headers=None):
        hdrs = {"Content-Type": "application/octet-stream", **(headers or {})}
        with self.lock:
            self.routes[path] = (status, hdrs, body)

    def set_handler(self, path, fn):
        with self.lock:
            self.routes[path] = fn

    def request_count(self, path=None):
        with self.lock:
            if path is None:
                return len(self.requests)
            return sum(1 for p in self.requests if p == path)

    def close(self):
        self._server.shutdown()
        self._server.server_close()


class HubUpdatesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.bundled = os.path.join(self.root, "bundled")
        self.external = os.path.join(self.root, "external")
        os.makedirs(self.bundled)
        os.makedirs(self.external)
        self.paths = HubPaths(PROJECT_ROOT, self.root, self.bundled, self.external)
        self.catalog = _CatalogServer()
        self.addCleanup(self.catalog.close)

    def tearDown(self):
        self.temp.cleanup()

    def make_app(self, extra_config=None):
        cfg = {"HUB_PATHS": self.paths, "TESTING": True}
        if extra_config:
            cfg.update(extra_config)
        return create_app(cfg)

    def test_health_exposes_hub_version_and_adapter_version(self):
        app = self.make_app()
        client = app.test_client()
        resp = client.get("/api/hub/health")
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload["version"], hub_package_version)
        self.assertEqual(payload["adapter_version"], PLUGIN_ADAPTER_VERSION)
        self.assertRegex(payload["version"], r"^\d+\.\d+\.\d+$")

    def test_manifest_fetch_caching_and_trusted_local_request_enforcement(self):
        _make_dummy_plugin(self.external, "demo_up", name="Demo Up", version="1.0.0")
        _make_dummy_plugin(self.external, "demo_upd", name="Demo Update", version="1.0.0")
        manifest = _sample_manifest(self.catalog.base_url, hub_version="0.2.0")
        self.catalog.set_json("/releases/download/catalog/release-manifest.json", manifest)

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()

        # Initial GET /status is cached (unchecked) and makes zero network requests
        initial = client.get("/api/hub/updates/status")
        self.assertEqual(initial.status_code, 200)
        initial_data = initial.get_json()
        self.assertEqual(initial_data["status"], "unchecked")
        self.assertIsNone(initial_data["last_checked_at"])
        self.assertEqual(initial_data["hub"]["current_version"], "0.1.0")
        self.assertEqual(initial_data["hub"]["adapter_version"], PLUGIN_ADAPTER_VERSION)
        self.assertFalse(initial_data["has_updates"])
        self.assertEqual(self.catalog.request_count(), 0)

        # POST /api/hub/updates/check requires Trusted Local Request (ADR 0001)
        for label, kwargs in (
            ("missing headers", {}),
            ("missing X-Tools-Hub", {"headers": {"Origin": "http://localhost"}}),
            ("missing origin", {"headers": {"X-Tools-Hub": "1"}}),
            ("foreign origin", {"headers": {"Origin": "http://evil.example", "X-Tools-Hub": "1"}}),
            ("cross-site", {"headers": {"Origin": "http://localhost", "Sec-Fetch-Site": "cross-site", "X-Tools-Hub": "1"}}),
            ("non-loopback host", {"base_url": "http://evil.example", "headers": {"Origin": "http://evil.example", "X-Tools-Hub": "1"}}),
        ):
            with self.subTest(untrusted=label):
                resp = client.post("/api/hub/updates/check", **kwargs)
                self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.catalog.request_count(), 0)

        # Trusted POST /check fetches and caches manifest
        checked = client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)
        self.assertEqual(checked.status_code, 200)
        data = checked.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertIsNotNone(data["last_checked_at"])
        self.assertIsNone(data["error"])
        self.assertTrue(data["has_updates"])
        self.assertEqual(data["update_count"], 2)
        self.assertEqual(data["hub"]["status"], "update_available")
        self.assertTrue(data["hub"]["update_available"])
        self.assertEqual(data["hub"]["latest_version"], "0.2.0")
        self.assertEqual(self.catalog.request_count(), 1)

        # Subsequent GET /status returns cached result without re-fetching
        cached = client.get("/api/hub/updates/status")
        self.assertEqual(cached.status_code, 200)
        self.assertEqual(cached.get_json()["hub"]["latest_version"], "0.2.0")
        self.assertEqual(self.catalog.request_count(), 1)

        # Another POST /check forces refresh
        refreshed = client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(self.catalog.request_count(), 2)

    def test_compatibility_and_catalog_classification(self):
        _make_dummy_plugin(self.external, "up_to_date_p", name="Up To Date", version="2.0.0")
        _make_dummy_plugin(self.external, "updatable_p", name="Updatable", version="0.2.0")
        _make_dummy_plugin(self.external, "needs_newer_hub", name="Needs Newer Hub", version="1.0.0")
        _make_dummy_plugin(self.external, "local_only_p", name="Local Only", version="1.0.0")

        base = self.catalog.base_url.rstrip("/")
        plugins = [
            {
                "id": "up_to_date_p",
                "name": "Up To Date",
                "description": "Current",
                "icon": "1",
                "version": "2.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-up_to_date_p-v2.0.0",
                "asset_name": "up.zip",
                "download_url": f"{base}/plugin-up_to_date_p-v2.0.0/up.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 100,
                "release_url": f"{base}/plugin-up_to_date_p-v2.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
            {
                "id": "updatable_p",
                "name": "Updatable",
                "description": "SemVer 0.10.0 > 0.2.0",
                "icon": "2",
                "version": "0.10.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-updatable_p-v0.10.0",
                "asset_name": "upd.zip",
                "download_url": f"{base}/plugin-updatable_p-v0.10.0/upd.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 200,
                "release_url": f"{base}/plugin-updatable_p-v0.10.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
            {
                "id": "needs_newer_hub",
                "name": "Needs Newer Hub",
                "description": "Requires hub 0.5.0",
                "icon": "3",
                "version": "2.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.5.0",
                "tag": "plugin-needs_newer_hub-v2.0.0",
                "asset_name": "nh.zip",
                "download_url": f"{base}/plugin-needs_newer_hub-v2.0.0/nh.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 300,
                "release_url": f"{base}/plugin-needs_newer_hub-v2.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
            {
                "id": "bad_adapter",
                "name": "Bad Adapter",
                "description": "Adapter 2.0.0",
                "icon": "4",
                "version": "1.0.0",
                "adapter_version": "2.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-bad_adapter-v1.0.0",
                "asset_name": "ba.zip",
                "download_url": f"{base}/plugin-bad_adapter-v1.0.0/ba.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 400,
                "release_url": f"{base}/plugin-bad_adapter-v1.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
            {
                "id": "new_catalog_tool",
                "name": "New Catalog Tool",
                "description": "Available to install",
                "icon": "5",
                "version": "1.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-new_catalog_tool-v1.0.0",
                "asset_name": "new.zip",
                "download_url": f"{base}/plugin-new_catalog_tool-v1.0.0/new.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 500,
                "release_url": f"{base}/plugin-new_catalog_tool-v1.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
        ]
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins=plugins),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()
        data = client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()

        self.assertEqual(data["hub"]["status"], "up_to_date")
        self.assertFalse(data["hub"]["update_available"])
        # Only updatable_p counts toward update badge
        self.assertTrue(data["has_updates"])
        self.assertEqual(data["update_count"], 1)

        by_id = {item["id"]: item for item in data["plugins"]}
        self.assertEqual(by_id["up_to_date_p"]["status"], "up_to_date")
        self.assertEqual(by_id["updatable_p"]["status"], "update_available")
        self.assertTrue(by_id["updatable_p"]["can_update"])

        self.assertEqual(by_id["needs_newer_hub"]["status"], "incompatible")
        self.assertFalse(by_id["needs_newer_hub"]["compatible"])
        self.assertFalse(by_id["needs_newer_hub"]["can_update"])
        self.assertIn("0.5.0", by_id["needs_newer_hub"]["compatibility_reason"])

        self.assertEqual(by_id["bad_adapter"]["status"], "incompatible")
        self.assertFalse(by_id["bad_adapter"]["compatible"])
        self.assertFalse(by_id["bad_adapter"]["can_install"])
        self.assertIn("adapter", by_id["bad_adapter"]["compatibility_reason"].lower())

        self.assertEqual(by_id["new_catalog_tool"]["status"], "available_to_install")
        self.assertFalse(by_id["new_catalog_tool"]["installed"])
        self.assertTrue(by_id["new_catalog_tool"]["can_install"])

        self.assertEqual(by_id["local_only_p"]["status"], "local_only")
        self.assertFalse(by_id["local_only_p"]["in_catalog"])

    def test_badge_hidden_when_only_uninstalled_catalog_plugin_available(self):
        _make_dummy_plugin(self.external, "demo_up", name="Demo Up", version="1.0.0")
        base = self.catalog.base_url.rstrip("/")
        plugins = {
            "demo_up": {
                "id": "demo_up",
                "name": "Demo Up",
                "description": "",
                "icon": "U",
                "version": "1.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-demo_up-v1.0.0",
                "asset_name": "up.zip",
                "download_url": f"{base}/plugin-demo_up-v1.0.0/up.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 100,
                "release_url": f"{base}/plugin-demo_up-v1.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
            "new_tool": {
                "id": "new_tool",
                "name": "New Tool",
                "description": "",
                "icon": "N",
                "version": "1.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-new_tool-v1.0.0",
                "asset_name": "new.zip",
                "download_url": f"{base}/plugin-new_tool-v1.0.0/new.zip",
                "sha256": SAMPLE_SHA256,
                "size_bytes": 100,
                "release_url": f"{base}/plugin-new_tool-v1.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            },
        }
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins=plugins),
        )
        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        data = app.test_client().post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "ok")
        self.assertFalse(data["has_updates"])
        self.assertEqual(data["update_count"], 0)

    def test_url_allowlist_rejects_non_https_foreign_hosts_credentials_traversal_and_redirects(self):
        # 1. Default strict production allowlist rejects http, other repo/host, credentials, traversal
        bad_urls = [
            "http://github.com/Thakun098/tools_hub/releases/download/catalog/release-manifest.json",
            "https://evil.example/Thakun098/tools_hub/releases/download/catalog/release-manifest.json",
            "https://github.com/OtherUser/tools_hub/releases/download/catalog/release-manifest.json",
            "https://user:pass@github.com/Thakun098/tools_hub/releases/download/catalog/release-manifest.json",
            "https://github.com/Thakun098/tools_hub/releases/download/../../other/repo/file.json",
            "https://github.com/Thakun098/tools_hub/releases/download/%2e%2e/evil.json",
            "https://github.com/Thakun098/tools_hub/releases/download/catalog/file.json?token=1",
            "https://github.com/Thakun098/tools_hub/releases/download/",
        ]
        for bad_url in bad_urls:
            with self.subTest(bad_manifest_url=bad_url):
                app = self.make_app({"HUB_UPDATE_MANIFEST_URL": bad_url})
                resp = app.test_client().post("/api/hub/updates/check", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 200)
                data = resp.get_json()
                self.assertEqual(data["status"], "error")
                self.assertTrue(data["error"])

        # 2. Valid manifest URL serving manifest with disallowed download_url fails validation
        manifest = _sample_manifest(self.catalog.base_url)
        manifest["hub"]["download_url"] = "https://evil.example/ToolsHub.zip"
        self.catalog.set_json("/releases/download/catalog/release-manifest.json", manifest)
        app = self.make_app({
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        data = app.test_client().post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("allowlist", data["error"].lower())

        # 3. Open redirect to external host is rejected
        def redirect_handler(handler):
            handler.send_response(302)
            handler.send_header("Location", "http://evil.example/steal.json")
            handler.end_headers()

        self.catalog.set_handler("/releases/download/catalog/release-manifest.json", redirect_handler)
        data = app.test_client().post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("redirect", data["error"].lower())

    def test_schema_validation_invalid_json_network_error_and_size_limit(self):
        app_small = self.make_app({
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
            "HUB_UPDATE_MAX_MANIFEST_BYTES": 256,
            "HUB_UPDATE_TIMEOUT_SECONDS": 0.25,
        })
        app_schema = self.make_app({
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        small_client = app_small.test_client()
        schema_client = app_schema.test_client()

        # Invalid JSON
        self.catalog.set_raw("/releases/download/catalog/release-manifest.json", b"{not valid json")
        data = schema_client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("json", data["error"].lower())

        # Unsupported schema_version
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, schema_version=99),
        )
        data = schema_client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("schema_version", data["error"])

        # Missing sha256 fails closed
        bad_manifest = _sample_manifest(self.catalog.base_url, plugins={})
        del bad_manifest["hub"]["sha256"]
        self.catalog.set_raw(
            "/releases/download/catalog/release-manifest.json",
            json.dumps(bad_manifest).encode("utf-8"),
        )
        data = schema_client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("sha256", data["error"])

        # Bounded response size exceeded (both Content-Length and streamed chunks)
        self.catalog.set_raw("/releases/download/catalog/release-manifest.json", b"{" + b" " * 512 + b"}")
        data = small_client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertIn("size", data["error"].lower())

        # Timeout handled gracefully
        release_event = threading.Event()
        self.addCleanup(release_event.set)

        def slow_handler(handler):
            release_event.wait(timeout=2.0)

        self.catalog.set_handler("/releases/download/catalog/release-manifest.json", slow_handler)
        data = small_client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        release_event.set()
        self.assertEqual(data["status"], "error")
        self.assertIn("timed out", data["error"].lower())

        # Unreachable / offline network error handled gracefully
        self.catalog.close()
        data = schema_client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(data["status"], "error")
        self.assertTrue(data["error"])
        # Cached status reflects error too
        cached = schema_client.get("/api/hub/updates/status").get_json()
        self.assertEqual(cached["status"], "error")
        self.assertEqual(cached["error"], data["error"])

    def test_offline_env_opt_out_disables_automatic_startup_check(self):
        with mock.patch.dict(os.environ, {"TOOLS_HUB_OFFLINE": "1"}):
            app = self.make_app({
                "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
            })
            data = app.test_client().get("/api/hub/updates/status").get_json()
            self.assertTrue(data["offline_mode"])
            self.assertFalse(data["auto_check_enabled"])
            self.assertEqual(data["status"], "offline")
            self.assertIsNone(data["last_checked_at"])
            self.assertEqual(self.catalog.request_count(), 0)

    def _serve_plugin_archive(self, plugin_id, version, archive_bytes, *, min_hub_version="0.1.0", adapter_version="1.0.0", sha256_override=None):
        base = self.catalog.base_url.rstrip("/")
        rel_path = f"/releases/download/plugin-{plugin_id}-v{version}/{plugin_id}-{version}.zip"
        self.catalog.set_raw(
            rel_path,
            archive_bytes,
            headers={"Content-Length": str(len(archive_bytes))},
        )
        digest = hashlib.sha256(archive_bytes).hexdigest() if sha256_override is None else sha256_override
        return {
            "id": plugin_id,
            "name": f"Plugin {plugin_id}",
            "description": f"{plugin_id} description",
            "icon": "P",
            "version": version,
            "adapter_version": adapter_version,
            "min_hub_version": min_hub_version,
            "tag": f"plugin-{plugin_id}-v{version}",
            "asset_name": f"{plugin_id}-{version}.zip",
            "download_url": f"{base}/plugin-{plugin_id}-v{version}/{plugin_id}-{version}.zip",
            "sha256": digest,
            "size_bytes": len(archive_bytes),
            "release_url": f"{base}/plugin-{plugin_id}-v{version}",
            "published_at": "2026-12-10T00:00:00Z",
        }

    def test_remote_plugin_install_from_catalog_end_to_end(self):
        archive_bytes = plugin_zip("new_tool", version="1.0.0")
        entry = self._serve_plugin_archive("new_tool", "1.0.0", archive_bytes)
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins={"new_tool": entry}),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()

        checked = client.post("/api/hub/updates/check", headers=LOCAL_HEADERS).get_json()
        self.assertEqual(checked["plugins"][0]["status"], "available_to_install")
        self.assertTrue(checked["plugins"][0]["can_install"])

        install_resp = client.post("/api/hub/updates/plugins/new_tool", headers=LOCAL_HEADERS)
        self.assertEqual(install_resp.status_code, 200, install_resp.get_json())
        install_data = install_resp.get_json()
        self.assertEqual(install_data["id"], "new_tool")
        self.assertEqual(install_data["version"], "1.0.0")
        self.assertTrue(install_data["restart_required"])

        health = client.get("/api/hub/health").get_json()
        self.assertTrue(health["restart_required"])

        status = client.get("/api/hub/updates/status").get_json()
        self.assertIsNone(status["active_operation"])
        plugin_status = next(p for p in status["plugins"] if p["id"] == "new_tool")
        self.assertEqual(plugin_status["status"], "pending_restart")
        self.assertTrue(plugin_status["pending_restart"])
        self.assertEqual(plugin_status["pending_version"], "1.0.0")
        self.assertFalse(plugin_status["can_install"])

        # No temp download/install leftovers on disk
        leftovers = [name for name in os.listdir(self.external) if name.startswith(".")]
        self.assertEqual(leftovers, [])

        # Simulated Hub restart discovers and loads the newly installed plugin
        restarted_app = self.make_app({"HUB_VERSION": "0.1.0"})
        plugins = restarted_app.test_client().get("/api/hub/plugins").get_json()
        loaded_entry = next(p for p in plugins if p["id"] == "new_tool")
        self.assertTrue(loaded_entry["loaded"])
        self.assertEqual(loaded_entry["version"], "1.0.0")

    def test_remote_plugin_upgrade_and_rollback_on_bad_archive(self):
        _make_dummy_plugin(self.external, "demo_upd", name="Demo Update", version="1.0.0")
        package = f"toolshub_demo_{uuid.uuid4().hex[:8]}"
        broken_buf = io.BytesIO()
        with (
            zipfile.ZipFile(broken_buf, "w") as out_zip,
            zipfile.ZipFile(io.BytesIO(plugin_zip("demo_upd", version="1.1.0", package=package))) as src_zip,
        ):
            for name in src_zip.namelist():
                if name != "demo_upd/__init__.py":
                    out_zip.writestr(name, src_zip.read(name))
        broken_bytes = broken_buf.getvalue()

        bad_entry = self._serve_plugin_archive("demo_upd", "1.1.0", broken_bytes)
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins={"demo_upd": bad_entry}),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)

        # Bad archive (missing entrypoint) fails and leaves v1.0.0 intact
        bad_resp = client.post("/api/hub/updates/plugins/demo_upd", headers=LOCAL_HEADERS)
        self.assertEqual(bad_resp.status_code, 400)
        self.assertIn("entry point", bad_resp.get_json()["error"].lower())
        self.assertFalse(client.get("/api/hub/health").get_json()["restart_required"])

        with open(os.path.join(self.external, "demo_upd", "plugin.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["version"], "1.0.0")

        # Valid upgrade succeeds and loads v1.2.0 after restart
        good_bytes = plugin_zip("demo_upd", version="1.2.0")
        good_entry = self._serve_plugin_archive("demo_upd", "1.2.0", good_bytes)
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins={"demo_upd": good_entry}),
        )
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)
        ok_resp = client.post("/api/hub/updates/plugins/demo_upd", headers=LOCAL_HEADERS)
        self.assertEqual(ok_resp.status_code, 200, ok_resp.get_json())
        self.assertEqual(ok_resp.get_json()["version"], "1.2.0")
        self.assertTrue(ok_resp.get_json()["restart_required"])

        restarted_plugins = self.make_app({"HUB_VERSION": "0.1.0"}).test_client().get("/api/hub/plugins").get_json()
        upgraded = next(p for p in restarted_plugins if p["id"] == "demo_upd")
        self.assertTrue(upgraded["loaded"])
        self.assertEqual(upgraded["version"], "1.2.0")

    def test_remote_plugin_sha256_mismatch_and_missing_digest_fail_closed(self):
        archive_bytes = plugin_zip("verified_tool", version="1.0.0")
        mismatched_entry = self._serve_plugin_archive(
            "verified_tool",
            "1.0.0",
            archive_bytes,
            sha256_override="f" * 64,
        )
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins={"verified_tool": mismatched_entry}),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)

        mismatch_resp = client.post("/api/hub/updates/plugins/verified_tool", headers=LOCAL_HEADERS)
        self.assertEqual(mismatch_resp.status_code, 400)
        self.assertIn("sha-256", mismatch_resp.get_json()["error"].lower())
        self.assertFalse(os.path.exists(os.path.join(self.external, "verified_tool")))
        self.assertFalse(client.get("/api/hub/health").get_json()["restart_required"])

        # Missing or malformed digest in cached entry fails closed before downloading
        updates_svc = app.extensions["hub_updates"]
        for bad_digest in ("", "not-hex", "1234", None):
            with self.subTest(bad_digest=bad_digest):
                with updates_svc._lock:
                    updates_svc._cached_manifest["plugins"]["verified_tool"]["sha256"] = bad_digest
                before_count = self.catalog.request_count()
                resp = client.post("/api/hub/updates/plugins/verified_tool", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 400)
                self.assertIn("sha256", resp.get_json()["error"].lower())
                self.assertEqual(self.catalog.request_count(), before_count)
                self.assertFalse(os.path.exists(os.path.join(self.external, "verified_tool")))

    def test_remote_plugin_url_allowlist_and_redirect_rejection(self):
        archive_bytes = plugin_zip("redir_tool", version="1.0.0")
        entry = self._serve_plugin_archive("redir_tool", "1.0.0", archive_bytes)
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(self.catalog.base_url, hub_version="0.1.0", plugins={"redir_tool": entry}),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)

        # Redirect to foreign host is rejected
        def evil_redirect(handler):
            handler.send_response(302)
            handler.send_header("Location", "http://evil.example/redir_tool.zip")
            handler.end_headers()

        self.catalog.set_handler("/releases/download/plugin-redir_tool-v1.0.0/redir_tool-1.0.0.zip", evil_redirect)
        redir_resp = client.post("/api/hub/updates/plugins/redir_tool", headers=LOCAL_HEADERS)
        self.assertEqual(redir_resp.status_code, 400)
        self.assertIn("allowlist", redir_resp.get_json()["error"].lower())
        self.assertFalse(os.path.exists(os.path.join(self.external, "redir_tool")))

        # Non-HTTPS or foreign download_url in entry is rejected before network call
        updates_svc = app.extensions["hub_updates"]
        for bad_url in (
            "http://github.com/Thakun098/tools_hub/releases/download/plugin-redir_tool-v1.0.0/redir_tool.zip",
            "https://evil.example/redir_tool.zip",
        ):
            with self.subTest(bad_url=bad_url):
                with updates_svc._lock:
                    updates_svc._cached_manifest["plugins"]["redir_tool"]["download_url"] = bad_url
                before_count = self.catalog.request_count()
                resp = client.post("/api/hub/updates/plugins/redir_tool", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 400)
                self.assertIn("allowlist", resp.get_json()["error"].lower())
                self.assertEqual(self.catalog.request_count(), before_count)

    def test_remote_plugin_compatibility_gating_and_active_task_blocking(self):
        archive_bytes = plugin_zip("compat_tool", version="1.0.0")
        need_hub = self._serve_plugin_archive("need_hub", "1.0.0", plugin_zip("need_hub", "1.0.0"), min_hub_version="0.5.0")
        bad_adapter = self._serve_plugin_archive("bad_adapter", "1.0.0", plugin_zip("bad_adapter", "1.0.0"), adapter_version="2.0.0")
        ok_tool = self._serve_plugin_archive("compat_tool", "1.0.0", archive_bytes)

        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(
                self.catalog.base_url,
                hub_version="0.1.0",
                plugins={"need_hub": need_hub, "bad_adapter": bad_adapter, "compat_tool": ok_tool},
            ),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        client = app.test_client()
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)

        # Untrusted requests rejected (ADR 0001)
        for kwargs in (
            {},
            {"headers": {"Origin": "http://localhost"}},
            {"headers": {"Origin": "http://evil.example", "X-Tools-Hub": "1"}},
            {"headers": {"Origin": "http://localhost", "Sec-Fetch-Site": "cross-site", "X-Tools-Hub": "1"}},
        ):
            self.assertEqual(client.post("/api/hub/updates/plugins/compat_tool", **kwargs).status_code, 403)

        # Compatibility gating returns 409 with "Update Tools Hub first" without downloading
        before_count = self.catalog.request_count()
        hub_resp = client.post("/api/hub/updates/plugins/need_hub", headers=LOCAL_HEADERS)
        self.assertEqual(hub_resp.status_code, 409)
        self.assertIn("update tools hub first", hub_resp.get_json()["error"].lower())

        adapter_resp = client.post("/api/hub/updates/plugins/bad_adapter", headers=LOCAL_HEADERS)
        self.assertEqual(adapter_resp.status_code, 409)
        self.assertIn("update tools hub first", adapter_resp.get_json()["error"].lower())
        self.assertEqual(self.catalog.request_count(), before_count)

        # Unknown plugin returns 404; invalid id returns 400
        self.assertEqual(client.post("/api/hub/updates/plugins/missing_plugin", headers=LOCAL_HEADERS).status_code, 404)
        self.assertEqual(client.post("/api/hub/updates/plugins/Bad-Id", headers=LOCAL_HEADERS).status_code, 400)

        # Active Task blocks remote plugin install with 409
        app.extensions["hub_tasks"].report("free_srt", "job-1", "Transcribing", status="running", progress=40)
        busy_resp = client.post("/api/hub/updates/plugins/compat_tool", headers=LOCAL_HEADERS)
        self.assertEqual(busy_resp.status_code, 409)
        self.assertIn("still working", busy_resp.get_json()["error"].lower())
        self.assertEqual(self.catalog.request_count(), before_count)

        # Once Active Task completes, install succeeds
        app.extensions["hub_tasks"].report("free_srt", "job-1", "Transcribing", status="completed", progress=100)
        ok_resp = client.post("/api/hub/updates/plugins/compat_tool", headers=LOCAL_HEADERS)
        self.assertEqual(ok_resp.status_code, 200)

    def test_remote_plugin_progress_state_and_concurrent_update_lock(self):
        archive_a = plugin_zip("slow_tool", version="1.0.0", extra={"slow_tool/payload.bin": b"x" * (140 * 1024)})
        archive_b = plugin_zip("other_tool", version="1.0.0")
        entry_a = self._serve_plugin_archive("slow_tool", "1.0.0", archive_a)
        entry_b = self._serve_plugin_archive("other_tool", "1.0.0", archive_b)

        first_chunk_sent = threading.Event()
        release_download = threading.Event()

        def slow_zip_handler(handler):
            split_at = 72 * 1024
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream")
            handler.send_header("Content-Length", str(len(archive_a)))
            handler.end_headers()
            handler.wfile.write(archive_a[:split_at])
            handler.wfile.flush()
            first_chunk_sent.set()
            release_download.wait(timeout=5.0)
            handler.wfile.write(archive_a[split_at:])
            handler.wfile.flush()

        self.catalog.set_handler("/releases/download/plugin-slow_tool-v1.0.0/slow_tool-1.0.0.zip", slow_zip_handler)
        self.catalog.set_json(
            "/releases/download/catalog/release-manifest.json",
            _sample_manifest(
                self.catalog.base_url,
                hub_version="0.1.0",
                plugins={"slow_tool": entry_a, "other_tool": entry_b},
            ),
        )

        app = self.make_app({
            "HUB_VERSION": "0.1.0",
            "HUB_UPDATE_BASE_URL": self.catalog.base_url,
            "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
        })
        app.test_client().post("/api/hub/updates/check", headers=LOCAL_HEADERS)

        result_holder = {}

        def run_first_install():
            resp = app.test_client().post("/api/hub/updates/plugins/slow_tool", headers=LOCAL_HEADERS)
            result_holder["status"] = resp.status_code
            result_holder["json"] = resp.get_json()

        worker = threading.Thread(target=run_first_install, daemon=True)
        self.addCleanup(worker.join, 5.0)
        self.addCleanup(release_download.set)
        worker.start()

        self.assertTrue(first_chunk_sent.wait(timeout=3.0), "download did not start in time")

        # Poll progress from GET /api/hub/updates/status while download is in flight
        status_data = None
        for _ in range(40):
            status_data = app.test_client().get("/api/hub/updates/status").get_json()
            op = status_data.get("active_operation")
            if op and op.get("downloaded_bytes", 0) > 0:
                break
            threading.Event().wait(0.02)

        op = status_data["active_operation"]
        self.assertIsNotNone(op)
        self.assertEqual(op["kind"], "plugin")
        self.assertEqual(op["target_id"], "slow_tool")
        self.assertEqual(op["stage"], "downloading")
        self.assertGreater(op["downloaded_bytes"], 0)
        self.assertGreater(op["progress"], 0)

        # Concurrent update request returns 409 Conflict
        concurrent_resp = app.test_client().post("/api/hub/updates/plugins/other_tool", headers=LOCAL_HEADERS)
        self.assertEqual(concurrent_resp.status_code, 409)
        self.assertIn("in progress", concurrent_resp.get_json()["error"].lower())

        release_download.set()
        worker.join(timeout=5.0)
        self.assertEqual(result_holder.get("status"), 200, result_holder)
        self.assertIsNone(app.test_client().get("/api/hub/updates/status").get_json()["active_operation"])

    def test_hub_ui_renders_update_badge_and_updates_panel_controls(self):
        app = self.make_app()
        client = app.test_client()

        page_resp = client.get("/")
        self.assertEqual(page_resp.status_code, 200)
        html = page_resp.get_data(as_text=True)
        for marker in (
            'id="topbar-update-badge"',
            'id="updates-catalog-card"',
            'id="btn-check-updates"',
            'id="updates-last-checked"',
            'id="updates-error-line"',
            'id="hub-core-result-banner"',
            'id="hub-core-reconnecting-banner"',
            'id="hub-core-update-row"',
            'id="hub-core-disabled-reason"',
            'id="hub-core-release-notes"',
            'id="btn-update-hub-core"',
            'id="catalog-update-progress-wrap"',
            'id="catalog-update-status"',
            'id="catalog-plugins-list"',
            'id="install-form"',
        ):
            self.assertIn(marker, html)
        self.assertRegex(html, r'id="topbar-update-badge"[^>]*\bhidden\b')

        with client.get("/static/hub/hub.js") as js_resp:
            self.assertEqual(js_resp.status_code, 200)
            js = js_resp.get_data(as_text=True)
        self.assertIn("/api/hub/updates/status", js)
        self.assertIn("/api/hub/updates/check", js)
        self.assertIn("/api/hub/updates/plugins/", js)
        self.assertIn("/api/hub/updates/core", js)
        self.assertIn("/api/hub/plugins/install", js)
        self.assertIn("/api/hub/health", js)
        self.assertIn("has_updates", js)
        self.assertIn("auto_check_enabled", js)
        self.assertIn("self_update_supported", js)
        self.assertIn("last_core_update", js)
        self.assertIn("Update Hub first", js)
        self.assertIn("dataset.pluginInstall", js)
        self.assertIn("dataset.pluginUpdate", js)

    def _core_zip_bytes(
        self,
        *,
        include_exe=True,
        include_internal=True,
        wrapper=None,
        extra=None,
        symlink_name=None,
    ):
        prefix = f"{wrapper.strip('/')}/" if wrapper else ""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            if include_exe:
                archive.writestr(f"{prefix}ToolsHub.exe", b"MZ-new-exe-bytes")
            if include_internal:
                archive.writestr(f"{prefix}_internal/python312.dll", b"dll-bytes")
                archive.writestr(f"{prefix}_internal/hub/version.py", b'HUB_VERSION = "0.2.0"\n')
            for rel_path, content in (extra or {}).items():
                archive.writestr(f"{prefix}{rel_path}", content)
            if symlink_name:
                info = zipfile.ZipInfo(f"{prefix}{symlink_name}")
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(info, b"/etc/passwd")
        return buf.getvalue()

    def _serve_core_archive(self, version, archive_bytes, *, sha256_override=None):
        base = self.catalog.base_url.rstrip("/")
        rel_path = f"/releases/download/v{version}/ToolsHub-{version}-win-x64.zip"
        self.catalog.set_raw(
            rel_path,
            archive_bytes,
            headers={"Content-Length": str(len(archive_bytes))},
        )
        digest = hashlib.sha256(archive_bytes).hexdigest() if sha256_override is None else sha256_override
        manifest = _sample_manifest(self.catalog.base_url, hub_version=version, plugins={})
        manifest["hub"].update(
            {
                "version": version,
                "tag": f"v{version}",
                "asset_name": f"ToolsHub-{version}-win-x64.zip",
                "download_url": f"{base}/v{version}/ToolsHub-{version}-win-x64.zip",
                "sha256": digest,
                "size_bytes": len(archive_bytes),
                "release_url": f"{base}/v{version}",
            }
        )
        self.catalog.set_json("/releases/download/catalog/release-manifest.json", manifest)
        return manifest

    def _make_runtime_paths(self):
        runtime_dir = os.path.join(self.root, "ToolsHub")
        bundled = os.path.join(runtime_dir, "_internal", "plugins")
        external = os.path.join(runtime_dir, "plugins")
        os.makedirs(bundled, exist_ok=True)
        os.makedirs(external, exist_ok=True)
        return runtime_dir, HubPaths(PROJECT_ROOT, runtime_dir, bundled, external)

    def test_core_update_non_frozen_refusal_trusted_request_and_active_task_blocking(self):
        runtime_dir, runtime_paths = self._make_runtime_paths()
        core_bytes = self._core_zip_bytes()
        self._serve_core_archive("0.2.0", core_bytes)

        # 1. Non-frozen source run exposes self_update_supported=False and refuses POST /core with 409
        source_app = create_app(
            {
                "HUB_PATHS": runtime_paths,
                "TESTING": True,
                "HUB_VERSION": "0.1.0",
                "HUB_IS_FROZEN": False,
                "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
            }
        )
        source_client = source_app.test_client()
        status = source_client.get("/api/hub/updates/status").get_json()
        self.assertFalse(status["hub"]["is_frozen"])
        self.assertFalse(status["hub"]["frozen"])
        self.assertFalse(status["hub"]["self_update_supported"])
        self.assertIn("source", status["hub"]["self_update_reason"].lower())

        # Untrusted requests rejected (ADR 0001)
        for kwargs in (
            {},
            {"headers": {"Origin": "http://localhost"}},
            {"headers": {"Origin": "http://evil.example", "X-Tools-Hub": "1"}},
            {"headers": {"Origin": "http://localhost", "Sec-Fetch-Site": "cross-site", "X-Tools-Hub": "1"}},
        ):
            self.assertEqual(source_client.post("/api/hub/updates/core", **kwargs).status_code, 403)

        before_requests = self.catalog.request_count()
        refused = source_client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
        self.assertEqual(refused.status_code, 409)
        self.assertIn("portable", refused.get_json()["error"].lower())
        self.assertEqual(self.catalog.request_count(), before_requests)

        # 2. Simulated frozen run blocks on Active Task (409) and busy plugin runtime (409)
        handoffs = []
        shutdowns = []
        frozen_app = create_app(
            {
                "HUB_PATHS": runtime_paths,
                "TESTING": True,
                "HUB_VERSION": "0.1.0",
                "HUB_IS_FROZEN": True,
                "HUB_PORT": 51234,
                "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
                "HUB_CORE_UPDATE_HANDOFF": handoffs.append,
                "HUB_SHUTDOWN": lambda: shutdowns.append(True),
            }
        )
        frozen_client = frozen_app.test_client()
        frozen_status = frozen_client.get("/api/hub/updates/status").get_json()
        self.assertTrue(frozen_status["hub"]["is_frozen"])
        self.assertTrue(frozen_status["hub"]["frozen"])
        self.assertTrue(frozen_status["hub"]["self_update_supported"])

        frozen_app.extensions["hub_tasks"].report("free_srt", "job-1", "Transcribing", status="running", progress=50)
        busy_resp = frozen_client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
        self.assertEqual(busy_resp.status_code, 409)
        self.assertIn("still working", busy_resp.get_json()["error"].lower())
        self.assertEqual(handoffs, [])
        self.assertEqual(shutdowns, [])

        frozen_app.extensions["hub_tasks"].report("free_srt", "job-1", "Transcribing", status="completed", progress=100)

        # Busy plugin runtime refusing prepare_restart() also blocks handoff with 409 and cleans up staging
        class BusyRuntime:
            def prepare_restart(self):
                return False

            def cancel_restart(self):
                pass

        frozen_app.extensions["hub_plugins"].append({"id": "busy_p", "name": "Busy Plugin"})
        frozen_app.extensions.setdefault("plugin_runtimes", {})["busy_p"] = BusyRuntime()
        rt_busy_resp = frozen_client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
        self.assertEqual(rt_busy_resp.status_code, 409)
        self.assertIn("still working", rt_busy_resp.get_json()["error"].lower())
        self.assertEqual(handoffs, [])
        self.assertEqual(shutdowns, [])
        self.assertEqual([n for n in os.listdir(runtime_dir) if n.startswith(".update-staging-")], [])

    def test_core_update_sha256_fail_closed_and_url_allowlist(self):
        _, runtime_paths = self._make_runtime_paths()
        core_bytes = self._core_zip_bytes()
        self._serve_core_archive("0.2.0", core_bytes, sha256_override="f" * 64)

        handoffs = []
        app = create_app(
            {
                "HUB_PATHS": runtime_paths,
                "TESTING": True,
                "HUB_VERSION": "0.1.0",
                "HUB_IS_FROZEN": True,
                "HUB_PORT": 51234,
                "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
                "HUB_CORE_UPDATE_HANDOFF": handoffs.append,
            }
        )
        client = app.test_client()
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)

        # Mismatched SHA-256 fails closed
        mismatch = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
        self.assertEqual(mismatch.status_code, 400)
        self.assertIn("sha-256", mismatch.get_json()["error"].lower())
        self.assertEqual(handoffs, [])

        # Missing or malformed digest fails closed before downloading
        svc = app.extensions["hub_updates"]
        for bad_digest in ("", "bad", None):
            with self.subTest(bad_digest=bad_digest):
                with svc._lock:
                    svc._cached_manifest["hub"]["sha256"] = bad_digest
                before_count = self.catalog.request_count()
                resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 400)
                self.assertIn("sha256", resp.get_json()["error"].lower())
                self.assertEqual(self.catalog.request_count(), before_count)

        # Disallowed URL fails before network request
        with svc._lock:
            svc._cached_manifest["hub"]["sha256"] = hashlib.sha256(core_bytes).hexdigest()
            svc._cached_manifest["hub"]["download_url"] = "https://evil.example/ToolsHub.zip"
        before_count = self.catalog.request_count()
        bad_url_resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
        self.assertEqual(bad_url_resp.status_code, 400)
        self.assertIn("allowlist", bad_url_resp.get_json()["error"].lower())
        self.assertEqual(self.catalog.request_count(), before_count)

    def test_core_update_archive_layout_and_safety_validation(self):
        runtime_dir, runtime_paths = self._make_runtime_paths()
        cases = {
            "not a zip": (b"not-a-zip", "not a valid zip"),
            "missing ToolsHub.exe": (self._core_zip_bytes(include_exe=False), "ToolsHub.exe"),
            "missing _internal": (self._core_zip_bytes(include_internal=False), "_internal"),
            "bundled plugins dir": (
                self._core_zip_bytes(extra={"plugins/demo/plugin.json": "{}"}),
                "user data directory",
            ),
            "bundled data dir": (
                self._core_zip_bytes(extra={"data/state.db": "x"}),
                "user data directory",
            ),
            "bundled models in wrapper": (
                self._core_zip_bytes(wrapper="ToolsHub", extra={"models/m.bin": "x"}),
                "user data directory",
            ),
            "bundled runtimes dir": (
                self._core_zip_bytes(extra={"runtimes/bin.exe": "x"}),
                "user data directory",
            ),
            "bundled uploads dir": (
                self._core_zip_bytes(extra={"uploads/in.wav": "x"}),
                "user data directory",
            ),
            "bundled outputs dir": (
                self._core_zip_bytes(extra={"outputs/out.srt": "x"}),
                "user data directory",
            ),
            "path traversal": (
                self._core_zip_bytes(extra={"_internal/../../escape.txt": "evil"}),
                "unsafe path",
            ),
            "windows reserved name": (
                self._core_zip_bytes(extra={"_internal/CON.txt": "evil"}),
                "unsafe path",
            ),
            "symlink": (
                self._core_zip_bytes(symlink_name="_internal/link"),
                "symbolic link",
            ),
        }

        handoffs = []
        app = create_app(
            {
                "HUB_PATHS": runtime_paths,
                "TESTING": True,
                "HUB_VERSION": "0.1.0",
                "HUB_IS_FROZEN": True,
                "HUB_PORT": 51234,
                "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
                "HUB_CORE_UPDATE_HANDOFF": handoffs.append,
            }
        )
        client = app.test_client()

        for label, (archive_bytes, expected_msg) in cases.items():
            with self.subTest(case=label):
                self._serve_core_archive("0.2.0", archive_bytes)
                client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)
                resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 400, resp.get_json())
                self.assertIn(expected_msg.lower(), resp.get_json()["error"].lower())
                self.assertEqual(handoffs, [])
                leftovers = [n for n in os.listdir(runtime_dir) if n.startswith((".update-", ".core-update-"))]
                self.assertEqual(leftovers, [])

        # Entry-count and unpacked byte caps
        many_bytes = self._core_zip_bytes(extra={"_internal/a.txt": "a", "_internal/b.txt": "b"})
        self._serve_core_archive("0.2.0", many_bytes)
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)
        with mock.patch.object(updates_module, "MAX_CORE_ENTRIES", 2):
            resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
            self.assertEqual(resp.status_code, 400)
            self.assertIn("too many entries", resp.get_json()["error"].lower())

        big_bytes = self._core_zip_bytes(extra={"_internal/payload.bin": b"A" * 2048})
        self._serve_core_archive("0.2.0", big_bytes)
        client.post("/api/hub/updates/check", headers=LOCAL_HEADERS)
        with mock.patch.object(updates_module, "MAX_CORE_UNPACKED_BYTES", 512):
            resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
            self.assertEqual(resp.status_code, 400)
            self.assertIn("maximum allowed size", resp.get_json()["error"].lower())

    def test_core_update_successful_handoff_in_simulated_frozen_mode(self):
        for layout in ("flat", "wrapped"):
            with self.subTest(layout=layout):
                sub_root = os.path.join(self.root, f"run_{layout}")
                runtime_dir = os.path.join(sub_root, "ToolsHub")
                bundled = os.path.join(runtime_dir, "_internal", "plugins")
                external = os.path.join(runtime_dir, "plugins")
                os.makedirs(bundled, exist_ok=True)
                os.makedirs(external, exist_ok=True)
                runtime_paths = HubPaths(PROJECT_ROOT, runtime_dir, bundled, external)

                core_bytes = self._core_zip_bytes(wrapper="ToolsHub" if layout == "wrapped" else None)
                expected_sha = hashlib.sha256(core_bytes).hexdigest()
                self._serve_core_archive("0.2.0", core_bytes)

                handoffs = []
                shutdowns = []
                app = create_app(
                    {
                        "HUB_PATHS": runtime_paths,
                        "TESTING": True,
                        "HUB_VERSION": "0.1.0",
                        "HUB_IS_FROZEN": True,
                        "HUB_PORT": 54321,
                        "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                        "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
                        "HUB_CORE_UPDATE_HANDOFF": handoffs.append,
                        "HUB_SHUTDOWN": lambda: shutdowns.append(True),
                    }
                )
                client = app.test_client()
                resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 200, resp.get_json())
                payload = resp.get_json()
                self.assertEqual(payload["status"], "updating")
                self.assertEqual(payload["from_version"], "0.1.0")
                self.assertEqual(payload["to_version"], "0.2.0")
                self.assertEqual(payload["port"], 54321)

                self.assertEqual(len(handoffs), 1)
                self.assertEqual(shutdowns, [True])
                handoff = handoffs[0]
                self.assertEqual(handoff["from_version"], "0.1.0")
                self.assertEqual(handoff["to_version"], "0.2.0")
                self.assertEqual(handoff["sha256"], expected_sha)
                self.assertEqual(handoff["runtime_dir"], os.path.abspath(runtime_dir))
                self.assertEqual(handoff["exiting_pid"], os.getpid())
                self.assertEqual(handoff["port"], 54321)

                staging_dir = handoff["staging_dir"]
                self.assertTrue(os.path.isdir(staging_dir))
                self.assertTrue(os.path.isfile(os.path.join(staging_dir, "ToolsHub.exe")))
                self.assertTrue(os.path.isdir(os.path.join(staging_dir, "_internal")))
                self.assertTrue(os.path.isfile(os.path.join(staging_dir, "core_updater.ps1")))
                with open(os.path.join(staging_dir, "ToolsHub.exe"), "rb") as f:
                    self.assertEqual(f.read(), b"MZ-new-exe-bytes")

    def test_startup_recovery_reads_result_exposes_status_and_cleans_staging_and_backups(self):
        for outcome in ("success", "rolled_back"):
            with self.subTest(outcome=outcome):
                parent_dir = os.path.join(self.root, f"recovery_{outcome}")
                runtime_dir = os.path.join(parent_dir, "ToolsHub")
                bundled = os.path.join(runtime_dir, "_internal", "plugins")
                external = os.path.join(runtime_dir, "plugins")
                os.makedirs(bundled, exist_ok=True)
                os.makedirs(external, exist_ok=True)

                # Seed user data that must NEVER be touched
                user_plugin_file = os.path.join(external, "my_tool", "plugin.json")
                user_model_file = os.path.join(runtime_dir, "models", "m.bin")
                os.makedirs(os.path.dirname(user_plugin_file), exist_ok=True)
                os.makedirs(os.path.dirname(user_model_file), exist_ok=True)
                with open(user_plugin_file, "w", encoding="utf-8") as f:
                    f.write('{"id":"my_tool"}')
                with open(user_model_file, "w", encoding="utf-8") as f:
                    f.write("keep-model")

                staging_dir = os.path.join(runtime_dir, ".update-staging-deadbeef")
                backup_dir = os.path.join(parent_dir, "ToolsHub.update-backup-0.1.0-20261211")
                stale_zip = os.path.join(runtime_dir, ".core-update-old.zip")
                os.makedirs(os.path.join(staging_dir, "_internal"), exist_ok=True)
                os.makedirs(os.path.join(backup_dir, "_internal"), exist_ok=True)
                with open(stale_zip, "wb") as f:
                    f.write(b"stale")

                result_path = updates_module.default_core_update_result_path(runtime_dir)
                with open(result_path, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "schema_version": 1,
                            "status": outcome,
                            "error": "Health check failed" if outcome == "rolled_back" else None,
                            "from_version": "0.1.0",
                            "to_version": "0.2.0",
                            "started_at": "2026-12-11T00:00:00Z",
                            "finished_at": "2026-12-11T00:00:10Z",
                            "runtime_dir": runtime_dir,
                            "staging_dir": staging_dir,
                            "backup_dir": backup_dir,
                            "port": 51234,
                            "pid": 4321,
                            "rollback_relaunched": outcome == "rolled_back",
                            "rollback_relaunch_healthy": outcome == "rolled_back",
                            "rollback_error": None,
                        },
                        f,
                    )

                app = create_app(
                    {
                        "HUB_PATHS": HubPaths(PROJECT_ROOT, runtime_dir, bundled, external),
                        "TESTING": True,
                        "HUB_VERSION": "0.2.0" if outcome == "success" else "0.1.0",
                    }
                )
                status = app.test_client().get("/api/hub/updates/status").get_json()
                last = status["last_core_update"]
                self.assertIsNotNone(last)
                self.assertEqual(last["status"], outcome)
                self.assertEqual(last["from_version"], "0.1.0")
                self.assertEqual(last["to_version"], "0.2.0")
                if outcome == "rolled_back":
                    self.assertEqual(last["error"], "Health check failed")
                    self.assertTrue(last["rollback_relaunched"])
                    self.assertTrue(last["rollback_relaunch_healthy"])
                else:
                    self.assertIsNone(last["error"])

                # Leftover staging, backup, temp zip, and consumed result record are cleaned up
                self.assertFalse(os.path.exists(staging_dir))
                self.assertFalse(os.path.exists(backup_dir))
                self.assertFalse(os.path.exists(stale_zip))
                self.assertFalse(os.path.exists(result_path))

                # User data untouched
                self.assertTrue(os.path.isfile(user_plugin_file))
                self.assertTrue(os.path.isfile(user_model_file))

                # Subsequent restart sees no stale last_core_update
                app2 = create_app(
                    {
                        "HUB_PATHS": HubPaths(PROJECT_ROOT, runtime_dir, bundled, external),
                        "TESTING": True,
                    }
                )
                self.assertIsNone(app2.test_client().get("/api/hub/updates/status").get_json()["last_core_update"])

    def test_spawn_detached_core_updater_uses_breakaway_flags_and_fallback(self):
        if sys.platform != "win32":
            self.skipTest("Windows-only detached spawn test")
        staging_dir = os.path.join(self.root, "staging")
        os.makedirs(staging_dir, exist_ok=True)
        script_path = os.path.join(staging_dir, "core_updater.ps1")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write("# stub\n")
        handoff = {
            "staging_dir": staging_dir,
            "runtime_dir": self.root,
            "staged_exe": os.path.join(staging_dir, "ToolsHub.exe"),
            "staged_internal": os.path.join(staging_dir, "_internal"),
            "updater_script": script_path,
            "result_path": os.path.join(self.root, "ToolsHub-update-result.json"),
            "exiting_pid": 9999,
            "port": 51234,
            "from_version": "0.1.0",
            "to_version": "0.2.0",
            "launch_args": [],
        }
        expected_flags = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NO_WINDOW
            | subprocess.CREATE_BREAKAWAY_FROM_JOB
        )
        fake_proc = mock.MagicMock(pid=4242)
        with mock.patch("hub.services.updates.subprocess.Popen", return_value=fake_proc) as popen_mock:
            pid = updates_module.spawn_detached_core_updater(handoff)
        self.assertEqual(pid, 4242)
        self.assertEqual(popen_mock.call_count, 1)
        _, kwargs = popen_mock.call_args
        self.assertEqual(kwargs["creationflags"], expected_flags)
        self.assertTrue(kwargs["close_fds"])

        # Fallback if parent job object denies breakaway (WinError 5)
        access_denied = OSError(13, "Access is denied")
        access_denied.winerror = 5
        with mock.patch("hub.services.updates.subprocess.Popen", side_effect=[access_denied, fake_proc]) as popen_mock:
            pid = updates_module.spawn_detached_core_updater(handoff)
        self.assertEqual(pid, 4242)
        self.assertEqual(popen_mock.call_count, 2)
        _, fallback_kwargs = popen_mock.call_args_list[1]
        self.assertEqual(
            fallback_kwargs["creationflags"],
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
        )

    def test_recover_core_updates_preserves_fresh_live_backup_and_staging_without_result_record(self):
        parent_dir = os.path.join(self.root, "live_recovery")
        runtime_dir = os.path.join(parent_dir, "ToolsHub")
        bundled = os.path.join(runtime_dir, "_internal", "plugins")
        external = os.path.join(runtime_dir, "plugins")
        os.makedirs(bundled, exist_ok=True)
        os.makedirs(external, exist_ok=True)

        live_staging = os.path.join(runtime_dir, ".update-staging-live1234")
        live_backup = os.path.join(parent_dir, "ToolsHub.update-backup-0.1.0-20261211-9999")
        stale_backup = os.path.join(parent_dir, "ToolsHub.update-backup-0.0.9-stale")
        os.makedirs(os.path.join(live_staging, "_internal"), exist_ok=True)
        os.makedirs(os.path.join(live_backup, "_internal"), exist_ok=True)
        os.makedirs(os.path.join(stale_backup, "_internal"), exist_ok=True)

        old_ts = time.time() - (updates_module.CORE_ORPHAN_CLEANUP_MIN_AGE_SECONDS + 120)
        os.utime(stale_backup, (old_ts, old_ts))

        # No ToolsHub-update-result.json exists yet (simulating create_app() while updater is in Wait-ForHealth).
        app = create_app(
            {
                "HUB_PATHS": HubPaths(PROJECT_ROOT, runtime_dir, bundled, external),
                "TESTING": True,
                "HUB_VERSION": "0.2.0",
            }
        )
        status = app.test_client().get("/api/hub/updates/status").get_json()
        self.assertIsNone(status["last_core_update"])
        self.assertTrue(os.path.isdir(live_staging))
        self.assertTrue(os.path.isdir(live_backup))
        self.assertFalse(os.path.exists(stale_backup))

    def test_lazy_recovery_picks_up_result_written_after_create_app_on_status_request(self):
        parent_dir = os.path.join(self.root, "lazy_recovery")
        runtime_dir = os.path.join(parent_dir, "ToolsHub")
        bundled = os.path.join(runtime_dir, "_internal", "plugins")
        external = os.path.join(runtime_dir, "plugins")
        os.makedirs(bundled, exist_ok=True)
        os.makedirs(external, exist_ok=True)

        staging_dir = os.path.join(runtime_dir, ".update-staging-cafebabe")
        backup_dir = os.path.join(parent_dir, "ToolsHub.update-backup-0.1.0-20261211-8888")
        os.makedirs(os.path.join(staging_dir, "_internal"), exist_ok=True)
        os.makedirs(os.path.join(backup_dir, "_internal"), exist_ok=True)

        app = create_app(
            {
                "HUB_PATHS": HubPaths(PROJECT_ROOT, runtime_dir, bundled, external),
                "TESTING": True,
                "HUB_VERSION": "0.2.0",
            }
        )
        # Before updater writes result JSON, live staging & backup remain intact.
        self.assertTrue(os.path.isdir(staging_dir))
        self.assertTrue(os.path.isdir(backup_dir))

        result_path = updates_module.default_core_update_result_path(runtime_dir)
        with open(result_path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "schema_version": 1,
                    "status": "success",
                    "error": None,
                    "from_version": "0.1.0",
                    "to_version": "0.2.0",
                    "started_at": "2026-12-11T00:00:00Z",
                    "finished_at": "2026-12-11T00:00:12Z",
                    "runtime_dir": runtime_dir,
                    "staging_dir": staging_dir,
                    "backup_dir": backup_dir,
                    "port": 51234,
                    "pid": 4321,
                    "rollback_relaunched": False,
                    "rollback_relaunch_healthy": False,
                    "rollback_error": None,
                },
                handle,
            )

        client = app.test_client()
        status = client.get("/api/hub/updates/status").get_json()
        last = status["last_core_update"]
        self.assertIsNotNone(last)
        self.assertEqual(last["status"], "success")
        self.assertEqual(last["from_version"], "0.1.0")
        self.assertEqual(last["to_version"], "0.2.0")
        self.assertFalse(os.path.exists(staging_dir))
        self.assertFalse(os.path.exists(backup_dir))
        self.assertFalse(os.path.exists(result_path))

        # Cached in-memory for subsequent status polls in the same process, absent on next restart.
        self.assertEqual(client.get("/api/hub/updates/status").get_json()["last_core_update"]["status"], "success")
        app2 = create_app(
            {
                "HUB_PATHS": HubPaths(PROJECT_ROOT, runtime_dir, bundled, external),
                "TESTING": True,
                "HUB_VERSION": "0.2.0",
            }
        )
        self.assertIsNone(app2.test_client().get("/api/hub/updates/status").get_json()["last_core_update"])

    def test_core_update_rejects_same_or_older_version_with_409_conflict(self):
        _, runtime_paths = self._make_runtime_paths()
        core_bytes = self._core_zip_bytes()
        for catalog_version in ("0.2.0", "0.1.0"):
            with self.subTest(catalog_version=catalog_version):
                self._serve_core_archive(catalog_version, core_bytes)
                handoffs = []
                shutdowns = []
                app = create_app(
                    {
                        "HUB_PATHS": runtime_paths,
                        "TESTING": True,
                        "HUB_VERSION": "0.2.0",
                        "HUB_IS_FROZEN": True,
                        "HUB_PORT": 51234,
                        "HUB_UPDATE_BASE_URL": self.catalog.base_url,
                        "HUB_UPDATE_MANIFEST_URL": self.catalog.manifest_url,
                        "HUB_CORE_UPDATE_HANDOFF": handoffs.append,
                        "HUB_SHUTDOWN": lambda: shutdowns.append(True),
                    }
                )
                client = app.test_client()
                resp = client.post("/api/hub/updates/core", headers=LOCAL_HEADERS)
                self.assertEqual(resp.status_code, 409, resp.get_json())
                self.assertIn("up to date", resp.get_json()["error"].lower())
                self.assertEqual(handoffs, [])
                self.assertEqual(shutdowns, [])


if __name__ == "__main__":
    unittest.main()
