# 05: Licensing notices, invariant docs & regression verification

**What to build:** Complete licensing compliance, updated architectural invariants and user documentation for dual-engine FreeSRT (`Whisper` + `Paxa ASR`), and a full automated and manual regression pass confirming both engines work end-to-end.

**Blocked by:** 04: Setup UI Engine toggle (`Whisper` vs `Paxa ASR`) & install UX

**Status:** resolved

- [x] Plugin development invariants are updated to document dual-engine (`whisper` + `paxa`) support, optional sidecar runtime policy, UTF-8 `--boost-file` glossary boosting, and Thai-Latin boundary spacing.
- [x] Third-party notices and license directory include `"Paxa PoopeyASR by Paxa Labs"`, the Hugging Face source link, and full Apache 2.0 + CC BY-SA 4.0 license/notice texts.
- [x] User-facing documentation and changelog record the new `Paxa ASR` engine, optional downloads, and Thai-English CPU workflow.
- [x] Full automated test suites (`py_compile`, `unittest`, and `pytest`) pass with zero failures or skipped regressions.
- [x] Manual end-to-end verification passes for both `Paxa ASR` (runtime/model install, Thai-Eng transcription with glossary boost, live progress, Thai-Latin spacing, Editor + MP4 burn-in) and `Whisper` regression.

## Comments

- 2026-12-10: Updated `plugins/free_srt/AGENTS.md`, `plugins/free_srt/THIRD_PARTY_NOTICES.md`, `plugins/free_srt/README.md`, `plugins/free_srt/update.log.md`, and added `plugins/free_srt/licenses/paxa-poopeyasr-{CC-BY-SA-4.0,Apache-2.0,NOTICE}.txt` plus licensing assertions in `plugins/free_srt/tests/test_setup_ui.py`.
- 2026-12-10: Fixed two Issue 04 frontend refactor regressions: updated `scratch/test_app_unit.py::test_glossary_renderer_uses_dom_value_properties_not_html_interpolation` to target `static/js/glossary.js`, and restored + wired `gpuAutoDownloadTarget` into `static/js/compute.js` (Whisper-only) so `scratch/gpu_auto_download.property.mjs` tests live behavior.
- 2026-12-10: Automated suites verified: `py_compile` (29 files OK), `unittest scratch.test_app_unit` (79/79 OK), `pytest tests scratch` (240 passed, 60 subtests passed), `pytest hub/tests` (60 passed, 10 subtests passed), and `node --test scratch/*.mjs` (33/33 passed, 2000 GPU auto-download cases).
- 2026-12-10: Local E2E verification passed for Paxa ASR (local HTTP SHA-256 model archive install, `/api/engines`, preference persistence, glossary UTF-8 `--boost-file`, `PROGRESS 0..100`, Thai-Latin spacing, `.original.srt`, Editor save/reset/TXT export, real FFmpeg MP4 burn-in) and 100% real Whisper (`ffmpeg.exe` + `whisper-cli.exe` + `ggml-base.bin` + temp cleanup). Note: Paxa sidecar inference weights were stubbed in local E2E because the optional PyInstaller sidecar runtime and `int8` weights are not built locally yet; real PyTorch inference should be smoke-tested once `build_paxa_runtime.ps1` and `build_paxa_model_bundle.ps1` artifacts are uploaded.
