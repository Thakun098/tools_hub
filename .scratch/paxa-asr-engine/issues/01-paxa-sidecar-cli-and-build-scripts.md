# 01: Paxa ASR sidecar CLI & release build scripts

**What to build:** A standalone Paxa ASR wrapper CLI (`freesrt-paxa`) around `paxa-poopeyasr` that transcribes 16 kHz mono WAV audio using a local `int8` model directory on CPU, reads optional glossary boost terms from a UTF-8 file, streams machine-readable `PROGRESS 0..100` updates to stdout during chunked/streaming inference, and writes valid UTF-8 `.srt` output atomically—paired with repeatable Windows build scripts that package the PyInstaller sidecar runtime ZIP and the CC BY-SA 4.0 `int8` model bundle ZIP with SHA-256 checksums.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] CLI accepts local model directory, input WAV path, output SRT path, weights precision (default `int8`), device (default `cpu`), CPU thread count, optional UTF-8 boost file, and boost score.
- [x] Boost terms are loaded from the UTF-8 boost file (one term per line, ignoring empty lines) so large Thai/English glossaries avoid Windows argv length and code-page limits.
- [x] Stdout flushes monotonic `PROGRESS <0..100>` lines across audio duration so multi-hour recordings report live progress.
- [x] Output `.srt` is written atomically and non-zero exit prints a concise `ERROR:` diagnostic on invalid input or missing model files.
- [x] Sidecar CLI contract tests verify `--boost-file` UTF-8 loading, `PROGRESS` stdout protocol, atomic `.srt` output, and error exit using a stubbed inference backend (no PyTorch weights required in CI).
- [x] Repeatable build scripts produce the PyInstaller CPU sidecar ZIP (with runtime manifest) and the `paxa-poopeyasr-50m-int8` model bundle ZIP (including `model.int8.safetensors`, `config.json`, `LICENSE`, `LICENSE-APACHE`, `NOTICE`, and `README.md`) and print their SHA-256 hashes.

## Comments

- Implemented `plugins/free_srt/paxa_sidecar/freesrt_paxa.py`, `plugins/free_srt/scratch/test_paxa_sidecar_cli.py`, `plugins/free_srt/build_paxa_runtime.ps1`, and `plugins/free_srt/build_paxa_model_bundle.ps1`.
- Verified with `pytest plugins/free_srt/scratch/test_paxa_sidecar_cli.py -v` (12 passed), `py_compile`, PowerShell AST parse (0 errors), and fixture test of `build_paxa_model_bundle.ps1`.
