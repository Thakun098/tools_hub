# 03: Bounded SSE streams and Waitress thread pool

**What to build:** Prevent open Hub event-stream tabs from exhausting the WSGI worker pool or hanging shutdown by expanding Waitress's worker thread pool, capping concurrent SSE subscribers with oldest-subscriber eviction, and waking all open SSE streams cleanly when the Hub server stops.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Waitress is configured with 24 worker threads instead of 12.
- [x] The Hub task registry enforces a cap of 8 concurrent SSE subscribers; when a new subscriber connects above the cap, the oldest subscriber is evicted and its generator exits cleanly.
- [x] Stopping the Hub server signals all active SSE subscribers with a shutdown sentinel so every open SSE stream exits promptly without hanging teardown.
- [x] Normal Hub and Plugin HTTP requests remain responsive even when the SSE subscriber cap is saturated.
- [x] Hub integration and lifecycle tests verify subscriber cap eviction, shutdown wakeup, and clean generator termination.
