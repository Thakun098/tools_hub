# 05: 64-bit Win32 tray signatures and Active Task guard

**What to build:** Make the Hub Windows system tray 64-bit safe by declaring explicit Win32 `argtypes` and `restype` on every invoked `user32` function, and route tray Restart and Quit actions through Hub's Active Task and Plugin lifecycle guard so busy work is never killed silently from the tray.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Every `user32` Win32 call in the system tray service (including popup menu creation, menu tracking, window class registration/unregistration, message loop calls, and shutdown `PostMessageW`) declares explicit 64-bit-safe `argtypes` and `restype` using `HWND`/`HMENU` handle types.
- [x] Triggering Restart or Quit from the system tray checks the Hub task registry for Active Tasks and invokes Plugin `prepare_restart()` hooks before initiating restart or shutdown.
- [x] When any Active Task or busy Plugin refuses the transition, the tray rolls back any already-prepared Plugin runtimes (`cancel_restart()`), refuses the exit/restart, and opens the Hub URL in the browser so the user can inspect and manage running tasks.
- [x] When no Active Task or busy Plugin is running, tray Restart and Quit proceed cleanly as before.
- [x] Launcher and system tray unit tests cover 64-bit Win32 signature configuration as well as busy-refusal (opening browser) and idle-proceed behavior.
