# 03: Detached Windows Hub core self-replace updater with rollback

**What to build:** Deliver the standalone Windows self-replace updater PowerShell script that safely swaps a running portable Hub installation once the Hub process exits. Given a staged Hub core folder (`ToolsHub.exe` and `_internal/`), the runtime directory, the exiting Hub PID, and the target loopback port, the script waits for the exiting Hub PID to terminate, moves the existing `ToolsHub.exe` and `_internal/` into a sibling backup directory, moves the staged `ToolsHub.exe` and `_internal/` into place without touching any user data directories (`plugins/`, `data/`, `models/`, `runtimes/`, `uploads/`, `outputs/`, logs, or port file), launches the new `ToolsHub.exe`, and polls `/api/hub/health` until healthy. If the swap fails or the new executable fails its health check within the timeout, the script stops the failed process, restores `ToolsHub.exe` and `_internal/` from backup, relaunches the previous version, and records a structured status/log file so the Hub can report the outcome on startup.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Updater script runs non-interactively with no visible console window and waits up to a bounded timeout for the exiting Hub PID to terminate before touching `ToolsHub.exe` or `_internal/`.
- [x] Updater swaps only `ToolsHub.exe` and `_internal/` into a backup directory and moves the staged replacements in, never modifying or deleting `plugins/`, `data/`, `models/`, `runtimes/`, `uploads/`, `outputs/`, `hub.log`, or `hub_port.txt`.
- [x] Updater launches the replaced executable on the preserved port and verifies readiness by polling `/api/hub/health` within a bounded timeout.
- [x] On file-swap failure, early process exit, or health-check timeout, the updater terminates any failing new process, restores `ToolsHub.exe` and `_internal/` from the backup directory, and relaunches the previous executable.
- [x] Updater writes a structured update result record (success or rolled-back with error reason and versions) beside the runtime directory for the Hub to inspect on next startup.
- [x] OS-level subprocess tests run the real PowerShell updater script against a temporary portable directory with dummy executables, `_internal/` contents, user data directories, a short-lived exiting PID, and a local loopback health endpoint to verify happy-path swap, user-data preservation, and automatic rollback on both swap failure and unhealthy startup.
