# 02. Move transcription and downloads onto the Runtime

Type: task

Status: resolved

Blocked by: 01

## What to build

Use the explicit Runtime for transcription, model downloads, and GPU runtime downloads in Hub and standalone mode.

## Acceptance criteria

- [x] Existing start and status routes create jobs and report progress with the same response contract.
- [x] Successful transcription preserves the original SRT and makes the working SRT available in the editor.
- [x] Repeated or late cancellation preserves terminal-state rules. Cancelled jobs clean up app-owned inputs and partial outputs while preserving user-owned source files.
- [x] Model and GPU downloads still report progress and clean up partial files on cancellation or failure.
- [x] Transcription routes and workers use the Runtime directly. Video can still read the shared job state while its migration is pending.

## Answer

Transcription and download routes and workers use the Runtime for paths, registries, and locking. Operational helpers still using the temporary bridge move in ticket 04. The combined snapshot passed 81 standalone and 13 Hub integration and isolation tests.
