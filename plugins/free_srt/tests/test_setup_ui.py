"""Flask HTTP tests for FreeSRT Setup UI engine toggle and preference persistence."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest


def test_setup_page_renders_engine_toggle_and_paxa_controls(make_app):
    _, _, client = make_app()

    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert 'id="engine-toggle"' in html
    assert 'id="engine-attribution"' in html
    assert 'data-engine="whisper"' in html
    assert 'data-engine="paxa"' in html
    assert 'id="paxa-runtime-banner"' in html
    assert 'id="paxa-runtime-attribution"' in html
    assert 'id="btn-download-paxa-runtime"' in html
    assert 'id="btn-cancel-paxa-runtime"' in html
    assert 'id="paxa-language-display"' in html
    assert 'id="paxa-compute-note"' in html


def test_preferences_persist_engine_selection(make_app):
    _, _, client = make_app()

    put_paxa = client.put("/api/preferences", json={"engine": "paxa"})
    assert put_paxa.status_code == 200
    assert put_paxa.get_json()["engine"] == "paxa"

    get_paxa = client.get("/api/preferences")
    assert get_paxa.status_code == 200
    assert get_paxa.get_json()["engine"] == "paxa"

    put_whisper = client.put("/api/preferences", json={"engine": "whisper"})
    assert put_whisper.status_code == 200
    assert put_whisper.get_json()["engine"] == "whisper"


def test_models_endpoint_exposes_paxa_attribution_metadata(make_app):
    _, _, client = make_app()

    resp = client.get("/api/models")
    assert resp.status_code == 200
    models = resp.get_json()
    paxa_model = next(m for m in models if m["filename"] == "paxa-poopeyasr-50m-int8")

    assert paxa_model["engine"] == "paxa"
    assert paxa_model["attribution"] == "Paxa PoopeyASR by Paxa Labs"
    assert paxa_model["license"] == "CC BY-SA 4.0"
    assert paxa_model["source_url"] == "https://huggingface.co/paxalabs/paxa-poopeyasr-50m"


def test_paxa_licensing_notices_and_license_files_present():
    plugin_root = Path(__file__).resolve().parent.parent
    notices = (plugin_root / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "Paxa PoopeyASR by Paxa Labs" in notices
    assert "https://huggingface.co/paxalabs/paxa-poopeyasr-50m" in notices
    assert "paxa-poopeyasr-CC-BY-SA-4.0.txt" in notices
    assert "paxa-poopeyasr-Apache-2.0.txt" in notices
    assert "paxa-poopeyasr-NOTICE.txt" in notices

    licenses_dir = plugin_root / "licenses"
    cc_text = (licenses_dir / "paxa-poopeyasr-CC-BY-SA-4.0.txt").read_text(encoding="utf-8")
    apache_text = (licenses_dir / "paxa-poopeyasr-Apache-2.0.txt").read_text(encoding="utf-8")
    notice_text = (licenses_dir / "paxa-poopeyasr-NOTICE.txt").read_text(encoding="utf-8")

    assert "Attribution-ShareAlike 4.0 International" in cc_text
    assert "Section 8" in cc_text
    assert "Apache License" in apache_text
    assert "Version 2.0, January 2004" in apache_text
    assert "Paxa PoopeyASR by Paxa Labs" in notice_text
    assert "https://huggingface.co/paxalabs/paxa-poopeyasr-50m" in notice_text


def test_engine_attribution_js_helper():
    runtime_bin = shutil.which("bun") or shutil.which("node")
    if not runtime_bin:
        pytest.skip("bun or node required to execute JS helper test")

    plugin_root = Path(__file__).resolve().parent.parent
    module_url = (plugin_root / "static" / "js" / "engine_logic.js").as_uri()
    script = (
        f"import {{ engineAttribution }} from {json.dumps(module_url)};\n"
        "const results = {\n"
        "  missing: engineAttribution(null, 'en'),\n"
        "  noAttr: engineAttribution({ license: 'MIT' }, 'en'),\n"
        "  paxaEn: engineAttribution({\n"
        "    attribution: 'Paxa PoopeyASR by Paxa Labs',\n"
        "    license: 'CC BY-SA 4.0',\n"
        "    source_url: 'https://huggingface.co/paxalabs/paxa-poopeyasr-50m',\n"
        "    commercial_use_allowed: true,\n"
        "  }, 'en'),\n"
        "  paxaTh: engineAttribution({\n"
        "    attribution: 'Paxa PoopeyASR by Paxa Labs',\n"
        "    license: 'CC BY-SA 4.0',\n"
        "    source_url: 'https://huggingface.co/paxalabs/paxa-poopeyasr-50m',\n"
        "    commercial_use_allowed: true,\n"
        "  }, 'th'),\n"
        "  noLicenseNoCommercial: engineAttribution({\n"
        "    attribution: 'Custom Engine',\n"
        "    commercial_use_allowed: false,\n"
        "  }, 'en'),\n"
        "};\n"
        "console.log(JSON.stringify(results));\n"
    )
    proc = subprocess.run(
        [runtime_bin, "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"JS execution failed: {proc.stderr}"
    results = json.loads(proc.stdout.strip())

    assert results["missing"] is None
    assert results["noAttr"] is None
    assert results["paxaEn"] == {
        "text": "Paxa PoopeyASR by Paxa Labs (CC BY-SA 4.0)",
        "url": "https://huggingface.co/paxalabs/paxa-poopeyasr-50m",
        "commercialNote": "Commercial use allowed",
    }
    assert results["paxaTh"] == {
        "text": "Paxa PoopeyASR by Paxa Labs (CC BY-SA 4.0)",
        "url": "https://huggingface.co/paxalabs/paxa-poopeyasr-50m",
        "commercialNote": "ใช้งานเชิงพาณิชย์ได้",
    }
    assert results["noLicenseNoCommercial"] == {
        "text": "Custom Engine",
        "url": "",
        "commercialNote": "",
    }


def test_build_paxa_runtime_bundles_notices_and_parses_cleanly():
    plugin_root = Path(__file__).resolve().parent.parent
    script_path = plugin_root / "build_paxa_runtime.ps1"
    script_text = script_path.read_text(encoding="utf-8")

    notice_idx = script_text.find("paxa-poopeyasr-NOTICE.txt")
    apache_idx = script_text.find("paxa-poopeyasr-Apache-2.0.txt")
    compress_idx = script_text.find("Compress-Archive")

    assert notice_idx != -1
    assert apache_idx != -1
    assert compress_idx != -1
    assert notice_idx < compress_idx
    assert apache_idx < compress_idx
    assert "Copy-Item" in script_text[min(notice_idx, apache_idx):compress_idx]
    assert "$stagedDir" in script_text[min(notice_idx, apache_idx):compress_idx]

    powershell_bin = shutil.which("powershell") or shutil.which("pwsh")
    if powershell_bin:
        parse_cmd = (
            "$errors = $null; "
            f"[System.Management.Automation.Language.Parser]::ParseFile('{script_path}', [ref]$null, [ref]$errors) | Out-Null; "
            "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.Message }; exit 1 }"
        )
        proc = subprocess.run(
            [powershell_bin, "-NoProfile", "-Command", parse_cmd],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"PowerShell parse failed: {proc.stderr}"


def test_standalone_rejects_cross_origin_and_non_loopback_mutations(tmp_path):
    from app import create_app as create_standalone_app

    standalone = create_standalone_app({"APP_DIR": str(tmp_path), "TESTING": True})
    client = standalone.test_client()

    blocked_cases = [
        {"headers": {"Sec-Fetch-Site": "cross-site"}},
        {"headers": {"Origin": "https://evil.example"}},
        {"headers": {"Origin": "http://localhost:9999"}},
        {"headers": {"Origin": "null"}},
        {"base_url": "http://evil.example", "headers": {"Origin": "http://evil.example"}},
        {"base_url": "http://evil.example"},
    ]
    for kwargs in blocked_cases:
        resp = client.put("/api/preferences", json={"engine": "paxa"}, **kwargs)
        assert resp.status_code == 403

    same_origin = client.put(
        "/api/preferences",
        json={"engine": "paxa"},
        base_url="http://127.0.0.1:8765",
        headers={"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
    )
    assert same_origin.status_code == 200

    assert (
        client.get(
            "/api/models",
            headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 200
    )
