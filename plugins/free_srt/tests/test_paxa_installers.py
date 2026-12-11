"""Flask HTTP tests for Paxa runtime and archive model installers."""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import zipfile

import pytest

from toolshub_free_srt import engines as engines_mod
from toolshub_free_srt import installers as installers_mod


def _make_zip_bytes(entries, *, symlinks=None):
    """Build an in-memory ZIP archive from ``{arcname: bytes_or_str}``."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            payload = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, payload)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, target.encode("utf-8"))
    return buf.getvalue()


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


class _FakeStreamResponse:
    def __init__(self, payload, *, chunk_size=1024, on_first_chunk=None, gate=None):
        self._payload = payload
        self._chunk_size = chunk_size
        self._on_first_chunk = on_first_chunk
        self._gate = gate
        self.headers = {"content-length": str(len(payload))}
        self.closed = False

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=1024 * 1024):
        step = min(self._chunk_size, chunk_size)
        for idx in range(0, len(self._payload), step):
            if self.closed:
                break
            yield self._payload[idx:idx + step]
            if idx == 0 and self._on_first_chunk is not None:
                self._on_first_chunk.set()
            if idx == 0 and self._gate is not None:
                self._gate.wait(timeout=5)

    def close(self):
        self.closed = True
        if self._gate is not None:
            self._gate.set()


def _wait_for_status(client, endpoint, key, terminal=("completed", "failed", "cancelled"), timeout=5.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        resp = client.get(endpoint)
        assert resp.status_code == 200
        data = resp.get_json()
        _assert_no_private_keys(data)
        last = data.get(key)
        if last and last.get("status") in terminal:
            return last
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {key} on {endpoint}; last={last}")


def _assert_no_private_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert not str(k).startswith("_"), f"Private key leaked in JSON: {k}"
            _assert_no_private_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_private_keys(item)


def _list_leftovers(folder):
    if not os.path.isdir(folder):
        return []
    return [
        name for name in os.listdir(folder)
        if name.endswith(".tmp.zip") or name.endswith(".tmp") or name.startswith(".")
    ]


# ---------------------------------------------------------------------------
# 1. GET /api/engines & endpoint validation
# ---------------------------------------------------------------------------

def test_get_engines_metadata_attribution_and_env_overrides(make_app, monkeypatch):
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://example.test/paxa-custom.zip")
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SIZE", "195 MB")
    _, _, client = make_app()

    resp = client.get("/api/engines")
    assert resp.status_code == 200
    body = resp.get_json()
    _assert_no_private_keys(body)

    assert body["default_engine"] == "whisper"
    by_id = {item["id"]: item for item in body["engines"]}
    assert set(by_id) == {"whisper", "paxa"}

    whisper = by_id["whisper"]
    assert whisper["builtin"] is True
    assert whisper["supports_gpu"] is True
    assert whisper["supports_language_selection"] is True
    assert whisper["license"] == "MIT"
    assert whisper["attribution"] == "whisper.cpp"
    assert whisper["source_url"] == "https://github.com/ggml-org/whisper.cpp"
    assert whisper["commercial_use_allowed"] is True
    assert whisper["download_available"] is False

    paxa = by_id["paxa"]
    assert paxa["builtin"] is False
    assert paxa["installed"] is False
    assert paxa["supports_gpu"] is False
    assert paxa["supports_language_selection"] is False
    assert paxa["license"] == "CC BY-SA 4.0"
    assert "Paxa" in paxa["attribution"]
    assert paxa["source_url"].startswith("https://huggingface.co/")
    assert paxa["commercial_use_allowed"] is True
    assert paxa["download_available"] is True
    assert paxa["download_size"] == "195 MB"
    assert paxa["download_status"] == "not_downloaded"
    assert paxa["download_progress"] == 0
    assert paxa["download_error"] is None


def test_engine_endpoint_validation_and_unavailable_url(make_app, monkeypatch):
    _, _, client = make_app()

    assert client.post("/api/engines/whisper/download").status_code == 400
    assert client.post("/api/engines/unknown/download").status_code == 400
    assert client.post("/api/engines/unknown/cancel").status_code == 400

    monkeypatch.delenv("FREESRT_PAXA_RUNTIME_URL", raising=False)
    monkeypatch.setitem(engines_mod.ENGINES_INFO["paxa"], "url", "")
    resp = client.post("/api/engines/paxa/download")
    assert resp.status_code == 503


# ---------------------------------------------------------------------------
# 2. Engine runtime installer: happy path, failures, cancellation
# ---------------------------------------------------------------------------

def test_paxa_engine_download_happy_path(make_app, monkeypatch):
    zip_bytes = _make_zip_bytes({
        "freesrt-paxa/freesrt-paxa.exe": b"MZ-fake-exe",
        "freesrt-paxa/runtime-manifest.json": json.dumps({"version": engines_mod.PAXA_RUNTIME_VERSION}),
    })
    expected_sha = _sha256_bytes(zip_bytes)
    custom_url = "https://staging.example.test/FreeSRT-paxa-cpu-win-x64.zip"

    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", custom_url)
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SHA256", expected_sha)
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SIZE", "177 MB")

    requested_urls = []
    probed_cmds = []

    def fake_get(url, stream=True, timeout=None):
        requested_urls.append(url)
        return _FakeStreamResponse(zip_bytes)

    def fake_run(cmd, **kwargs):
        probed_cmds.append(cmd)
        assert cmd[1:] == ["--help"]
        assert os.path.isfile(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, stdout=b"usage: freesrt-paxa", stderr=b"")

    monkeypatch.setattr(installers_mod.requests, "get", fake_get)
    monkeypatch.setattr(installers_mod.subprocess, "run", fake_run)

    _, runtime, client = make_app()
    start = client.post("/api/engines/paxa/download")
    assert start.status_code == 200
    assert start.get_json() == {"status": "downloading", "engine": "paxa"}

    final = _wait_for_status(client, "/api/engines/download-status", "paxa")
    assert final["status"] == "completed"
    assert final["progress"] == 100
    assert final["error"] is None
    assert requested_urls == [custom_url]
    assert len(probed_cmds) == 1

    engines_resp = client.get("/api/engines").get_json()
    paxa = next(e for e in engines_resp["engines"] if e["id"] == "paxa")
    assert paxa["installed"] is True
    assert paxa["source"] == "installed"
    assert paxa["download_size"] == "177 MB"

    version_root = engines_mod.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa")
    assert os.path.isfile(os.path.join(version_root, "freesrt-paxa", "freesrt-paxa.exe"))
    assert _list_leftovers(os.path.dirname(version_root)) == []

    # Idempotent second request does not re-download
    again = client.post("/api/engines/paxa/download")
    assert again.status_code == 200
    assert again.get_json() == {"status": "installed", "engine": "paxa"}
    assert len(requested_urls) == 1


def test_paxa_engine_download_sha256_mismatch_cleans_up(make_app, monkeypatch):
    zip_bytes = _make_zip_bytes({"freesrt-paxa.exe": b"MZ-fake"})
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://staging.example.test/paxa.zip")
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SHA256", "0" * 64)
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(zip_bytes),
    )

    _, runtime, client = make_app()
    assert client.post("/api/engines/paxa/download").status_code == 200

    final = _wait_for_status(client, "/api/engines/download-status", "paxa")
    assert final["status"] == "failed"
    assert final["error"]
    assert runtime.installed_engine_runtime("paxa") is None
    parent = os.path.dirname(engines_mod.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa"))
    assert _list_leftovers(parent) == []


@pytest.mark.parametrize(
    "zip_kwargs",
    [
        {"entries": {"../evil.exe": b"bad", "freesrt-paxa.exe": b"ok"}},
        {"entries": {"C:/evil.exe": b"bad", "freesrt-paxa.exe": b"ok"}},
        {"entries": {"C:evil.exe": b"bad", "freesrt-paxa.exe": b"ok"}},
        {"entries": {"/etc/evil": b"bad", "freesrt-paxa.exe": b"ok"}},
        {"entries": {"freesrt-paxa.exe": b"ok"}, "symlinks": {"link.exe": "../evil.exe"}},
    ],
)
def test_paxa_engine_download_rejects_unsafe_archive_paths(make_app, monkeypatch, zip_kwargs):
    zip_bytes = _make_zip_bytes(**zip_kwargs)
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://staging.example.test/paxa.zip")
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SHA256", _sha256_bytes(zip_bytes))
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(zip_bytes),
    )

    _, runtime, client = make_app()
    assert client.post("/api/engines/paxa/download").status_code == 200

    final = _wait_for_status(client, "/api/engines/download-status", "paxa")
    assert final["status"] == "failed"
    assert runtime.installed_engine_runtime("paxa") is None
    parent = os.path.dirname(engines_mod.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa"))
    assert _list_leftovers(parent) == []
    assert not os.path.exists(os.path.join(runtime.GPU_RUNTIME_FOLDER, "evil.exe"))


def test_paxa_engine_download_missing_executable_and_probe_failure(make_app, monkeypatch):
    # 1. Missing executable
    no_exe_zip = _make_zip_bytes({"readme.txt": "no exe here"})
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://staging.example.test/no-exe.zip")
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SHA256", _sha256_bytes(no_exe_zip))
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(no_exe_zip),
    )

    _, runtime, client = make_app()
    assert client.post("/api/engines/paxa/download").status_code == 200
    final = _wait_for_status(client, "/api/engines/download-status", "paxa")
    assert final["status"] == "failed"
    assert "freesrt-paxa.exe" in final["error"]
    parent = os.path.dirname(engines_mod.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa"))
    assert _list_leftovers(parent) == []

    # 2. Probe failure
    bad_probe_zip = _make_zip_bytes({"freesrt-paxa.exe": b"MZ-broken"})
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SHA256", _sha256_bytes(bad_probe_zip))
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(bad_probe_zip),
    )
    monkeypatch.setattr(
        installers_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"missing dll"),
    )

    assert client.post("/api/engines/paxa/download").status_code == 200
    final2 = _wait_for_status(client, "/api/engines/download-status", "paxa")
    assert final2["status"] == "failed"
    assert "missing dll" in final2["error"]
    assert runtime.installed_engine_runtime("paxa") is None
    assert _list_leftovers(parent) == []


def test_paxa_engine_download_cancellation_cleans_up(make_app, monkeypatch):
    zip_bytes = _make_zip_bytes({"freesrt-paxa.exe": b"A" * 4096})
    first_chunk = threading.Event()
    gate = threading.Event()

    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://staging.example.test/paxa.zip")
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_SHA256", _sha256_bytes(zip_bytes))
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: _FakeStreamResponse(
            zip_bytes, chunk_size=128, on_first_chunk=first_chunk, gate=gate,
        ),
    )

    _, runtime, client = make_app()
    assert client.post("/api/engines/paxa/download").status_code == 200
    assert first_chunk.wait(timeout=3)

    cancel_resp = client.post("/api/engines/paxa/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.get_json()["status"] == "cancelling"

    final = _wait_for_status(client, "/api/engines/download-status", "paxa")
    assert final["status"] == "cancelled"
    assert runtime.installed_engine_runtime("paxa") is None
    parent = os.path.dirname(engines_mod.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa"))
    assert _list_leftovers(parent) == []


# ---------------------------------------------------------------------------
# 3. Archive model installer: happy path, failures, cancellation
# ---------------------------------------------------------------------------

def test_archive_model_download_happy_path_and_env_override(make_app, monkeypatch):
    model_zip = _make_zip_bytes({
        "model.int8.safetensors": b"weights-data",
        "config.json": json.dumps({"vocab_size": 100}),
        "LICENSE": "CC BY-SA 4.0",
    })
    expected_sha = _sha256_bytes(model_zip)
    custom_url = "https://staging.example.test/paxa-poopeyasr-50m-int8.zip"

    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", custom_url)
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", expected_sha)

    requested_urls = []
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: (requested_urls.append(url) or _FakeStreamResponse(model_zip)),
    )

    _, runtime, client = make_app()

    models_before = client.get("/api/models").get_json()
    paxa_before = next(m for m in models_before if m["filename"] == "paxa-poopeyasr-50m-int8")
    assert paxa_before["url"] == custom_url
    assert paxa_before["sha256"] == expected_sha
    assert paxa_before["status"] == "not_downloaded"

    start = client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"})
    assert start.status_code == 200
    assert start.get_json()["status"] == "downloading"

    final = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final["status"] == "completed"
    assert final["progress"] == 100
    assert requested_urls == [custom_url]

    models_after = client.get("/api/models").get_json()
    paxa_after = next(m for m in models_after if m["filename"] == "paxa-poopeyasr-50m-int8")
    assert paxa_after["status"] == "downloaded"
    assert paxa_after["progress"] == 100

    model_dir = Path(runtime.MODEL_FOLDER) / "paxa-poopeyasr-50m-int8"
    assert (model_dir / "model.int8.safetensors").read_bytes() == b"weights-data"
    assert (model_dir / "config.json").is_file()
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


def test_archive_model_download_failures_and_cleanup(make_app, monkeypatch):
    _, runtime, client = make_app()

    # 1. SHA-256 mismatch
    valid_zip = _make_zip_bytes({
        "model.int8.safetensors": b"weights",
        "config.json": "{}",
    })
    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", "https://staging.example.test/model.zip")
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", "f" * 64)
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(valid_zip),
    )

    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    final = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final["status"] == "failed"
    assert not runtime.has_model("paxa-poopeyasr-50m-int8")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []

    # 2. Path traversal
    traversal_zip = _make_zip_bytes({
        "../escaped.txt": "nope",
        "model.int8.safetensors": b"weights",
        "config.json": "{}",
    })
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", _sha256_bytes(traversal_zip))
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(traversal_zip),
    )

    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    final2 = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final2["status"] == "failed"
    assert not runtime.has_model("paxa-poopeyasr-50m-int8")
    assert not os.path.exists(os.path.join(os.path.dirname(runtime.MODEL_FOLDER), "escaped.txt"))
    assert _list_leftovers(runtime.MODEL_FOLDER) == []

    # 3. Missing required_files (no config.json)
    incomplete_zip = _make_zip_bytes({"model.int8.safetensors": b"weights"})
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", _sha256_bytes(incomplete_zip))
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(incomplete_zip),
    )

    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    final3 = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final3["status"] == "failed"
    assert "config.json" in final3["error"]
    assert not runtime.has_model("paxa-poopeyasr-50m-int8")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


def test_archive_model_download_cancellation_cleans_up(make_app, monkeypatch):
    model_zip = _make_zip_bytes({
        "model.int8.safetensors": b"B" * 4096,
        "config.json": "{}",
    })
    first_chunk = threading.Event()
    gate = threading.Event()

    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", "https://staging.example.test/model.zip")
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", _sha256_bytes(model_zip))
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: _FakeStreamResponse(
            model_zip, chunk_size=128, on_first_chunk=first_chunk, gate=gate,
        ),
    )

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    assert first_chunk.wait(timeout=3)

    cancel = client.post("/api/models/paxa-poopeyasr-50m-int8/cancel")
    assert cancel.status_code == 200
    assert cancel.get_json()["status"] == "cancelling"

    final = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final["status"] == "cancelled"
    assert not runtime.has_model("paxa-poopeyasr-50m-int8")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


# ---------------------------------------------------------------------------
# 4. Preferences engine validation & persistence
# ---------------------------------------------------------------------------

def test_preferences_engine_default_post_put_and_validation(make_app):
    _, runtime, client = make_app()

    # Missing file defaults to whisper
    initial = client.get("/api/preferences")
    assert initial.status_code == 200
    assert initial.get_json()["engine"] == "whisper"

    # Legacy file without engine defaults to whisper
    os.makedirs(os.path.dirname(runtime._preferences_path), exist_ok=True)
    with open(runtime._preferences_path, "w", encoding="utf-8") as fh:
        json.dump({"theme": "dark"}, fh)
    legacy = client.get("/api/preferences").get_json()
    assert legacy == {"theme": "dark", "engine": "whisper"}

    # POST persists paxa
    post_resp = client.post("/api/preferences", json={"engine": "paxa"})
    assert post_resp.status_code == 200
    assert post_resp.get_json()["engine"] == "paxa"
    assert client.get("/api/preferences").get_json()["engine"] == "paxa"

    # PUT preserves engine when omitted and updates when provided
    put_theme = client.put("/api/preferences", json={"theme": "light"})
    assert put_theme.status_code == 200
    assert put_theme.get_json()["engine"] == "paxa"
    assert put_theme.get_json()["theme"] == "light"

    put_whisper = client.put("/api/preferences", json={"engine": "whisper"})
    assert put_whisper.status_code == 200
    assert put_whisper.get_json()["engine"] == "whisper"

    # Invalid engine rejected with 400 and does not overwrite persisted value
    bad = client.post("/api/preferences", json={"engine": "nonexistent"})
    assert bad.status_code == 400
    assert client.get("/api/preferences").get_json()["engine"] == "whisper"


def test_archive_model_failure_preserves_prior_state_and_delete_works(make_app, monkeypatch):
    _, runtime, client = make_app()
    model_dir = Path(runtime.MODEL_FOLDER) / "paxa-poopeyasr-50m-int8"
    model_dir.mkdir(parents=True, exist_ok=True)
    sentinel = model_dir / "sentinel.txt"
    sentinel.write_text("keep-me", encoding="utf-8")

    # Incomplete model dir is not ready yet, so download starts; bad SHA must leave sentinel intact.
    bad_zip = _make_zip_bytes({"model.int8.safetensors": b"new", "config.json": "{}"})
    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", "https://staging.example.test/model.zip")
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", "0" * 64)
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(bad_zip),
    )

    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    final = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final["status"] == "failed"
    assert sentinel.read_text(encoding="utf-8") == "keep-me"
    assert _list_leftovers(runtime.MODEL_FOLDER) == []

    # Valid download replaces directory cleanly, and DELETE /api/models/<filename> removes it.
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", _sha256_bytes(bad_zip))
    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    done = _wait_for_status(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert done["status"] == "completed"
    assert not sentinel.exists()
    assert (model_dir / "model.int8.safetensors").read_bytes() == b"new"

    summary = client.get("/api/storage/summary").get_json()
    assert any(m["filename"] == "paxa-poopeyasr-50m-int8" for m in summary["models"])

    deleted = client.delete("/api/models/paxa-poopeyasr-50m-int8")
    assert deleted.status_code == 200
    assert deleted.get_json()["deleted"] is True
    assert not model_dir.exists()
    assert client.get("/api/preferences").get_json()["engine"] == "whisper"
