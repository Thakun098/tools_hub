"""Tests for ADR-0002 fail-closed Artifact integrity and bounded ZIP extraction."""

import hashlib
import io
import os
from pathlib import Path
import subprocess
import time
import zipfile

import pytest

from toolshub_free_srt import compute as compute_mod
from toolshub_free_srt import engines as engines_mod
from toolshub_free_srt import installers as installers_mod
from toolshub_free_srt import model_catalog as catalog_mod
from toolshub_free_srt import runtime_policy as policy_mod


EXPECTED_WHISPER_SHA256 = {
    "ggml-base.bin": "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
    "ggml-small.bin": "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
    "ggml-medium.bin": "6c14d5adee5f86394037b4e4e8b59f1673b6cee10e3cf0b11bbdbee79c156208",
    "ggml-large-v3-turbo.bin": "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69",
    "ggml-large-v3.bin": "64d182b440b98d5203c4f9bd541544d84c605196c4f7b845dfa11fb23594d1e2",
}


class _FakeStreamResponse:
    def __init__(self, payload):
        self._payload = payload
        self.headers = {"content-length": str(len(payload))}
        self.closed = False

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=1024 * 1024):
        for idx in range(0, len(self._payload), chunk_size):
            if self.closed:
                break
            yield self._payload[idx:idx + chunk_size]

    def close(self):
        self.closed = True


def _make_zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            payload = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, payload)
    return buf.getvalue()


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _wait_terminal(client, endpoint, key, timeout=5.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        resp = client.get(endpoint)
        assert resp.status_code == 200
        last = resp.get_json().get(key)
        if last and last.get("status") in ("completed", "failed", "cancelled"):
            return last
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {key} on {endpoint}; last={last}")


def _list_leftovers(folder):
    if not os.path.isdir(folder):
        return []
    return [
        name for name in os.listdir(folder)
        if name.endswith(".tmp.zip") or name.endswith(".tmp") or name.startswith(".")
    ]


# ---------------------------------------------------------------------------
# 1. Pinned Whisper SHA-256 digests in catalog
# ---------------------------------------------------------------------------

def test_all_five_whisper_models_have_pinned_sha256():
    whisper_models = {
        filename: info
        for filename, info in catalog_mod.MODELS_INFO.items()
        if info.get("engine") == "whisper"
    }
    assert set(whisper_models) == set(EXPECTED_WHISPER_SHA256)
    for filename, expected in EXPECTED_WHISPER_SHA256.items():
        pinned = whisper_models[filename].get("sha256")
        assert isinstance(pinned, str) and len(pinned) == 64
        assert pinned == expected
        assert catalog_mod.model_download_info(filename)["sha256"] == expected


# ---------------------------------------------------------------------------
# 2. Fail closed on missing/empty SHA-256 across engine, GPU, and models
# ---------------------------------------------------------------------------

def test_paxa_engine_fails_closed_when_sha256_missing(make_app, monkeypatch):
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://example.test/paxa.zip")
    monkeypatch.delenv("FREESRT_PAXA_RUNTIME_SHA256", raising=False)
    monkeypatch.delenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", raising=False)

    called = []

    def fail_if_called(*args, **kwargs):
        called.append(args)
        raise RuntimeError("unexpected call")

    monkeypatch.setattr(installers_mod.requests, "get", fail_if_called)
    monkeypatch.setattr(installers_mod.subprocess, "run", fail_if_called)

    _, runtime, client = make_app()
    assert client.post("/api/engines/paxa/download").status_code == 200
    final = _wait_terminal(client, "/api/engines/download-status", "paxa")
    assert final["status"] == "failed"
    assert called == []
    assert "sha-256" in final["error"].lower() or "checksum" in final["error"].lower()
    assert runtime.installed_engine_runtime("paxa") is None
    parent = os.path.dirname(engines_mod.engine_runtime_root(runtime.GPU_RUNTIME_FOLDER, "paxa"))
    assert _list_leftovers(parent) == []


def test_gpu_runtime_fails_closed_when_sha256_missing(make_app, monkeypatch):
    monkeypatch.delenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", raising=False)
    monkeypatch.setitem(
        compute_mod.GPU_BACKENDS_INFO,
        "cuda",
        {**compute_mod.GPU_BACKENDS_INFO["cuda"], "url": "https://example.test/cuda.zip", "sha256": ""},
    )

    called = []

    def fail_if_called(*args, **kwargs):
        called.append(args)
        raise RuntimeError("unexpected call")

    monkeypatch.setattr(installers_mod.requests, "get", fail_if_called)
    monkeypatch.setattr(installers_mod, "extract_runtime_archive", fail_if_called)

    _, runtime, client = make_app()
    assert client.post("/api/compute/backends/cuda/download").status_code == 200
    final = _wait_terminal(client, "/api/compute/backends/download-status", "cuda")
    assert final["status"] == "failed"
    assert called == []
    assert "sha-256" in final["error"].lower() or "checksum" in final["error"].lower()
    assert runtime.installed_gpu_runtime("cuda") is None


def test_archive_model_fails_closed_when_sha256_missing(make_app, monkeypatch):
    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", "https://example.test/paxa-model.zip")
    monkeypatch.delenv("FREESRT_PAXA_MODEL_SHA256", raising=False)
    monkeypatch.delenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", raising=False)

    called = []

    def fail_if_called(*args, **kwargs):
        called.append(args)
        raise RuntimeError("unexpected call")

    monkeypatch.setattr(installers_mod.requests, "get", fail_if_called)
    monkeypatch.setattr(installers_mod, "_extract_zip_safely", fail_if_called)

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    final = _wait_terminal(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final["status"] == "failed"
    assert called == []
    assert "sha-256" in final["error"].lower() or "checksum" in final["error"].lower()
    assert not runtime.has_model("paxa-poopeyasr-50m-int8")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


def test_single_file_model_fails_closed_when_sha256_missing(make_app, monkeypatch):
    monkeypatch.delenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", raising=False)
    monkeypatch.setitem(
        catalog_mod.MODELS_INFO,
        "ggml-base.bin",
        {**catalog_mod.MODELS_INFO["ggml-base.bin"], "sha256": ""},
    )

    called = []

    def fail_if_called(*args, **kwargs):
        called.append(args)
        raise RuntimeError("unexpected call")

    monkeypatch.setattr(installers_mod.requests, "get", fail_if_called)

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "ggml-base.bin"}).status_code == 200
    final = _wait_terminal(client, "/api/models/download-status", "ggml-base.bin")
    assert final["status"] == "failed"
    assert called == []
    assert "sha-256" in final["error"].lower() or "checksum" in final["error"].lower()
    assert not runtime.has_model("ggml-base.bin")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


# ---------------------------------------------------------------------------
# 3. Single-file Whisper digest verification & mismatch cleanup
# ---------------------------------------------------------------------------

def test_whisper_model_sha256_mismatch_rejects_and_cleans_up(make_app, monkeypatch):
    monkeypatch.delenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", raising=False)
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: _FakeStreamResponse(b"corrupted-whisper-weights"),
    )

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "ggml-base.bin"}).status_code == 200
    final = _wait_terminal(client, "/api/models/download-status", "ggml-base.bin")
    assert final["status"] == "failed"
    assert "checksum" in final["error"].lower() or "sha-256" in final["error"].lower()
    assert not runtime.has_model("ggml-base.bin")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


def test_whisper_model_sha256_match_installs_cleanly(make_app, monkeypatch):
    payload = b"verified-whisper-weights"
    monkeypatch.setitem(
        catalog_mod.MODELS_INFO,
        "ggml-base.bin",
        {**catalog_mod.MODELS_INFO["ggml-base.bin"], "sha256": _sha256(payload)},
    )
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: _FakeStreamResponse(payload),
    )

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "ggml-base.bin"}).status_code == 200
    final = _wait_terminal(client, "/api/models/download-status", "ggml-base.bin")
    assert final["status"] == "completed"
    assert Path(runtime.MODEL_FOLDER, "ggml-base.bin").read_bytes() == payload
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


def test_gpu_runtime_sha256_mismatch_rejects_before_extract_and_cleans_up(make_app, monkeypatch):
    zip_bytes = _make_zip_bytes({"whisper-cli.exe": b"exe", "ggml-cuda.dll": b"dll"})
    monkeypatch.setitem(
        compute_mod.GPU_BACKENDS_INFO,
        "cuda",
        {**compute_mod.GPU_BACKENDS_INFO["cuda"], "url": "https://example.test/cuda.zip", "sha256": "0" * 64},
    )
    monkeypatch.setattr(
        installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(zip_bytes),
    )

    def fail_extract(*args, **kwargs):
        raise AssertionError("Extractor must not run on SHA-256 mismatch")

    monkeypatch.setattr(installers_mod, "extract_runtime_archive", fail_extract)

    _, runtime, client = make_app()
    assert client.post("/api/compute/backends/cuda/download").status_code == 200
    final = _wait_terminal(client, "/api/compute/backends/download-status", "cuda")
    assert final["status"] == "failed"
    assert runtime.installed_gpu_runtime("cuda") is None
    assert _list_leftovers(os.path.join(runtime.GPU_RUNTIME_FOLDER, "cuda")) == []


# ---------------------------------------------------------------------------
# 4. Explicit dev-only opt-out (FREESRT_ALLOW_UNVERIFIED_DOWNLOADS=1)
# ---------------------------------------------------------------------------

def test_dev_opt_out_allows_unpinned_downloads_only_when_equal_to_1(make_app, monkeypatch):
    # Non-"1" value must NOT opt out
    monkeypatch.setenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", "0")
    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", "https://example.test/model.zip")
    monkeypatch.delenv("FREESRT_PAXA_MODEL_SHA256", raising=False)
    blocked_calls = []
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: blocked_calls.append(url),
    )

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    blocked = _wait_terminal(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert blocked["status"] == "failed"
    assert blocked_calls == []

    # With FREESRT_ALLOW_UNVERIFIED_DOWNLOADS=1: engine, GPU, archive model, single model all succeed when unpinned
    monkeypatch.setenv("FREESRT_ALLOW_UNVERIFIED_DOWNLOADS", "1")

    # Archive model
    model_zip = _make_zip_bytes({"model.int8.safetensors": b"w", "config.json": "{}"})
    monkeypatch.setattr(installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(model_zip))
    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    assert _wait_terminal(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")["status"] == "completed"

    # Engine runtime
    engine_zip = _make_zip_bytes({"freesrt-paxa.exe": b"MZ"})
    monkeypatch.setenv("FREESRT_PAXA_RUNTIME_URL", "https://example.test/paxa.zip")
    monkeypatch.delenv("FREESRT_PAXA_RUNTIME_SHA256", raising=False)
    monkeypatch.setattr(installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(engine_zip))
    monkeypatch.setattr(
        installers_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=b"ok", stderr=b""),
    )
    assert client.post("/api/engines/paxa/download").status_code == 200
    assert _wait_terminal(client, "/api/engines/download-status", "paxa")["status"] == "completed"

    # GPU runtime
    gpu_zip = _make_zip_bytes({"whisper-cli.exe": b"MZ", "ggml-cuda.dll": b"dll"})
    monkeypatch.setitem(
        compute_mod.GPU_BACKENDS_INFO,
        "cuda",
        {**compute_mod.GPU_BACKENDS_INFO["cuda"], "url": "https://example.test/cuda.zip", "sha256": ""},
    )
    monkeypatch.setattr(installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(gpu_zip))
    assert client.post("/api/compute/backends/cuda/download").status_code == 200
    assert _wait_terminal(client, "/api/compute/backends/download-status", "cuda")["status"] == "completed"

    # Single-file model with pinned hash STILL rejects mismatch even when opt-out is 1!
    monkeypatch.setattr(
        installers_mod.requests,
        "get",
        lambda url, **kw: _FakeStreamResponse(b"wrong-bytes-for-pinned-model"),
    )
    assert client.post("/api/models/download", json={"filename": "ggml-base.bin"}).status_code == 200
    mismatch = _wait_terminal(client, "/api/models/download-status", "ggml-base.bin")
    assert mismatch["status"] == "failed"
    assert not runtime.has_model("ggml-base.bin")


# ---------------------------------------------------------------------------
# 5. Bounded ZIP extraction: entry count & unpacked byte limits
# ---------------------------------------------------------------------------

def test_safe_zip_extractor_rejects_excess_entries(make_app, monkeypatch):
    monkeypatch.setattr(installers_mod, "MAX_ENTRIES", 3)
    entries = {f"file-{i}.txt": b"hi" for i in range(4)}
    zip_bytes = _make_zip_bytes(entries)
    monkeypatch.setenv("FREESRT_PAXA_MODEL_URL", "https://example.test/many.zip")
    monkeypatch.setenv("FREESRT_PAXA_MODEL_SHA256", _sha256(zip_bytes))
    monkeypatch.setattr(installers_mod.requests, "get", lambda url, **kw: _FakeStreamResponse(zip_bytes))

    _, runtime, client = make_app()
    assert client.post("/api/models/download", json={"filename": "paxa-poopeyasr-50m-int8"}).status_code == 200
    final = _wait_terminal(client, "/api/models/download-status", "paxa-poopeyasr-50m-int8")
    assert final["status"] == "failed"
    assert not runtime.has_model("paxa-poopeyasr-50m-int8")
    assert _list_leftovers(runtime.MODEL_FOLDER) == []


def test_safe_zip_extractor_rejects_oversized_unpacked_bytes_while_streaming(tmp_path, monkeypatch):
    monkeypatch.setattr(installers_mod, "MAX_UNPACKED_BYTES", 512)
    monkeypatch.setattr(policy_mod, "EXTRACT_CHUNK_BYTES", 128)
    zip_bytes = _make_zip_bytes({
        "model.int8.safetensors": b"A" * 400,
        "config.json": b"B" * 400,
    })
    archive_path = tmp_path / "bomb.zip"
    archive_path.write_bytes(zip_bytes)
    dest = tmp_path / "out"

    with pytest.raises(policy_mod.RuntimePolicyError):
        installers_mod._extract_zip_safely(str(archive_path), str(dest))


def test_safe_zip_extractor_stops_streaming_zip_bomb_with_spoofed_header_size(tmp_path, monkeypatch):
    monkeypatch.setattr(installers_mod, "MAX_UNPACKED_BYTES", 512)
    monkeypatch.setattr(policy_mod, "EXTRACT_CHUNK_BYTES", 128)
    # Bypass header-based pre-check to exercise the streaming decompressed-byte guard directly.
    monkeypatch.setattr(installers_mod, "validate_archive_limits", lambda *args, **kwargs: None)
    zip_bytes = _make_zip_bytes({"payload.bin": b"Z" * 2048})
    archive_path = tmp_path / "spoofed_bomb.zip"
    archive_path.write_bytes(zip_bytes)
    dest = tmp_path / "out_spoofed"

    with pytest.raises(policy_mod.RuntimePolicyError):
        installers_mod._extract_zip_safely(str(archive_path), str(dest))

    # Streaming aborted as soon as total_written exceeded 512 bytes (max 512 written before raise)
    assert (dest / "payload.bin").stat().st_size <= 512


def test_runtime_archive_extractor_enforces_entry_and_byte_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(policy_mod, "MAX_ENTRIES", 2)
    many_zip = tmp_path / "many.zip"
    many_zip.write_bytes(_make_zip_bytes({
        "whisper-cli.exe": b"1",
        "ggml-cuda.dll": b"2",
        "ggml.dll": b"3",
    }))
    with pytest.raises(policy_mod.RuntimePolicyError):
        policy_mod.extract_runtime_archive(many_zip, "cuda", tmp_path / "stage1")

    monkeypatch.setattr(policy_mod, "MAX_ENTRIES", 20_000)
    monkeypatch.setattr(policy_mod, "MAX_UNPACKED_BYTES", 512)
    big_zip = tmp_path / "big.zip"
    big_zip.write_bytes(_make_zip_bytes({
        "whisper-cli.exe": b"X" * 300,
        "ggml-cuda.dll": b"Y" * 300,
    }))
    with pytest.raises(policy_mod.RuntimePolicyError):
        policy_mod.extract_runtime_archive(big_zip, "cuda", tmp_path / "stage2")
