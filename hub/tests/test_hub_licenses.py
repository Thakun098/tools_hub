import json
import os
import tempfile
import unittest

from hub.app import HubPaths, PROJECT_ROOT, create_app
from hub.services.licenses import collect_plugin_licenses, read_plugin_license_file


def _write_text(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def _create_dummy_plugin(root, plugin_id, name=None, version="1.2.3", notices=None, license_files=None):
    plugin_dir = os.path.join(root, plugin_id)
    os.makedirs(os.path.join(plugin_dir, plugin_id), exist_ok=True)
    _write_text(os.path.join(plugin_dir, plugin_id, "__init__.py"), "")
    _write_text(
        os.path.join(plugin_dir, "adapter.py"),
        (
            "from flask import Blueprint\n"
            "from hub.plugin_loader import PluginRegistration\n"
            "def register(plugin_dir, manifest, hub_paths):\n"
            f"    bp = Blueprint('{plugin_id}_bp', __name__)\n"
            "    return PluginRegistration(blueprint=bp)\n"
        ),
    )
    manifest = {
        "id": plugin_id,
        "name": name or plugin_id,
        "version": version,
        "adapter_version": "1.0.0",
        "url_prefix": f"/{plugin_id}",
        "entry_point": "adapter:register",
        "python_package": plugin_id,
    }
    _write_text(os.path.join(plugin_dir, "plugin.json"), json.dumps(manifest))

    if notices is not None:
        _write_text(os.path.join(plugin_dir, "THIRD_PARTY_NOTICES.md"), notices)

    if license_files:
        for rel_name, content in license_files.items():
            _write_text(os.path.join(plugin_dir, "licenses", rel_name), content)

    return plugin_dir


class HubLicensesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.bundled = os.path.join(self.root, "bundled")
        self.external = os.path.join(self.root, "external")
        os.makedirs(self.bundled)
        os.makedirs(self.external)
        self.paths = HubPaths(PROJECT_ROOT, self.root, self.bundled, self.external)

    def tearDown(self):
        self.temp.cleanup()

    def _make_app(self):
        return create_app({"HUB_PATHS": self.paths, "TESTING": True})

    def test_collect_and_api_list_plugin_licenses(self):
        _create_dummy_plugin(
            self.bundled,
            "alpha_tool",
            name="Alpha Tool",
            version="2.0.0",
            notices="# Third-party notices\n\n- Uses `ffmpeg`\n",
            license_files={
                "MIT.txt": "MIT License text",
                "Apache-2.0.md": "Apache text",
                "nested/ignored.txt": "Should not be listed",
                "ignored.bin": "Not txt or md",
            },
        )
        _create_dummy_plugin(
            self.external,
            "beta_tool",
            name="Beta Tool",
            version="0.5.0",
            notices=None,
            license_files={"BSD.txt": "BSD License text"},
        )
        _create_dummy_plugin(
            self.external,
            "plain_tool",
            name="Plain Tool",
            version="1.0.0",
            notices=None,
            license_files=None,
        )

        app = self._make_app()
        client = app.test_client()

        resp = client.get("/api/hub/licenses")
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertIn("plugins", payload)

        by_id = {item["id"]: item for item in payload["plugins"]}
        self.assertEqual(set(by_id.keys()), {"alpha_tool", "beta_tool"})

        alpha = by_id["alpha_tool"]
        self.assertEqual(alpha["name"], "Alpha Tool")
        self.assertEqual(alpha["version"], "2.0.0")
        self.assertIn("Third-party notices", alpha["notices_markdown"])
        self.assertEqual(alpha["license_files"], ["Apache-2.0.md", "MIT.txt"])

        beta = by_id["beta_tool"]
        self.assertIsNone(beta["notices_markdown"])
        self.assertEqual(beta["license_files"], ["BSD.txt"])

    def test_get_valid_license_file_returns_full_content(self):
        _create_dummy_plugin(
            self.bundled,
            "gamma_tool",
            name="Gamma Tool",
            license_files={"GPL-3.0.txt": "GNU GENERAL PUBLIC LICENSE\nVersion 3"},
        )

        app = self._make_app()
        client = app.test_client()

        resp = client.get("/api/hub/licenses/gamma_tool/GPL-3.0.txt")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["plugin_id"], "gamma_tool")
        self.assertEqual(data["filename"], "GPL-3.0.txt")
        self.assertEqual(data["content"], "GNU GENERAL PUBLIC LICENSE\nVersion 3")

    def test_path_traversal_and_unknown_plugin_or_file_are_rejected(self):
        plugin_dir = _create_dummy_plugin(
            self.bundled,
            "delta_tool",
            name="Delta Tool",
            license_files={
                "MIT.txt": "MIT OK",
                "sub/secret.txt": "NESTED SECRET",
            },
        )

        # Direct unit checks on read_plugin_license_file
        plugins = [{"id": "delta_tool", "name": "Delta Tool", "version": "1.0.0", "_dir": plugin_dir}]
        for bad_name in ("../plugin.json", "..\\plugin.json", "sub/secret.txt", "MIT.txt\x00.txt", "..", "."):
            content, err = read_plugin_license_file(plugins, "delta_tool", bad_name)
            self.assertIsNone(content, f"Expected None for {bad_name!r}")
            self.assertEqual(err, "invalid_filename", f"Expected invalid_filename for {bad_name!r}")

        content, err = read_plugin_license_file(plugins, "unknown_plugin", "MIT.txt")
        self.assertIsNone(content)
        self.assertEqual(err, "not_found")

        content, err = read_plugin_license_file(plugins, "delta_tool", "MISSING.txt")
        self.assertIsNone(content)
        self.assertEqual(err, "not_found")

        # HTTP endpoint checks
        app = self._make_app()
        client = app.test_client()

        for url in (
            "/api/hub/licenses/delta_tool/../plugin.json",
            "/api/hub/licenses/delta_tool/..%2Fplugin.json",
            "/api/hub/licenses/delta_tool/..%5Cplugin.json",
            "/api/hub/licenses/delta_tool/sub/secret.txt",
        ):
            resp = client.get(url)
            self.assertIn(resp.status_code, (400, 404), f"Unexpected status {resp.status_code} for {url}")
            body = resp.get_data(as_text=True)
            self.assertNotIn("adapter_version", body)
            self.assertNotIn("NESTED SECRET", body)

        missing_plugin = client.get("/api/hub/licenses/no_such_plugin/MIT.txt")
        self.assertEqual(missing_plugin.status_code, 404)
        self.assertIn("error", missing_plugin.get_json())

        missing_file = client.get("/api/hub/licenses/delta_tool/NOPE.txt")
        self.assertEqual(missing_file.status_code, 404)
        self.assertIn("error", missing_file.get_json())

    def test_collect_skips_plugins_without_dir(self):
        self.assertEqual(collect_plugin_licenses([{"id": "ghost", "name": "Ghost", "version": "1.0.0"}]), [])

    def test_hub_page_includes_licenses_card_and_rail_trigger(self):
        app = self._make_app()
        client = app.test_client()
        resp = client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('id="hub-licenses-card"', html)
        self.assertIn('id="btn-rail-licenses"', html)
