# 02 Stop idle polling; cache GPU runtime probes

Status: resolved
Type: task
Blocked by: None

## Problem

- `static/app.js` `initialize()` runs `setInterval(loadModels, 2000)` forever. `loadModels` rebuilds the whole model list DOM each time, even when nothing is downloading.
- `Runtime.compute_backend_status()` and `resolve_compute_backend()` call `probe_gpu_backend`, which spawns `whisper-cli -h` (up to 15 s timeout) for every installed backend on every call.

## Contract

1. Models: poll `/api/models` every 2 s only while at least one model has status `downloading` or `cancelling`. Start polling after `downloadModel` / `cancelModel`; stop once a response has no active download. Initial load still happens once. Put the "should keep polling" decision in a pure function in `static/js/` so node tests can call it.
2. GPU probe: `probe_gpu_backend(runtime, backend)` results are cached per runtime instance, keyed by `(backend, executable path, executable mtime_ns, executable size)`. A new install or removal changes the key, so it re-probes. The explicit probe endpoint (`POST /api/compute/backends/<backend>/probe`) always re-probes and refreshes the cache.
3. No change to response shapes.

## Pass criteria

- P1. Node test: the polling decision is true for any list containing `downloading` or `cancelling`, false otherwise (including empty list).
- P2. Browser check on the dev app: after initial load with no downloads, zero further `/api/models` requests over 20 s.
- P3. Python test: two `compute_backend_status()` calls with an installed fake runtime spawn the probe process once; touching the executable (mtime change) causes one more probe; the probe endpoint always spawns.
- P4. `resolve_compute_backend` uses the same cache.
- P5. All existing suites pass.

## Comments

## Answer

Done. `static/js/model_polling.js` decides; app.js keeps at most one model-poll timer, runs it only while a model is downloading or cancelling, restarts it after a download or cancel POST, and ignores out-of-order `/api/models` replies (sequence number). `Runtime.probe_gpu_backend` caches by (backend, exe, mtime_ns, size); the POST probe endpoint passes `refresh=True`.

- P1, P3, P4: `scratch/test_model_polling.mjs`, `scratch/test_gpu_probe_cache.py` pass.
- P2: dev hub in the browser pane, idle: 1 `/api/models` request at load, 0 over the next 25 s (was one every 2 s).
- P5: all suites pass.
- Review (gpt-6.2-sol): fix-then-ship. Fixed: a stale idle reply could stop polling during a download. Dismissed: cache race needing exe removal and restore with identical mtime and size inside one probe; the POST probe always refreshes.
