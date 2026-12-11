# 03: One-click Paxa runtime & int8 model archive installers

**What to build:** End-to-end download, verification, cancellation, and preference persistence for the optional Paxa ASR sidecar runtime and archive-backed `paxa-poopeyasr-50m-int8` model bundle, allowing FreeSRT users to install both with one click from the hosted FreeSRT runtimes release repository without a Hugging Face account.

**Blocked by:** 02: Multi-engine transcription & Thai-Latin spacing (backend)

**Status:** resolved

- [x] Engine management endpoints (`GET /api/engines`, `POST /api/engines/<engine>/download`, `POST /api/engines/<engine>/cancel`, `GET /api/engines/download-status`) expose installation status, download progress, and attribution metadata for `whisper` and `paxa`.
- [x] Engine runtime installer streams the sidecar ZIP, verifies SHA-256, rejects unsafe/traversal archive paths, extracts into a staging directory, probes the executable (`--help`), and swaps atomically into the versioned runtime directory via job commit.
- [x] Model download worker supports archive-backed models (`archive: true`): streams ZIP, verifies SHA-256 when configured, safely extracts into staging, verifies all `required_files`, and swaps atomically into the model directory.
- [x] Cancelling or failing either download cleans up temporary `.tmp.zip` and staging directories cleanly and leaves prior state intact.
- [x] Environment variable overrides allow pointing runtime and model downloads at local or staging URLs/SHA-256 hashes during testing.
- [x] `POST /api/preferences` validates and persists `engine` (`whisper` or `paxa`), defaulting to `whisper` when absent so existing preference files remain compatible.
- [x] Flask HTTP tests verify engine and archive-model downloads, SHA-256 mismatch rejection, path-traversal rejection, cancellation cleanup, and `engine` preference round-trips.

## Comments

- Implemented in `plugins/free_srt/freesrt/` (`jobs.py`, `engines.py`, `model_catalog.py`, `installers.py`, `runtime_policy.py`, `runtime.py`, `settings.py`, `routes/transcription.py`, `routes/editor.py`) with 16 Flask HTTP test cases in `plugins/free_srt/tests/test_paxa_installers.py`.
- Verified: `plugins\free_srt\venv\Scripts\python.exe -m pytest plugins/free_srt/tests/ -q` (63 passed).
