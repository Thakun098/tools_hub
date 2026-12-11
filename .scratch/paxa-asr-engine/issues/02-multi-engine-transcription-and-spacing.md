# 02: Multi-engine transcription & Thai-Latin spacing (backend)

**What to build:** Dual-engine backend support in FreeSRT (`whisper` and `paxa`) so transcription jobs dispatch by the selected model's engine, execute the Paxa ASR sidecar on CPU with per-job UTF-8 glossary boosting, map `PROGRESS` lines into the `15..95%` band and Tools Hub task registry, insert spaces at Thai-Latin boundaries without silently rewriting words or casing, preserve the unedited `.original.srt` snapshot, and maintain all cancellation, process-tree termination, and cleanup invariants.

**Blocked by:** 01: Paxa ASR sidecar CLI & release build scripts

**Status:** resolved

- [x] Model catalog tags existing Whisper models with `engine: "whisper"` and adds `paxa-poopeyasr-50m-int8` with `engine: "paxa"`, directory-based readiness checks (`required_files`), and Paxa Labs CC BY-SA 4.0 attribution metadata.
- [x] Engine registry resolves the installed Paxa sidecar executable (supporting an environment-variable executable override for local dev/testing).
- [x] `POST /api/transcribe` resolves `engine` from the selected model; for `paxa`, it verifies both model and sidecar runtime readiness before launch (returning distinct preflight error codes if missing) and forces CPU compute mode and Thai-English language mode.
- [x] Paxa transcription writes deduplicated non-empty glossary `to` terms to a per-job temporary UTF-8 boost file, streams sidecar `PROGRESS` lines into `15..95%` job progress + Tools Hub updates, and always removes the temporary boost file on exit.
- [x] Deterministic Thai-Latin boundary spacing inserts a single space between adjacent Thai characters and ASCII alphanumerics for Paxa output only, without changing capitalization, punctuation, or spoken words, before subtitle segmentation and atomic `.original.srt`/`.srt` publication.
- [x] Flask HTTP and unit tests cover Paxa transcription happy path, Thai-Latin spacing edge cases, glossary boost extraction, cancellation (before start, mid-run, near completion, idempotent repeat cancel), temporary file cleanup, and absence of `_`-prefixed internal keys in API JSON.

## Comments

- Implemented dual-engine backend support (`whisper` + `paxa`) in `plugins/free_srt/freesrt/engines.py`, `model_catalog.py`, `glossary.py`, `subtitles.py`, `runtime.py`, `runtime_ops.py`, `routes/transcription.py`, and `workers.py`.
- Added 28 backend tests in `plugins/free_srt/tests/test_paxa_transcription.py`.
- Verified with `pytest plugins/free_srt/tests plugins/free_srt/scratch/test_paxa_sidecar_cli.py -v` (59 passed) and `py_compile` (0 errors).
