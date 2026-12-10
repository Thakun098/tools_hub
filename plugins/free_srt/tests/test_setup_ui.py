"""Flask HTTP tests for FreeSRT Setup UI engine toggle and preference persistence."""

from pathlib import Path


def test_setup_page_renders_engine_toggle_and_paxa_controls(make_app):
    _, _, client = make_app()

    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert 'id="engine-toggle"' in html
    assert 'data-engine="whisper"' in html
    assert 'data-engine="paxa"' in html
    assert 'id="paxa-runtime-banner"' in html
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
