# 03. Move video rendering onto the Runtime

Type: task

Status: resolved

Blocked by: 01

## What to build

Use the explicit Runtime for video rendering in Hub and standalone mode. Keep the existing handoff from completed transcription jobs.

## Acceptance criteria

- [x] Rendering can start from a completed job produced through the existing transcription path. The user can check progress and download the completed MP4.
- [x] Rendering uses a validated, per-render SRT snapshot. Later editor saves leave that snapshot intact.
- [x] Cancellation and MP4 finalization keep their existing ordering guarantees. Cancellation cleans up render-owned files and preserves user-owned source media.
- [x] Video routes and workers use the Runtime directly. The slice passes with the existing transcription wiring.

## Answer

Video routes and the render worker take the explicit Runtime. They share the transcription job registry and keep the existing snapshot and cancellation behavior. The video slice passed 12 render-focused tests. The combined snapshot passed 81 standalone and 13 Hub integration and isolation tests.
