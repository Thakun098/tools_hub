# 01 Bounded job logs and incremental status polling

Status: resolved
Type: task
Blocked by: None

## Problem

- Every job keeps every log line forever (`job["logs"]`). whisper prints one line per segment, so a 3-hour file reaches thousands of lines.
- The browser polls `/api/transcribe/status/<id>` and `/api/video-render/status/<id>` once a second and gets the whole list every time. `public_state()` re-redacts every line on every poll.
- `transcription_worker` also keeps every whisper output line in `output_lines` only to build an error summary.

## Contract

1. A job keeps at most `LOG_LIMIT = 500` log lines. Older lines are dropped first. The job also carries `log_total`: the number of lines ever appended (public, an int, starts at the count of initial lines).
2. Every place that appends a log line goes through one helper in `freesrt/jobs.py` / `freesrt/diagnostics.py` so the cap and `log_total` cannot be bypassed. That covers `JobRegistry.log/commit/begin_stage/settle`, `append_public_log`, the direct `job["logs"].append` calls in `workers.py`, and jobs created with an initial `logs=[...]` (`routes/transcription.py`, `runtime.py` backup restore, and any other creator).
3. Both status endpoints accept an optional query `since=<int>`.
   - Without `since`: response unchanged in shape; `logs` is the retained list; `log_total` is present.
   - With `since=N` (0 ≤ N): `logs` holds only retained lines whose absolute index ≥ N, in order. `N ≥ log_total` gives `[]`.
   - `since` that is not a non-negative integer: HTTP 400 with JSON `error`.
4. Redaction of private paths applies in both modes.
5. `transcription_worker` keeps O(1) whisper output lines: the first 5, the last 5, and up to 50 lines starting with `error:` (case-insensitive). The failure message it builds must be byte-identical to today's for any whisper output with at most 50 error lines.
6. Frontend (`static/app.js`): `pollJob` and `pollVideoRender` send `since` equal to the last `log_total` they saw, append returned lines to the panel, and reset when a new job starts. Keep the visible panel to the last 500 lines. Put the merge logic in a pure function in `static/js/` so node tests can call it.

## Pass criteria (falsifiable)

- P1. After 10,000 appended lines, the full status response body is ≤ 64 KB, `len(logs) == 500`, `log_total == 10000 + initial`, and the last line equals the last appended line.
- P2. `since` semantics in 3 hold, including the 400 case, for both endpoints.
- P3. A private source path appended in a log line never appears in either endpoint's JSON, with or without `since`.
- P4. No key starting with `_` appears in any status JSON.
- P5. Whisper failure message: for outputs of 3, 12, and 10,000 lines (with and without `error:` lines), the RuntimeError text equals what the current algorithm produces from the full list.
- P6. JS merge function: feeding it a sequence of status responses produces the same text as joining the server's full log list (last 500 lines), including after a gap (lines dropped between polls).
- P7. All existing FreeSRT suites still pass (`scripts/test_all.ps1`).
- P8. Real run: a transcription of the 86 s test clip through the dev app shows the same log text in the browser as before, and `/status?since=<log_total>` at the end returns `logs: []`.

## Comments

## Answer

Done. `freesrt/jobs.py` owns `LOG_LIMIT = 500`, `append_log`, `parse_since` and `logs_since`; every append goes through it. Both status endpoints take `?since=N` (ASCII digits only, else 400). The whisper worker keeps 5 head, 5 tail and at most 50 `error:` lines. `static/js/log_merge.js` merges by absolute index, so overlapping or stale polls never duplicate lines; app.js drops replies for a superseded job.

- P1-P6: `scratch/test_bounded_logs.py`, `scratch/test_log_merge.mjs` pass (10,002 lines -> 500 kept, under 64 KB).
- P7: all suites pass (`scripts/test_all.ps1`).
- P8: real 86 s clip through the dev hub, base model: completed, 82 lines, 9 KB status; `since=log_total` -> `[]`, `since=total-2` equals the tail, `since=x` -> 400.
- Review (gpt-6.2-sol): fix-then-ship. Fixed: overlapping polls duplicated lines; `since=1_0` accepted. Dismissed: 64 KB with 200-byte lines (budget is for the P1 input); re-redaction on empty deltas (cheap).
