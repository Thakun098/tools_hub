# 04: Fail-closed Artifact integrity and bounded ZIP extraction in FreeSRT

**What to build:** Implement ADR-0002 across FreeSRT's Artifact catalog and installer so every downloadable runtime and AI model verifies against a pinned SHA-256 digest before extraction or installation, fails closed when a digest is missing (with an explicit dev-only opt-out), and enforces unpacked-size and entry-count limits during ZIP extraction.

**Blocked by:** 01: Include FreeSRT tests in unified test runner

**Status:** resolved

- [x] All five official Whisper `.bin` entries in the FreeSRT model catalog carry pinned SHA-256 digests.
- [x] FreeSRT's engine runtime, GPU runtime, and model installers fail closed with a clear error whenever the expected SHA-256 digest is missing or empty, refusing to extract, probe, or install the Artifact.
- [x] Setting `FREESRT_ALLOW_UNVERIFIED_DOWNLOADS=1` explicitly allows unpinned local development downloads without weakening the default fail-closed behavior.
- [x] Any downloaded Artifact whose computed SHA-256 does not match its expected digest is rejected and cleaned up before installation or execution.
- [x] FreeSRT's safe ZIP extractor enforces maximum unpacked byte size and maximum entry count limits while streaming, rejecting oversized or zip-bomb archives before exhausting disk space.
- [x] FreeSRT installer tests verify pinned digest checks, fail-closed missing-digest refusal, the dev-only opt-out, and ZIP unpacked-size and entry-count limits, and pass under the unified test runner.
