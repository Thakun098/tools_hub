# Spec: Paxa ASR Multi-Engine Support in FreeSRT

Status: ready-for-agent

## Problem Statement

FreeSRT currently relies exclusively on `whisper.cpp` for local speech-to-text transcription. For Thai and Thai-English code-switching recordings on CPU-only machines, Whisper's accurate models (`Large v3 Turbo`, `Large v3`) are very slow (over 11 minutes to transcribe a 2-minute clip on CPU in local benchmarks) and require 1.6–3.1 GB of disk space and significant RAM. Smaller Whisper models are faster but frequently misrecognize Thai words and stretch timestamps across silence. Users without a supported GPU lack a fast, lightweight, high-accuracy offline option for Thai-English transcription, and FreeSRT's single-engine architecture has no clean way to host additional STT runtimes or model families in the future.

## Solution

Introduce a multi-engine architecture inside FreeSRT that separates transcription models by runtime engine, starting with two engines: **Whisper** (`whisper`, powered by `whisper.cpp`) and **Paxa ASR** (`paxa`, powered by Paxa Labs' `paxa-poopeyasr-50m` `int8` model).

Users see a segmented **Engine toggle** (`Whisper` vs `Paxa ASR`) above the model selector. Selecting `Paxa ASR` provides a fast, CPU-only Thai-English transcription path (~57 MB `int8` model weights, ~44x faster than Whisper `Large v3 Turbo` on CPU in local testing, with tighter speech boundaries and stronger Thai accuracy). Both the Paxa ASR CPU sidecar runtime and the CC BY-SA 4.0 `int8` model bundle are delivered as optional, SHA-256-verified one-click downloads hosted on the FreeSRT runtimes repository—keeping the base portable Windows ZIP lean and eliminating any Hugging Face account or token requirement for end users. Existing FreeSRT workflows—FFmpeg 16 kHz WAV conversion, personal glossary boosting, subtitle segmentation, `.original.srt` preservation, live progress, cancellation, editor recovery, and video burn-in—continue to work seamlessly across both engines.

## User Stories

1. As a FreeSRT user, I want to switch between `Whisper` and `Paxa ASR` using a clear Engine toggle above the model selector, so that I can choose the best engine for my audio and hardware.
2. As a Thai-English content creator on a CPU-only computer, I want to transcribe Thai-English recordings using `Paxa ASR` (`Paxa PoopeyASR-50M`), so that I get accurate Thai subtitles and tight timestamps many times faster than real-time without needing a GPU.
3. As a non-technical user, I want plain Thai and English labels on the Engine toggle (`Whisper` for multi-language CPU/GPU, `Paxa ASR` for fast CPU Thai-English), so that I immediately understand which engine fits my clip without decoding technical jargon.
4. As a portable Windows user, I want the base FreeSRT ZIP to stay small without bundling CPU PyTorch, so that initial download and startup remain fast if I only use `Whisper`.
5. As a user selecting `Paxa ASR` for the first time, I want a clear inline prompt to download the optional Paxa ASR CPU runtime with a progress bar and cancel button, so that setup works with one click just like optional GPU runtimes.
6. As a user downloading the Paxa ASR runtime, I want the download to verify SHA-256 integrity and extract safely before activation, so that corrupted or interrupted downloads never leave a broken runtime behind.
7. As a user downloading the `Paxa PoopeyASR-50M (int8)` model, I want a one-click download from FreeSRT's hosted mirror without creating a Hugging Face account or pasting access tokens, so that onboarding is frictionless.
8. As a user who cancels a Paxa ASR runtime or model download mid-way, I want cancellation to stop immediately and remove all temporary archive and staging files, so that my disk stays clean and I can retry later.
9. As a user who already has `Whisper` models downloaded, I want switching to `Whisper` to show only Whisper models and preserve all existing CPU, CUDA, and Vulkan behavior, so that nothing in my current workflow regresses.
10. As a user with `Paxa ASR` selected, I want the language selector to clearly indicate automatic Thai-English mode and GPU controls/banners to stay out of the way, so that I am not confused by Whisper-only options that do not apply to `Paxa ASR`.
11. As a user who returns to FreeSRT in a later session, I want my last selected engine (`Whisper` or `Paxa ASR`) to be remembered in persisted preferences, so that I do not have to re-select it every launch.
12. As a user transcribing a 2-to-3-hour Thai-English recording with `Paxa ASR`, I want smooth live percentage progress and ETA updates in both FreeSRT and the Tools Hub task bar, so that I know the job is actively progressing and roughly when it will finish.
13. As a user transcribing a long recording with `Paxa ASR`, I want to cancel the job before process start, mid-transcription, or near completion, so that the sidecar process tree terminates immediately and all temporary WAV, boost, and partial SRT files are removed.
14. As a user who clicks Cancel more than once or after a `Paxa ASR` job has already finished, I want cancellation to remain safe and never corrupt a terminal job state, so that completed work is never overwritten or lost.
15. As a user with domain-specific English or Thai terms in my personal glossary (such as `AppSheet`, `Google`, `web browser`), I want FreeSRT to pass my glossary `to` terms to `Paxa ASR` word boosting via a UTF-8 file, so that domain terms are recognized accurately without Windows command-line length or code-page corruption.
16. As a user reviewing `Paxa ASR` Thai-English subtitles, I want automatic spacing inserted at Thai-Latin boundaries (for example, `ของappsheet` becoming `ของ appsheet`), so that mixed-language captions are immediately readable.
17. As a user who relies on FreeSRT's editorial integrity, I want `Paxa ASR` post-processing to never silently rewrite spoken words or force-capitalize text, and to still preserve the unedited baseline as the original SRT snapshot, so that I remain in full control of edits and glossary replacements in the Editor.
18. As a user who finishes a `Paxa ASR` transcription, I want the generated subtitles to pass through FreeSRT's existing subtitle segmentation, quality checks, Editor, crash-recovery backup, export (`.srt`/`.txt`), and MP4 burn-in render pipeline identically to Whisper output, so that downstream editing works without surprises.
19. As a user who attempts to start a `Paxa ASR` transcription when either the sidecar runtime or the model is missing, I want a clear, actionable error before the job starts rather than a cryptic crash, so that I know exactly what to install.
20. As a maintainer distributing `Paxa PoopeyASR-50M` weights, I want required CC BY-SA 4.0 and Apache 2.0 attribution (`Paxa PoopeyASR by Paxa Labs` plus the Hugging Face source link and license/notice files) included in the model bundle, application notices, and model card UI, so that distribution stays legally compliant.
21. As a developer building or testing `Paxa ASR` locally before uploading release artifacts, I want environment variable overrides for the sidecar executable path, runtime archive URL/SHA-256, and model archive URL/SHA-256, so that I can test the full pipeline offline or against a local HTTP server.
22. As a maintainer planning future STT engines (such as Sherpa-ONNX or Parakeet), I want the engine registry, installer, worker dispatch, and UI toggle to be driven by an explicit `engine` identifier, so that future engines plug into the same contract without another architectural refactor.

## Implementation Decisions

### Engine Abstraction & Naming
- Introduce an explicit `engine` identifier across the model catalog, preferences, APIs, and job dispatch, with initial values `"whisper"` (UI label: `Whisper`, hint: multi-language CPU/GPU) and `"paxa"` (UI label: `Paxa ASR`, hint: fast CPU Thai-English).
- Update FreeSRT's architectural invariants to document dual-engine (`whisper` and `paxa`) support while keeping all existing cancellation, cleanup, atomic-write, privacy, and lean-ZIP invariants intact.
- Keep `"whisper"` as the default engine when preferences are absent or upgraded from older versions so existing users experience zero breaking changes.

### Sidecar Runtime Architecture & Packaging
- Build a thin Python CLI wrapper around `paxa-poopeyasr` packaged via PyInstaller (`--onedir`) as an optional downloadable Windows x64 ZIP hosted on the FreeSRT runtimes release repository, verified by SHA-256 and accompanied by a runtime manifest.
- The wrapper CLI accepts explicit flags for local model directory, input 16 kHz mono PCM WAV, output SRT path, weights precision (default `int8`), device (default `cpu`), CPU thread count, optional UTF-8 boost terms file (one term per line), and boost score.
- Passing boost terms through a per-job temporary UTF-8 file avoids both Windows ANSI code-page mangling and command-line length limits for large glossaries; the worker removes this temporary file in cleanup on every exit path.
- The wrapper drives chunked/streaming inference across the WAV duration and flushes machine-readable `PROGRESS <0..100>` lines to stdout so FreeSRT maps transcription progress onto the existing `15..95%` band and computes ETA for both the FreeSRT UI and Tools Hub global task registry.
- Provide repeatable build scripts for both the PyInstaller sidecar runtime ZIP and the `paxa-poopeyasr-50m-int8` model bundle ZIP (containing `model.int8.safetensors`, `config.json`, `LICENSE`, `LICENSE-APACHE`, `NOTICE`, and `README.md`), each printing its SHA-256 checksum.

### Model Catalog & Archive Installer Extension
- Extend model catalog entries with `engine`, `archive` (boolean distinguishing single-file GGML models from directory-extracted archive models), `required_files`, optional `sha256`, and license attribution metadata.
- Extend the model download worker to handle archive-backed models atomically: stream ZIP to a temporary file, verify SHA-256 when configured, validate all archive paths against traversal before extracting into a staging directory, verify all `required_files` exist, and swap the extracted directory into the model folder inside the job commit lock.
- Add an engine runtime download worker and job registry download kind (`"engine_download"`) mirroring the existing GPU runtime installer lifecycle: stream ZIP, verify SHA-256, safe extract into the versioned engine runtime directory, probe the executable (`--help`), and commit atomically.
- Support environment variable overrides for the Paxa sidecar executable path, runtime archive URL/SHA-256/size, and model archive URL/SHA-256 to enable offline local testing prior to release publication.

### Transcription Dispatch & Thai-Latin Boundary Spacing
- Keep FFmpeg 16 kHz mono PCM WAV conversion shared at the front of the transcription worker (`0..15%`).
- Dispatch transcription based on the selected model's `engine`:
  - `"whisper"` continues through the existing `whisper.cpp` process path (CPU / CUDA / Vulkan, `--prompt`, GPU fallback).
  - `"paxa"` runs the Paxa sidecar subprocess on CPU with the per-job `--boost-file` (deduplicated non-empty glossary `to` terms), active process registration, process-tree termination on cancel, and `PROGRESS` parsing.
- For `"paxa"` output only, apply a deterministic Thai-Latin boundary spacing helper that inserts a single space between adjacent Thai Unicode characters and ASCII alphanumerics without altering casing, punctuation, existing spaces, or spoken words.
- Feed the resulting cues into the existing SRT parser, subtitle segmentation (`language="th"` for Paxa), atomic original/segmented SRT publish, and cleanup pipeline.

### HTTP API Contracts
- Add engine runtime management routes mirroring the compute backend routes:
  - `GET /api/engines` returning engine metadata, runtime installation status, active download state, and attribution details.
  - `POST /api/engines/<engine>/download` to start an asynchronous engine runtime download.
  - `POST /api/engines/<engine>/cancel` to cancel an in-flight engine runtime download.
  - `GET /api/engines/download-status` returning active engine runtime download snapshots.
- Extend `GET /api/models` responses to include each model's `engine` and attribution fields while remaining backward compatible for existing clients.
- Update `POST /api/transcribe` to resolve `engine` from the selected model; when `engine == "paxa"`, require both the model and the Paxa sidecar runtime to be installed (returning distinct preflight error codes if either is missing) and force CPU compute mode and Thai-English language mode.
- Extend `POST /api/preferences` validation to accept and persist `engine`.
- Preserve the invariant that internal job keys prefixed with `_` are never serialized into any API JSON response.

### Frontend UX & Licensing
- Place a segmented Engine toggle (`Whisper` | `Paxa ASR`) above the model/language row in the Setup view, persisting selection via preferences.
- Filter the model dropdown and Advanced Models drawer by the active engine.
- When `Paxa ASR` is selected: display an inline runtime status/download banner if the sidecar is not installed (with progress bar and cancel button), lock the language display to automatic Thai-English, hide/deactivate Whisper GPU controls and update the compute status pill to reflect `CPU • Paxa ASR`, and display the CC BY-SA 4.0 attribution (`Paxa PoopeyASR by Paxa Labs`) on the model card.
- Add Paxa Labs CC BY-SA 4.0 and Apache 2.0 notices and license texts to the plugin's third-party notices and license directory.

## Testing Decisions

- **Testing philosophy**: Test external behavior, HTTP contracts, filesystem side effects (atomic swaps and cleanup), and subprocess cancellation/progress contracts rather than private internal helpers.
- **Seam 1 — Flask HTTP API + Runtime (existing primary seam)**: Exercise `/api/engines`, `/api/models`, `/api/preferences`, and `/api/transcribe` (including status polling, cancellation before start / mid-run / near completion / idempotent repeat cancel, and file cleanup) through Flask's test client against temporary directories, stubbing only `subprocess.Popen`, `requests.get`, and media probing. Verify absence of `_`-prefixed keys in all JSON responses.
- **Seam 2 — Pure subtitle & glossary pipeline (existing seam)**: Unit-test Thai-Latin boundary spacing (Thai-English transitions, numbers, Thai combining vowels/tone marks, existing whitespace, punctuation), subtitle segmentation integration, and glossary boost term deduplication/filtering without filesystem or subprocess dependencies.
- **Seam 3 — Sidecar CLI contract (new seam)**: Invoke the Paxa sidecar wrapper CLI with a stubbed inference backend to verify UTF-8 `--boost-file` reading, `PROGRESS 0..100` stdout emission, atomic `.srt` writing, and non-zero error exit without loading PyTorch model weights in automated tests.
- **Prior art**: Follow the existing test patterns in FreeSRT's backend test suite (Flask test client fixtures, `FakePopen`, `FakeHubTasks`, temporary runtime directories, and standalone segmentation/unit test modules).

## Out of Scope

- GPU (CUDA/Vulkan) acceleration for `Paxa ASR` (CPU `int8` is already ~7.8x real-time and avoids shipping multi-GB CUDA PyTorch wheels).
- Exporting `paxa-poopeyasr-50m` to ONNX or `ggml` / `whisper.cpp`.
- Real-time microphone/live-stream transcription UI (FreeSRT remains a file-based subtitle workflow).
- Automatic English capitalization, punctuation restoration, or LLM post-editing of `Paxa ASR` transcripts.
- Shipping `fp32` or `bf16` weights for `Paxa PoopeyASR-50M` (benchmarks showed identical output to `int8`).
- Bundling `Paxa ASR` runtime or weights inside the base FreeSRT portable ZIP.
- Adding a third STT engine (such as Sherpa-ONNX or Parakeet) in this milestone; only the extensible engine seam is established now.

## Further Notes

- Local benchmark evidence on a 2-minute slice of `Appsheets.m4a` (CPU): `Paxa PoopeyASR-50M` (`int8` + `--boost`) completed in 15.28 s (56.9 MB weights) vs `whisper.cpp` `Large v3 Turbo` in 677.48 s (1.62 GB weights), with `int8` producing character-identical output to `fp32` (17.32 s).
- Because `paxalabs/paxa-poopeyasr-50m` is gated (`gated: auto`) on Hugging Face, hosting the CC BY-SA 4.0 `int8` bundle on `Thakun098/freesrt-runtimes` is required for zero-friction end-user downloads.
- Before publishing the public release, the maintainer will run the two build scripts once locally and upload the resulting ZIPs and SHA-256 hashes to `Thakun098/freesrt-runtimes`.

## Comments
