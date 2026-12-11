---
status: accepted
---

# Fail-Closed Artifact Integrity Verification

Every downloadable Artifact (both executable runtimes and AI models) must verify against a pinned SHA-256 digest before extraction or installation, and missing digests must fail closed rather than silently skipping verification. Local development may opt out explicitly via `FREESRT_ALLOW_UNVERIFIED_DOWNLOADS=1`, and archive extraction must enforce unpacked byte and entry-count caps. Previously, empty or omitted hashes in `free_srt` allowed unverified archives to be unpacked without bounds and executed.
