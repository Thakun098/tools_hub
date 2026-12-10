# FreeSRT performance (T2)

Status: in-progress
Owner: Claude (runner). Tests: Codex gpt-6.2-sol. Code: Codex gpt-6-luna. Review: Codex gpt-6.2-sol.

## Goal

Make FreeSRT do less needless work while a job runs, and render video faster, without changing subtitle output or breaking the invariants in `plugins/free_srt/AGENTS.md`.

## Baseline (this machine: Ryzen 5 3500U, 4 cores / 8 threads, Vega iGPU, no NVIDIA)

Recorded in `.audit/bench.tsv` and `.audit/tools-hub-improve.tsv`. Test clip: 86.2 s, 1080p30 H.264 + AAC.

## Units, in order

| # | Unit | Ticket |
|---|------|--------|
| 01 | Bounded job logs and incremental status polling | issues/01-bounded-logs.md |
| 02 | Stop idle polling; cache GPU runtime probes | issues/02-idle-polling.md |
| 03 | Hardware H.264 encoder for video render, libx264 fallback | issues/03-render-encoder.md |
| 04 | whisper thread default | issues/04-threads.md (decided by measurement) |

## Deferred, with reasons

- **whisper VAD.** Needs the silero model packaged and changes segment timing, which the subtitle-segmentation work on this branch depends on. Own run with transcript-quality criteria.
- **Upload streaming.** The local file picker already avoids the copy for large files and is the documented path (`LARGE_MEDIA_PLAN.md`). Revisit with a 1 GB upload measurement.
- **Keep uploaded input for render.** Touches file-ownership invariants. Own run.
- **Editor incremental re-render, un-minify app.js.** No measured user pain yet; large churn.

## Rules every unit keeps (from AGENTS.md)

- Keys starting with `_` never reach JSON; use `public_state()`.
- Private source paths stay redacted in every public log line.
- Cancellation ends as `cancelled`, never `failed`; cancel is idempotent; terminal jobs never change.
- Cleanup removes app-owned temp files on every path and never deletes user-owned sources.
- Plugin runs inside the frozen Hub: stdlib + flask/requests only, no new dependencies.
