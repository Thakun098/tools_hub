"""Flask HTTP tests for FreeSRT Setup UI engine toggle and preference persistence."""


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
