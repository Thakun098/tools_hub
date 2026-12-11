# 07: Image Universal Tools Hub lifecycle contract and process group

**What to build:** Wire Image Universal Tools into the Hub's shared `tasks` registry, `process_group`, and `prepare_restart()`/`cancel_restart()` lifecycle contract, and delete its duplicate Win32 Job Object module so Hub has full visibility and safe control over image batches, model downloads, and engine worker processes.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Image Universal Tools receives the Hub task registry and process group during Plugin registration and assigns its persistent image engine process to the Hub process group (no-op when `process_group` is `None` in standalone unit tests).
- [x] The duplicate Win32 Job Object module in Image Universal Tools is removed.
- [x] Active image processing jobs and model downloads report progress, terminal state, and cancellation callbacks to the Hub task registry so they appear in the Hub task bar and can be cancelled from the Hub UI.
- [x] Image Universal Tools' runtime implements `prepare_restart()` and `cancel_restart()`, refusing non-forced Hub restart or shutdown while jobs are queued/running or a model download is active, and rejecting new work while restart is prepared until cancelled.
- [x] Hub restart, shutdown, Plugin uninstall, and storage cleanup respect Image Universal Tools' Active Tasks.
- [x] Plugin and Hub integration tests verify process-group assignment, Hub task reporting/cancellation, and `prepare_restart()`/`cancel_restart()` refusal while busy.
