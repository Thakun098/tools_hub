import hashlib
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile

from hub.app import PROJECT_ROOT
from hub.plugin_install import install_plugin_archive
from hub.services.updates import (
    ALLOWED_RELEASE_BASE_URL,
    ALLOWED_RELEASE_NOTES_BASE_URL,
    HubUpdateService,
    stage_core_update_archive,
    validate_release_manifest,
)
from hub.version import HUB_VERSION

SCRIPT_PATH = Path(PROJECT_ROOT) / "scripts" / "publish_release.ps1"
VERSION_FILE_PATH = Path(PROJECT_ROOT) / "hub" / "version.py"


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class _LocalReleaseServer:
    def __init__(self):
        self.routes = {}
        self.lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                with parent.lock:
                    spec = parent.routes.get(self.path)
                if spec is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                content_type, body = spec
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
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

    def serve_bytes(self, path, body, content_type="application/octet-stream"):
        with self.lock:
            self.routes[path] = (content_type, body)

    def serve_json(self, path, payload):
        self.serve_bytes(path, json.dumps(payload).encode("utf-8"), content_type="application/json")

    def close(self):
        self._server.shutdown()
        self._server.server_close()


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell 5.1 release script tests")
class ReleasePublishScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="toolshub-release-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.output_dir = self.root / "out"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.gh_trap_dir = self.root / "gh-trap"
        self.gh_trap_dir.mkdir(parents=True, exist_ok=True)
        self.gh_marker = self.root / "gh-was-called.txt"
        (self.gh_trap_dir / "gh.cmd").write_text(
            f'@echo %* >> "{self.gh_marker}"\r\n@exit /b 99\r\n',
            encoding="ascii",
        )
        self.initial_version_text = VERSION_FILE_PATH.read_text(encoding="utf-8")
        self.addCleanup(self._assert_version_file_untouched)

    def _assert_version_file_untouched(self):
        self.assertEqual(
            VERSION_FILE_PATH.read_text(encoding="utf-8"),
            self.initial_version_text,
            "hub/version.py must not be modified by -DryRun tests",
        )

    def _run_publish_script(self, args, *, check=True):
        powershell_exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        cmd = [
            powershell_exe,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT_PATH),
            *args,
        ]
        env = os.environ.copy()
        env["PATH"] = f"{self.gh_trap_dir};{env.get('PATH', '')}"
        result = subprocess.run(
            cmd,
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if check and result.returncode != 0:
            self.fail(
                f"publish_release.ps1 failed (exit {result.returncode}):\n"
                f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
            )
        return result

    def _make_dummy_portable_hub(self, name="ToolsHub"):
        portable = self.root / name
        internal = portable / "_internal"
        (internal / "hub" / "services").mkdir(parents=True, exist_ok=True)
        (portable / "ToolsHub.exe").write_bytes(b"MZ-dummy-hub-exe")
        (internal / "python311.dll").write_bytes(b"dummy-python-dll")
        (internal / "hub" / "version.py").write_text('HUB_VERSION = "0.2.0"\n', encoding="utf-8")
        # Decoy user data folders/files that MUST NOT be packaged into the core ZIP.
        for decoy_dir, decoy_file in (
            ("plugins", "demo/plugin.json"),
            ("data", "state.json"),
            ("models", "whisper.bin"),
            ("runtimes", "engine.exe"),
            ("uploads", "audio.wav"),
            ("outputs", "subtitles.srt"),
            ("external_plugins", "ext/plugin.json"),
        ):
            target = portable / decoy_dir / decoy_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("user-data", encoding="utf-8")
        (portable / "hub.log").write_text("log-line\n", encoding="utf-8")
        (portable / "hub_port.txt").write_text("5000\n", encoding="utf-8")
        return portable

    def _make_fixture_plugin(self, plugin_id="demo_tool", version="1.3.0", min_hub_version="0.1.0"):
        plugin_dir = self.root / "fixtures" / plugin_id
        pkg_name = f"toolshub_{plugin_id}"
        (plugin_dir / pkg_name).mkdir(parents=True, exist_ok=True)
        (plugin_dir / pkg_name / "__init__.py").write_text("MARKER = 'ok'\n", encoding="utf-8")
        (plugin_dir / "__init__.py").write_text(
            "from flask import Blueprint\n"
            "from hub.plugin_loader import PluginRegistration\n"
            "def register(plugin_dir, manifest, hub_paths):\n"
            f"    bp = Blueprint('{plugin_id}_bp', __name__)\n"
            "    bp.add_url_rule('/', 'index', lambda: 'ok')\n"
            "    return PluginRegistration(blueprint=bp)\n",
            encoding="utf-8",
        )
        manifest = {
            "id": plugin_id,
            "name": "Demo Tool",
            "description": "Fixture plugin for release script tests",
            "icon": "D",
            "version": version,
            "adapter_version": "1.0.0",
            "url_prefix": f"/{plugin_id}",
            "entry_point": "__init__:register",
            "python_package": pkg_name,
            "bundled": False,
            "distribution": {
                "include": ["plugin.json", "__init__.py", f"{pkg_name}/**/*.py"],
                "external_files": [],
            },
        }
        if min_hub_version is not None:
            manifest["min_hub_version"] = min_hub_version
        (plugin_dir / "plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return plugin_dir

    def _seed_existing_manifest(self, *, include_hub=True, extra_plugins=None):
        path = self.root / "existing-manifest.json"
        plugins = extra_plugins if extra_plugins is not None else {
            "other_plugin": {
                "id": "other_plugin",
                "name": "Other Plugin",
                "description": "Pre-existing plugin entry",
                "icon": "O",
                "version": "2.0.0",
                "adapter_version": "1.0.0",
                "min_hub_version": "0.1.0",
                "tag": "plugin-other_plugin-v2.0.0",
                "asset_name": "toolshub-plugin-other_plugin-2.0.0.zip",
                "download_url": f"{ALLOWED_RELEASE_BASE_URL}plugin-other_plugin-v2.0.0/toolshub-plugin-other_plugin-2.0.0.zip",
                "sha256": "c" * 64,
                "size_bytes": 4096,
                "release_url": f"{ALLOWED_RELEASE_NOTES_BASE_URL}tag/plugin-other_plugin-v2.0.0",
                "published_at": "2026-12-01T00:00:00Z",
            }
        }
        payload = {
            "schema_version": 1,
            "generated_at": "2026-12-01T00:00:00Z",
            "hub": {
                "version": "0.1.0",
                "tag": "v0.1.0",
                "asset_name": "ToolsHub-0.1.0-win-x64.zip",
                "download_url": f"{ALLOWED_RELEASE_BASE_URL}v0.1.0/ToolsHub-0.1.0-win-x64.zip",
                "sha256": "a" * 64,
                "size_bytes": 123456,
                "release_url": f"{ALLOWED_RELEASE_NOTES_BASE_URL}tag/v0.1.0",
                "published_at": "2026-12-01T00:00:00Z",
            } if include_hub else None,
            "plugins": plugins,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def test_dry_run_hub_packages_core_only_writes_sha256_and_preserves_existing_plugins(self):
        portable_dir = self._make_dummy_portable_hub()
        existing_manifest = self._seed_existing_manifest()

        self._run_publish_script([
            "-Target", "hub",
            "-Version", "0.2.0",
            "-PrebuiltHubDir", str(portable_dir),
            "-OutputDir", str(self.output_dir),
            "-ExistingManifestPath", str(existing_manifest),
            "-Python", sys.executable,
            "-DryRun",
        ])

        self.assertFalse(self.gh_marker.exists(), "gh CLI must not be invoked in -DryRun mode")

        zip_path = self.output_dir / "ToolsHub-0.2.0-win-x64.zip"
        sha_path = self.output_dir / "ToolsHub-0.2.0-win-x64.zip.sha256"
        manifest_path = self.output_dir / "release-manifest.json"
        self.assertTrue(zip_path.is_file())
        self.assertTrue(sha_path.is_file())
        self.assertTrue(manifest_path.is_file())

        expected_sha = _sha256_file(zip_path)
        sidecar_tokens = sha_path.read_text(encoding="utf-8").strip().split()
        self.assertEqual(sidecar_tokens, [expected_sha, "ToolsHub-0.2.0-win-x64.zip"])

        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
        self.assertIn("ToolsHub.exe", names)
        self.assertTrue(any(n.startswith("_internal/") for n in names))
        for name in names:
            self.assertNotIn("\\", name)
            self.assertTrue(
                name == "ToolsHub.exe" or name.startswith("_internal/"),
                f"Unexpected entry in core ZIP: {name}",
            )

        staging_dir = self.root / "staged-core"
        staged = stage_core_update_archive(str(zip_path), str(staging_dir))
        self.assertTrue(os.path.isfile(staged["staged_exe"]))
        self.assertTrue(os.path.isdir(staged["staged_internal"]))

        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        validated = validate_release_manifest(raw_manifest, allow_test_http=False)
        self.assertEqual(validated["hub"]["version"], "0.2.0")
        self.assertEqual(validated["hub"]["tag"], "v0.2.0")
        self.assertEqual(validated["hub"]["sha256"], expected_sha)
        self.assertEqual(validated["hub"]["size_bytes"], zip_path.stat().st_size)
        self.assertIn("other_plugin", validated["plugins"])
        self.assertEqual(validated["plugins"]["other_plugin"]["version"], "2.0.0")

    def test_dry_run_plugin_packages_valid_archive_preserves_hub_and_loads_via_update_service(self):
        portable_dir = self._make_dummy_portable_hub()
        existing_manifest = self._seed_existing_manifest()
        plugin_dir = self._make_fixture_plugin("demo_tool", version="1.3.0", min_hub_version=None)

        # First run Hub dry-run (using existing_manifest so other_plugin is present),
        # then run Plugin dry-run in the same OutputDir without -ExistingManifestPath
        # so sequential dry-runs also compose cleanly.
        self._run_publish_script([
            "-Target", "hub",
            "-Version", "0.2.0",
            "-PrebuiltHubDir", str(portable_dir),
            "-OutputDir", str(self.output_dir),
            "-ExistingManifestPath", str(existing_manifest),
            "-Python", sys.executable,
            "-DryRun",
        ])

        self._run_publish_script([
            "-Target", "plugin",
            "-PluginId", "demo_tool",
            "-PluginDir", str(plugin_dir),
            "-OutputDir", str(self.output_dir),
            "-Python", sys.executable,
            "-DryRun",
        ])

        self.assertFalse(self.gh_marker.exists(), "gh CLI must not be invoked in -DryRun mode")

        plugin_zip = self.output_dir / "toolshub-plugin-demo_tool-1.3.0.zip"
        plugin_sha = self.output_dir / "toolshub-plugin-demo_tool-1.3.0.zip.sha256"
        hub_zip = self.output_dir / "ToolsHub-0.2.0-win-x64.zip"
        manifest_path = self.output_dir / "release-manifest.json"
        self.assertTrue(plugin_zip.is_file())
        self.assertTrue(plugin_sha.is_file())

        expected_plugin_sha = _sha256_file(plugin_zip)
        self.assertEqual(
            plugin_sha.read_text(encoding="utf-8").strip().split(),
            [expected_plugin_sha, "toolshub-plugin-demo_tool-1.3.0.zip"],
        )

        # Verify plugin archive passes hub.plugin_install validation/installation.
        external_dir = self.root / "installed_plugins"
        bundled_dir = self.root / "bundled_plugins"
        external_dir.mkdir()
        bundled_dir.mkdir()
        installed_manifest = install_plugin_archive(
            str(plugin_zip),
            str(external_dir),
            str(bundled_dir),
            expected_plugin_id="demo_tool",
        )
        self.assertEqual(installed_manifest["id"], "demo_tool")
        self.assertEqual(installed_manifest["version"], "1.3.0")

        # Verify manifest passes strict production schema validation.
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        validated = validate_release_manifest(raw_manifest, allow_test_http=False)
        self.assertEqual(validated["hub"]["version"], "0.2.0")
        self.assertIn("other_plugin", validated["plugins"])
        self.assertIn("demo_tool", validated["plugins"])
        demo_entry = validated["plugins"]["demo_tool"]
        self.assertEqual(demo_entry["version"], "1.3.0")
        self.assertEqual(demo_entry["adapter_version"], "1.0.0")
        self.assertEqual(demo_entry["min_hub_version"], "0.1.0")
        self.assertEqual(demo_entry["tag"], "plugin-demo_tool-v1.3.0")
        self.assertEqual(demo_entry["sha256"], expected_plugin_sha)
        self.assertEqual(demo_entry["size_bytes"], plugin_zip.stat().st_size)

        # Load generated manifest and archives through HubUpdateService via a real loopback HTTP server.
        server = _LocalReleaseServer()
        self.addCleanup(server.close)
        base = server.base_url.rstrip("/")

        loopback_manifest = json.loads(json.dumps(raw_manifest))
        loopback_manifest["hub"]["download_url"] = loopback_manifest["hub"]["download_url"].replace(
            ALLOWED_RELEASE_BASE_URL, server.base_url
        )
        loopback_manifest["hub"]["release_url"] = f"{base}/v0.2.0"
        for pid, entry in loopback_manifest["plugins"].items():
            entry["download_url"] = entry["download_url"].replace(ALLOWED_RELEASE_BASE_URL, server.base_url)
            entry["release_url"] = f"{base}/{entry['tag']}"

        server.serve_json("/releases/download/catalog/release-manifest.json", loopback_manifest)
        server.serve_bytes("/releases/download/v0.2.0/ToolsHub-0.2.0-win-x64.zip", hub_zip.read_bytes())
        server.serve_bytes(
            "/releases/download/plugin-demo_tool-v1.3.0/toolshub-plugin-demo_tool-1.3.0.zip",
            plugin_zip.read_bytes(),
        )

        svc_external = self.root / "svc_external"
        svc_bundled = self.root / "svc_bundled"
        svc_runtime = self.root / "svc_runtime"
        svc_external.mkdir()
        svc_bundled.mkdir()
        svc_runtime.mkdir()

        svc = HubUpdateService(
            hub_version="0.1.0",
            manifest_url=server.manifest_url,
            allowed_base_url=server.base_url,
            allow_test_http=True,
            is_frozen=True,
        )
        status = svc.check_for_updates(force=True)
        self.assertEqual(status["status"], "ok")
        self.assertTrue(status["hub"]["update_available"])
        self.assertEqual(status["hub"]["latest_version"], "0.2.0")

        svc_installed = svc.install_plugin_from_catalog(
            "demo_tool",
            external_plugins_dir=str(svc_external),
            bundled_plugins_dir=str(svc_bundled),
            runtime_root=str(svc_runtime),
        )
        self.assertEqual(svc_installed["version"], "1.3.0")

        handoff_calls = []
        handoff_ctx, _ = svc.apply_core_update(
            runtime_root=str(svc_runtime),
            resource_root=PROJECT_ROOT,
            port=5055,
            handoff_executor=lambda ctx: handoff_calls.append(ctx) or "ok",
        )
        self.assertEqual(len(handoff_calls), 1)
        self.assertTrue(os.path.isfile(handoff_ctx["staged_exe"]))
        self.assertTrue(os.path.isdir(handoff_ctx["staged_internal"]))

    def test_rejects_invalid_semver_and_missing_hub_for_plugin_only_manifest(self):
        portable_dir = self._make_dummy_portable_hub()
        bad_ver = self._run_publish_script([
            "-Target", "hub",
            "-Version", "v0.2.0",
            "-PrebuiltHubDir", str(portable_dir),
            "-OutputDir", str(self.output_dir),
            "-DryRun",
        ], check=False)
        self.assertNotEqual(bad_ver.returncode, 0)
        self.assertFalse(self.gh_marker.exists())

        plugin_dir = self._make_fixture_plugin("demo_tool")
        no_hub = self._run_publish_script([
            "-Target", "plugin",
            "-PluginId", "demo_tool",
            "-PluginDir", str(plugin_dir),
            "-OutputDir", str(self.output_dir),
            "-Python", sys.executable,
            "-DryRun",
        ], check=False)
        self.assertNotEqual(no_hub.returncode, 0)
        self.assertFalse(self.gh_marker.exists())

    def test_dry_run_plugin_updates_only_target_entry_and_respects_min_hub_version(self):
        plugin_dir = self._make_fixture_plugin("demo_tool", version="2.1.0", min_hub_version="0.2.0")
        existing_manifest = self._seed_existing_manifest(
            extra_plugins={
                "other_plugin": {
                    "id": "other_plugin",
                    "name": "Other Plugin",
                    "description": "Pre-existing sibling",
                    "icon": "O",
                    "version": "2.0.0",
                    "adapter_version": "1.0.0",
                    "min_hub_version": "0.1.0",
                    "tag": "plugin-other_plugin-v2.0.0",
                    "asset_name": "toolshub-plugin-other_plugin-2.0.0.zip",
                    "download_url": f"{ALLOWED_RELEASE_BASE_URL}plugin-other_plugin-v2.0.0/toolshub-plugin-other_plugin-2.0.0.zip",
                    "sha256": "c" * 64,
                    "size_bytes": 4096,
                    "release_url": f"{ALLOWED_RELEASE_NOTES_BASE_URL}tag/plugin-other_plugin-v2.0.0",
                    "published_at": "2026-12-01T00:00:00Z",
                },
                "demo_tool": {
                    "id": "demo_tool",
                    "name": "Demo Tool",
                    "description": "Old version",
                    "icon": "D",
                    "version": "1.0.0",
                    "adapter_version": "1.0.0",
                    "min_hub_version": "0.1.0",
                    "tag": "plugin-demo_tool-v1.0.0",
                    "asset_name": "toolshub-plugin-demo_tool-1.0.0.zip",
                    "download_url": f"{ALLOWED_RELEASE_BASE_URL}plugin-demo_tool-v1.0.0/toolshub-plugin-demo_tool-1.0.0.zip",
                    "sha256": "d" * 64,
                    "size_bytes": 1024,
                    "release_url": f"{ALLOWED_RELEASE_NOTES_BASE_URL}tag/plugin-demo_tool-v1.0.0",
                    "published_at": "2026-12-01T00:00:00Z",
                },
            }
        )

        self._run_publish_script([
            "-Target", "plugin",
            "-PluginId", "demo_tool",
            "-PluginDir", str(plugin_dir),
            "-ExistingManifestPath", str(existing_manifest),
            "-OutputDir", str(self.output_dir),
            "-Python", sys.executable,
            "-DryRun",
        ])

        raw = json.loads((self.output_dir / "release-manifest.json").read_text(encoding="utf-8"))
        validated = validate_release_manifest(raw, allow_test_http=False)
        self.assertEqual(validated["hub"]["version"], "0.1.0")
        self.assertEqual(validated["hub"]["sha256"], "a" * 64)
        self.assertEqual(validated["plugins"]["other_plugin"]["version"], "2.0.0")
        self.assertEqual(validated["plugins"]["other_plugin"]["sha256"], "c" * 64)
        self.assertEqual(validated["plugins"]["demo_tool"]["version"], "2.1.0")
        self.assertEqual(validated["plugins"]["demo_tool"]["min_hub_version"], "0.2.0")

    def test_verify_version_only_checks_hub_version_file(self):
        portable_dir = self._make_dummy_portable_hub()
        mismatch = self._run_publish_script([
            "-Target", "hub",
            "-Version", "9.9.9",
            "-PrebuiltHubDir", str(portable_dir),
            "-OutputDir", str(self.output_dir),
            "-Python", sys.executable,
            "-VerifyVersionOnly",
            "-DryRun",
        ], check=False)
        self.assertNotEqual(mismatch.returncode, 0)

        self._run_publish_script([
            "-Target", "hub",
            "-Version", HUB_VERSION,
            "-PrebuiltHubDir", str(portable_dir),
            "-OutputDir", str(self.output_dir),
            "-Python", sys.executable,
            "-VerifyVersionOnly",
            "-DryRun",
        ])
        self.assertTrue((self.output_dir / f"ToolsHub-{HUB_VERSION}-win-x64.zip").is_file())


if __name__ == "__main__":
    unittest.main()
