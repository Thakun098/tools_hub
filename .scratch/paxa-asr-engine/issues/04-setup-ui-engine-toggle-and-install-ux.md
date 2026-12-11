# 04: Setup UI Engine toggle (`Whisper` vs `Paxa ASR`) & install UX

**What to build:** A segmented **Engine toggle** (`Whisper` vs `Paxa ASR`) above the model selector in FreeSRT's Setup view that filters models by engine, persists engine choice, provides one-click download/progress/cancel for the Paxa ASR runtime and model, adapts irrelevant Whisper controls when `Paxa ASR` is selected, and surfaces required CC BY-SA 4.0 attribution.

**Blocked by:** 03: One-click Paxa runtime & int8 model archive installers

**Status:** ready-for-agent

- [ ] Setup view renders a segmented Engine toggle (`Whisper` with multi-language CPU/GPU hint vs `Paxa ASR` with fast CPU Thai-English hint) above the model/language row, localized in Thai and English.
- [ ] Switching engines filters both the main model dropdown and the Advanced Models drawer, and persists the selected engine via `/api/preferences`.
- [ ] When `Paxa ASR` is active and its sidecar runtime is not installed, an inline status bar offers one-click Download, live progress bar, and Cancel (polling `/api/engines/download-status`).
- [ ] When `Paxa ASR` is active, the language selector clearly reflects automatic Thai-English mode, Whisper GPU banners/controls stay out of the way, and the compute pill displays `CPU • Paxa ASR`.
- [ ] Transcribe button requires both the selected model and (for `Paxa ASR`) the sidecar runtime to be installed before enabling submission.
- [ ] The `Paxa PoopeyASR-50M` model card displays `"Paxa PoopeyASR by Paxa Labs (CC BY-SA 4.0)"` attribution with link to the Hugging Face model page.
- [ ] Switching back to `Whisper` restores full Whisper model selection, language options, and CPU/CUDA/Vulkan controls without regression.

## Comments
