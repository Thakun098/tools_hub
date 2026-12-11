# Tools Hub Audit Hardening Spec

Status: ready-for-agent

## Problem Statement

Users running Tools Hub locally face four critical reliability and security defects alongside five major operational gaps:

- Opening Image Universal Tools inside the Hub fails to render because its response headers deny iframe framing even on the same origin.
- Any external website visited in the user's browser can issue cross-origin mutating requests to FreeSRT's local HTTP endpoints, triggering executable downloads, multi-gigabyte model downloads, native Windows file dialogs, or destructive edits to user preferences and glossaries.
- Opening enough Hub tabs or SSE reconnects exhausts Waitress's 12-thread worker pool permanently, freezing the Hub and all Plugins and hanging graceful shutdown.
- FreeSRT downloads executable runtimes and AI models with empty or missing SHA-256 digests, silently skipping integrity verification and extracting ZIP archives without unpacked-size or entry-count limits before executing the unpacked binary.
- On 64-bit Windows, the Hub system tray invokes Win32 APIs without 64-bit-safe `argtypes`/`restype`, risking handle truncation and menu failures; clicking Restart or Quit in the tray also bypasses Active Task checks and terminates running work without warning.
- Passing a non-finite `max_age_hours` value (such as `NaN`) to Hub storage cleanup bypasses the negative-value check and deletes every upload and output regardless of age.
- Image Universal Tools ignores the Hub lifecycle contract (`tasks`, `process_group`, `prepare_restart`/`cancel_restart`) and maintains a duplicate Win32 Job Object wrapper, leaving the Hub blind to active image batches and model downloads.
- The monorepo test runner omits FreeSRT's dedicated test directory, allowing 69 regression tests to go unexecuted.

## Solution

Harden the Hub and both Plugins in a single cohesive pass governed by ADR-0001 (Centralized Local Security Boundary in Hub) and ADR-0002 (Fail-Closed Artifact Integrity Verification):

- Enforce a centralized two-tier Trusted Local Request boundary and same-origin iframe framing policy at the Hub layer so every Plugin is protected and embeddable by default.
- Bound concurrent SSE connections under an expanded Waitress thread pool and wake SSE streams cleanly on server shutdown.
- Enforce fail-closed SHA-256 digest verification and archive extraction limits on all FreeSRT Artifact downloads, pinning known Whisper digests while guarding unpinned Paxa artifacts behind explicit digests or a dev-only opt-out.
- Fix 64-bit Win32 system tray signatures, route tray Restart/Quit through Hub's Active Task lifecycle check (opening the Hub in the browser when busy), reject non-finite storage cleanup ages, wire Image Universal Tools fully into the Hub lifecycle contract (removing its duplicate Job Object wrapper), and include FreeSRT's full test suite in the unified test runner.

## User Stories

1. As a Tools Hub user, I want Image Universal Tools to render reliably inside the Hub workspace iframe, so that I can use it alongside other Plugins without a blank or blocked frame.
2. As a Tools Hub user, I want external websites I visit to be blocked from embedding the Hub or any Plugin in an iframe, so that clickjacking attacks cannot drive my local tools.
3. As a Tools Hub user, I want external websites I visit to be blocked from sending cross-origin mutating requests to FreeSRT or any future Plugin, so that untrusted sites cannot trigger downloads, open native file dialogs, or corrupt my local data.
4. As a Tools Hub user, I want privileged Hub management endpoints (install, uninstall, restart, shutdown, task cancellation, storage cleanup) to continue requiring a Trusted Local Request with both same-origin `Origin` and the Hub request header, so that administrative actions remain strictly isolated to the Hub UI.
5. As a Plugin user, I want existing FreeSRT and Image Universal Tools web UIs to keep working without requiring custom Hub headers on every Plugin API call, so that Plugin frontends remain decoupled and compatible.
6. As a FreeSRT standalone user, I want FreeSRT's standalone mode to still reject cross-origin mutating requests, so that running FreeSRT outside the Hub remains protected.
7. As a Tools Hub user, I want to open multiple Hub browser tabs or reconnect repeatedly without freezing the Hub or its Plugins, so that long-running SSE event streams never starve normal HTTP requests.
8. As a Tools Hub user, I want the oldest idle SSE tab stream to be closed gracefully when the concurrent SSE subscriber cap is reached, so that new Hub tabs always connect cleanly.
9. As a Tools Hub user, I want restarting or shutting down the Hub to terminate active SSE streams immediately, so that server exit never hangs waiting on open browser connections.
10. As a FreeSRT user, I want every downloaded Whisper model to be verified against a pinned SHA-256 digest before installation, so that corrupted or tampered model files are rejected.
11. As a FreeSRT user, I want executable runtime downloads (such as the Paxa sidecar runtime and GPU runtimes) to fail closed when no SHA-256 digest is configured, so that unverified executables are never unpacked or executed.
12. As a FreeSRT user, I want Paxa model archive downloads to fail closed when no SHA-256 digest is configured, so that Artifact integrity is enforced uniformly across all models and runtimes.
13. As a FreeSRT developer, I want an explicit opt-in environment variable to allow unverified downloads during local development, so that I can test unpublished Artifact builds without weakening default production safety.
14. As a FreeSRT user, I want ZIP archive extraction for runtimes and models to enforce maximum unpacked byte size and maximum entry count limits, so that malformed or malicious archives cannot exhaust disk space or inodes.
15. As a Windows 64-bit Tools Hub user, I want the system tray icon, context menu, and shutdown close message to use 64-bit-safe Win32 handle types, so that tray interactions never silently fail or crash on 64-bit Windows.
16. As a Tools Hub user, I want clicking Restart or Quit in the Windows system tray while any Plugin has an Active Task to refuse the exit and bring the Hub browser page to the front, so that I can see what is running and cancel or force-quit intentionally instead of losing work.
17. As a Tools Hub user, I want clicking Restart or Quit in the system tray when no Active Task is running to restart or exit cleanly as before, so that idle tray controls remain fast and convenient.
18. As a Tools Hub user, I want storage cleanup to reject `NaN`, `Infinity`, and `-Infinity` for `max_age_hours` with a clear validation error, so that malformed cleanup payloads can never wipe recent uploads or outputs.
19. As a Tools Hub user, I want Image Universal Tools conversion batches and background model downloads to appear as Active Tasks in the Hub task bar with cancellation support, so that I have unified visibility and control across all Plugins.
20. As a Tools Hub user, I want Hub restart, shutdown, plugin uninstall, and storage cleanup to detect when Image Universal Tools is busy and refuse non-forced interruption, so that in-progress image batches and model downloads are never aborted unexpectedly.
21. As a Tools Hub user, I want Image Universal Tools' background engine worker process to be managed by the Hub's shared Win32 process group, so that engine processes never orphan when the Hub exits and no duplicate Job Object code is maintained.
22. As a Tools Hub maintainer, I want the unified monorepo test runner to execute FreeSRT's full test suite alongside its scratch tests, Hub tests, and Image Universal Tools tests, so that regressions in Paxa installers, transcription, setup UI, and backend fixes are always caught.

## Implementation Decisions

- **Centralized two-tier local security boundary (ADR-0001):**
  - The Hub application registers a global `before_request` guard for all mutating HTTP methods (everything except `GET`, `HEAD`, and `OPTIONS`).
  - Tier 1 (privileged Hub endpoints under the Hub API prefix) keeps the existing strict Trusted Local Request check: loopback `Host`, HTTP same-origin `Origin`, and the Hub custom header.
  - Tier 2 (all other mutating routes, including mounted Plugins) enforces loopback `Host`, rejects `Sec-Fetch-Site: cross-site`, and when an `Origin` header is present, requires it to match the request host over HTTP or HTTPS.
  - The Hub sets default framing headers (`X-Frame-Options: SAMEORIGIN` and `frame-ancestors 'self'` when CSP is absent), and Image Universal Tools updates its framing headers from `DENY` / `frame-ancestors 'none'` to `SAMEORIGIN` / `frame-ancestors 'self'` so the Hub can embed it while external sites cannot.
  - FreeSRT standalone application factory applies the same Tier 2 cross-origin guard so standalone runs remain protected.
- **Bounded SSE under Waitress:**
  - Increase Waitress worker thread count from 12 to 24.
  - Enforce a maximum concurrent SSE subscriber cap (8) in the Hub task registry; when a 9th subscriber connects, evict and signal the oldest subscriber to close cleanly.
  - Expose a shutdown/close broadcast on the Hub task registry called during server stop so all open SSE generator loops exit promptly rather than blocking teardown.
- **Fail-closed Artifact integrity and bounded archive extraction (ADR-0002):**
  - Pin official SHA-256 digests in the FreeSRT model catalog for all five Whisper `.bin` models.
  - In FreeSRT's Artifact installer, require a non-empty expected SHA-256 digest for every engine runtime, GPU runtime, and model download; refuse with a clear error if missing, unless the explicit dev-only environment variable (`FREESRT_ALLOW_UNVERIFIED_DOWNLOADS=1`) is set.
  - Enforce maximum unpacked bytes (e.g., 4 GB) and maximum entry count (e.g., 20,000) while streaming each ZIP entry in FreeSRT's safe ZIP extractor, matching the Hub installer's zip-bomb protections.
- **64-bit Win32 system tray and Active Task guard:**
  - Declare explicit `argtypes` and `restype` using 64-bit-safe `wintypes.HWND`, `wintypes.HMENU`, `wintypes.UINT`, `wintypes.WPARAM`, `wintypes.LPARAM`, and `wintypes.BOOL` for every `user32` call in the system tray service, including the `PostMessageW` call used during tray shutdown.
  - Route system tray Restart and Quit callbacks through a shared lifecycle check against the Hub task registry and registered Plugin runtimes (`prepare_restart` / `cancel_restart`). When any Active Task or busy Plugin exists, refuse the transition and open the Hub URL in the browser so the user can inspect and manage active work.
- **Finite storage cleanup validation:**
  - Reject any non-finite `max_age_hours` value (`NaN`, `inf`, `-inf`) using `math.isfinite` before comparing timestamps in storage cleanup.
- **Image Universal Tools Hub contract alignment:**
  - Pass the Hub task registry and process group from Hub paths into Image Universal Tools' runtime context during Plugin registration.
  - Assign the persistent image engine worker process to the Hub process group and remove Image Universal Tools' duplicate Win32 Job Object module.
  - Report active image processing jobs and model downloads to the Hub task registry (including cancellation callbacks) and implement `prepare_restart()` / `cancel_restart()` on the Plugin runtime to block non-forced restarts while work is queued, running, or downloading.
- **Unified test runner:**
  - Update the monorepo PowerShell test runner so the FreeSRT Python suite runs both its `scratch` and `tests` directories.

## Testing Decisions

- **Test philosophy:** Verify observable external behavior through the highest existing seam (HTTP responses, headers, status codes, filesystem state, process-group calls, lifecycle refusals) rather than asserting on private internal helpers.
- **Seams and prior art:**
  - **Hub HTTP + Plugin Integration Seam:** Reuse the existing Hub integration and lifecycle test suites (`create_app` + Flask `test_client`) to verify two-tier cross-origin blocking across Hub and mounted Plugins, `SAMEORIGIN` / `frame-ancestors 'self'` headers on Image Universal Tools, `NaN`/`inf` rejection on storage cleanup, SSE subscriber cap/eviction and shutdown wakeup, and Hub restart/shutdown blocking when Image Universal Tools is busy.
  - **Launcher & System Tray Seam:** Reuse Hub launcher and lifecycle tests with stubbed Win32 bindings and callbacks to verify tray Restart/Quit refuses and opens the browser when an Active Task is active, proceeds when idle, and configures 64-bit-safe `argtypes`/`restype` on all invoked `user32` functions.
  - **FreeSRT Artifact Installer Seam:** Reuse FreeSRT's installer test suite with stubbed HTTP streams and temporary archives to verify fail-closed missing-digest refusal, dev-only opt-out behavior, pinned Whisper digest validation, and zip-bomb unpacked-byte and entry-count limits.
  - **Image Universal Tools Plugin Seam:** Reuse Image Universal Tools' API and engine service test suites to verify `process_group.assign_process` invocation without a bespoke Job Object, `tasks` reporting and cancellation for jobs and model downloads, and `prepare_restart()`/`cancel_restart()` semantics.
  - **Monorepo Test Runner Seam:** Execute the unified test runner script end-to-end and confirm all suites—including FreeSRT's `tests` directory—run and pass.

## Out of Scope

- Minor performance/memory optimizations identified in the audit (removing the 50 ms `cancel_event.wait` latency in `EngineService`, capping Image Universal Tools' in-memory terminal job history, guarding cross-thread `response.close()` in FreeSRT cancel routes).
- Ponytail bloat/cleanup refactors not tied to the 9 scoped items (removing duplicate `413` handler in Hub, deduplicating `PLUGIN_ID_RE`, consolidating ZIP/swap helpers across Hub and FreeSRT, factoring FreeSRT download route trios, or removing historical root prototypes and planning markdown files).
- Publishing or generating new Paxa runtime/model GitHub release archives (hashes will be pinned via catalog once published, while runtime code enforces fail-closed immediately).

## Further Notes

- Domain terms used in this spec follow `CONTEXT.md`.
- Architectural rationale is recorded in `docs/adr/0001-centralized-local-security-boundary.md` and `docs/adr/0002-fail-closed-artifact-integrity.md`.
