# Remote Release Updates for Tools Hub and Plugins

Status: ready-for-agent

## Problem Statement

Today, updating Tools Hub core or any installed Plugin requires the user to manually visit GitHub Releases, download the correct portable ZIP, verify which folders are safe to overwrite without losing user data, unpack files over the local installation, or upload Plugin ZIPs one by one. Discovering new Plugins or knowing whether an update is available also requires manual checking outside the Hub. As the project grows with multiple Plugins and frequent Hub improvements, manual release updates are slow, error-prone, and risk breaking local user state or installing incompatible Plugin versions.

## Solution

Add an end-to-end remote release update system backed by GitHub Releases for `Thakun098/tools_hub`. A floating `catalog` release hosts a single `release-manifest.json` index listing the latest Hub core release and every published Plugin release along with their versions, compatibility constraints, allowlisted download URLs, and pinned SHA-256 digests.

On startup, the Hub performs a non-blocking check against `release-manifest.json` and surfaces a subtle update indicator without automatically downloading or restarting. From the Hub UI, the user can manually re-check for updates, update the Hub core with one click (using a safe detached Windows self-replace helper with automatic backup and rollback), update already-installed Plugins, or install available Plugins directly from the release catalog. Existing manual Plugin ZIP upload remains available as a local offline fallback. On the maintainer side, a local PowerShell release script packages Hub core or Plugins, computes SHA-256 digests, publishes component releases via the `gh` CLI, and updates the floating `catalog` manifest.

## User Stories

1. As a Tools Hub user, I want the Hub to check for available updates in the background when it starts, so that I immediately know when a newer Hub or Plugin release exists without blocking startup.
2. As a Tools Hub user, I want the startup update check to only display an update indicator and never auto-download or auto-restart, so that I stay in control of network usage and running work.
3. As a Tools Hub user, I want to click a Check Now button in the Hub UI, so that I can refresh update availability on demand after a new release is published.
4. As a Tools Hub user, I want to see the current running Hub version alongside the latest available Hub version and release notes link, so that I can decide whether to update.
5. As a Tools Hub user, I want to update the Hub core with a single click from the Hub UI, so that I do not have to manually download and unpack a new portable ZIP.
6. As a Tools Hub user, I want a Hub core update to replace only the Hub executable and internal runtime folder while leaving my Plugins, data, models, runtimes, uploads, outputs, logs, and port configuration untouched, so that updating never wipes my workspace.
7. As a Tools Hub user, I want the Hub core updater to wait cleanly for the running Hub process to exit before replacing locked Windows files, so that file-lock errors do not corrupt my installation.
8. As a Tools Hub user, I want the Hub core updater to back up the previous Hub executable and internal runtime folder before swapping files and automatically roll back if the swap or post-update health check fails, so that a broken release never leaves my Hub unlaunchable.
9. As a Tools Hub user, I want the Hub to reopen or become reachable on the same loopback port after a successful Hub core update, so that my workflow resumes seamlessly.
10. As a Tools Hub user, I want to see which of my installed Plugins have newer versions available in the release catalog, so that I can keep each Plugin up to date individually.
11. As a Tools Hub user, I want to update an installed Plugin with one click from the Hub UI, so that I do not have to manually download and upload its ZIP archive.
12. As a Tools Hub user, I want to see Plugins published in the release catalog that are not yet installed locally, so that I can discover available tools inside the Hub.
13. As a Tools Hub user, I want to install an available Plugin from the release catalog with one click, so that setting up a fresh Tools Hub installation requires minimal manual steps.
14. As a Tools Hub user, I want manual local Plugin ZIP upload to remain available alongside remote catalog installs, so that I can still install offline or development Plugin builds.
15. As a Tools Hub user, I want the Hub to prevent installing or updating a Plugin that requires a newer Hub version or unsupported adapter version, and clearly tell me to update the Hub core first, so that incompatible Plugins do not break the Hub.
16. As a Tools Hub user, I want the Hub to block Hub core and Plugin updates whenever an Active Task is running, so that long-running operations are never interrupted or corrupted mid-flight.
17. As a Tools Hub user, I want every downloaded Hub core archive and Plugin archive to be verified against its SHA-256 digest before unpacking or installation, and rejected if the digest is missing or mismatched, so that corrupted or tampered downloads are never installed.
18. As a Tools Hub user, I want remote downloads restricted strictly to HTTPS URLs hosted on the official `Thakun098/tools_hub` GitHub Releases path, so that a malformed manifest cannot redirect the Hub to download binaries from untrusted origins.
19. As a Tools Hub user, I want privileged update check and apply actions to require a Trusted Local Request, so that external websites open in my browser cannot trigger remote downloads or restarts.
20. As a Tools Hub user, I want clear progress and error feedback when a remote check, download, hash verification, or installation fails (including offline environments), so that I know what happened and can retry safely.
21. As a Tools Hub user, I want the Hub to gracefully recover and clean up leftover staging or backup folders from an interrupted or completed update on next healthy startup, so that temporary files do not accumulate on disk.
22. As a Tools Hub maintainer, I want a local PowerShell release script that builds and zips Hub core or a specified Plugin, computes SHA-256 digests, publishes the component release via the `gh` CLI, and updates `release-manifest.json` on the floating `catalog` release, so that releasing updates is repeatable and low-effort.
23. As a Tools Hub maintainer, I want to publish a Hub core release (`vX.Y.Z`) independently of Plugin releases (`plugin-<id>-vX.Y.Z`), so that a small Hub fix does not require rebuilding or re-uploading large Plugin archives.
24. As a Tools Hub maintainer, I want a dry-run mode on the release script that produces the packaged archives, hashes, and updated manifest locally without uploading to GitHub, so that I can verify release outputs before publishing.

## Implementation Decisions

### Release Structure and Catalog Manifest

- Publish separate GitHub Releases per component in `Thakun098/tools_hub`:
  - Hub core releases use semantic version tags `vX.Y.Z` and attach the portable core archive (containing `ToolsHub.exe` and `_internal/`) plus its `.sha256` sidecar file.
  - Plugin releases use tags `plugin-<id>-vX.Y.Z` and attach the packaged Plugin ZIP plus its `.sha256` sidecar file.
- Maintain a floating GitHub Release tagged `catalog` hosting a single `release-manifest.json` asset so the Hub can inspect Hub core and all Plugins in one HTTPS request.
- `release-manifest.json` schema includes:
  - `schema_version` (integer, starting at `1`)
  - `generated_at` (ISO-8601 UTC timestamp)
  - `hub`: `version`, `tag`, `asset_name`, `download_url`, `sha256`, `size_bytes`, `release_url`, `published_at`
  - `plugins`: map or list keyed by Plugin `id`, each containing `id`, `name`, `description`, `icon`, `version`, `adapter_version`, `min_hub_version`, `tag`, `asset_name`, `download_url`, `sha256`, `size_bytes`, `release_url`, `published_at`
- Keep existing Plugin-managed Artifact downloads (such as FreeSRT runtime and model Artifacts) owned by each Plugin; updating a Plugin delivers its updated pinned Artifact metadata automatically.

### Hub Versioning and Compatibility

- Introduce a single source of truth for the Hub semantic version string in the Hub core package and expose it on the Hub health endpoint alongside `adapter_version`.
- Stamp or verify the Hub version during portable builds so packaged executables always report their exact release version.
- Compare semantic versions cleanly for both Hub core and Plugins.
- Enforce compatibility gating in both the backend update service and the Hub UI:
  - A Plugin update or install is marked incompatible and rejected if its `adapter_version` does not match the running Hub's supported adapter version, or if the running Hub version is lower than `min_hub_version`.
  - The UI disables the Plugin's Update/Install button with a clear message instructing the user to update the Hub core first.

### Security Boundary and Integrity Verification

- Respect the centralized two-tier local security boundary (ADR 0001): all mutating `/api/hub/updates/*` endpoints require a Trusted Local Request (loopback host, non-cross-site, exact same-origin `Origin`, and `X-Tools-Hub: 1`).
- Respect fail-closed Artifact integrity (ADR 0002):
  - Reject any release entry whose `sha256` is missing, malformed, or does not match the downloaded archive bytes.
  - Allowlist download URLs strictly to `https://github.com/Thakun098/tools_hub/releases/download/` (rejecting non-HTTPS, other hosts, credentials in URLs, or path traversal).
  - Enforce safe archive extraction limits (unpacked size cap, entry count cap, path traversal rejection, symlink rejection, and Windows reserved filename rejection), reusing the same safety invariants as Plugin installation.
  - Validate that a downloaded Hub core archive contains `ToolsHub.exe` and `_internal/` and does not contain user data directories (`plugins/`, `data/`, `models/`, `runtimes/`, `uploads/`, `outputs/`).
- Support an environment opt-out for offline mode (disabling automatic startup update checks) and configurable manifest/download base URLs for local testing.

### Hub Update Service and API Contract

- Build a dedicated Hub update service module responsible for:
  - Fetching and caching `release-manifest.json` (with short timeout and bounded response size so offline or slow networks never hang startup).
  - Computing update status by comparing the manifest against the running Hub version, supported `adapter_version`, and discovered local Plugins (categorizing Plugins as up-to-date, update-available, incompatible, or available-to-install).
  - Streaming remote Plugin ZIP downloads to a temporary file, verifying SHA-256, and delegating installation to the existing staged Plugin installer (preserving its backup/rollback guarantees and marking `restart_required`).
  - Streaming remote Hub core ZIP downloads, verifying SHA-256, unpacking safely into a staging directory beside the running executable, and coordinating the detached updater handoff.
- Expose update endpoints under `/api/hub/updates/*`:
  - `GET /api/hub/updates/status` — returns cached or current update check status, running Hub version, available Hub core update, Plugin update/catalog list, and active download/apply progress state.
  - `POST /api/hub/updates/check` — triggers an immediate refresh of `release-manifest.json` and returns updated status.
  - `POST /api/hub/updates/plugins/<plugin_id>` — downloads, verifies, and installs/updates a single Plugin from the manifest; blocks with `409 Conflict` if an Active Task is running or if compatibility checks fail.
  - `POST /api/hub/updates/core` — downloads, verifies, and stages the Hub core update, blocks with `409 Conflict` if an Active Task is running or if running from source (non-frozen dev mode), then triggers the detached updater handoff and graceful Hub shutdown.
- Reuse the Hub's existing lifecycle transition and Active Task guard so updates cannot proceed while any Plugin Active Task is in progress.
- Serialize update downloads/applies with an internal lock so concurrent update requests cannot race.

### Detached Windows Hub Core Self-Replace Helper

- Because Windows locks `ToolsHub.exe` and DLLs inside `_internal/` while running, Hub core replacement runs via a small, self-contained PowerShell updater script copied into the staging directory before Hub exits.
- Spawn the updater process detached (`CREATE_NEW_PROCESS_GROUP` and `DETACHED_PROCESS`, hidden window) and **outside** the Hub's Win32 Job Object so closing the Hub does not terminate the updater.
- Updater script sequence:
  1. Wait (with bounded timeout) for the exiting Hub PID to terminate and release file locks.
  2. Move current `ToolsHub.exe` and `_internal/` into a sibling backup directory.
  3. Move staged `ToolsHub.exe` and `_internal/` into the runtime directory, leaving `plugins/`, `data/`, `models/`, `runtimes/`, `uploads/`, `outputs/`, `hub.log`, and `hub_port.txt` untouched.
  4. Launch the new `ToolsHub.exe` (preserving the saved port and suppressing duplicate browser tab spam if appropriate) and poll `/api/hub/health` until healthy within a bounded timeout.
  5. If file swap fails or the new executable fails its health check, terminate the failed process if running, restore `ToolsHub.exe` and `_internal/` from the backup directory, and relaunch the previous version.
  6. Write a small update status/log record beside the runtime directory so the Hub can surface success or rollback diagnostics to the user on startup and clean up old staging/backup folders once healthy.
- When running from source (non-frozen development mode), Hub core self-apply returns a clear refusal explaining that self-update only applies to packaged portable builds, while manifest checking and remote Plugin updates still work.

### Hub Frontend UX

- Trigger a non-blocking `GET /api/hub/updates/status` (or startup check) after the Hub shell loads; show a subtle update badge in the Hub header when Hub core or any installed Plugin has an update.
- Provide an Updates panel/modal with:
  - A manual Check Now button and last-checked timestamp / offline error message.
  - A Hub Core card showing current version, latest version, release notes link, and an Update Hub button (disabled with explanation if an Active Task is running or running from source).
  - A Plugins section listing installed Plugins (with individual Update buttons or Up to Date status) and available catalog Plugins (with individual Install buttons), each gated by `min_hub_version` / `adapter_version` with a clear "Update Hub first" notice when incompatible.
  - Inline progress feedback during download, verification, and staging, plus a restart prompt after Plugin updates and a reconnecting banner during Hub core restart.

### Local Maintainer Release Script

- Add a local PowerShell release script using the `gh` CLI that supports publishing:
  - A Hub core release (`-Target hub -Version X.Y.Z`): builds the clean portable Hub folder, packages the core ZIP (`ToolsHub.exe` + `_internal/` only), writes its `.sha256`, creates/uploads the `vX.Y.Z` GitHub Release, and updates `release-manifest.json` on the floating `catalog` release.
  - A Plugin release (`-Target plugin -PluginId <id>`): reads `plugin.json` metadata (`version`, `adapter_version`, `min_hub_version`, etc.), packages the Plugin ZIP, writes its `.sha256`, creates/uploads the `plugin-<id>-vX.Y.Z` GitHub Release, and updates that Plugin's entry in `release-manifest.json` on the floating `catalog` release.
- Support a `-DryRun` mode that builds, packages, computes SHA-256 digests, and writes the resulting `release-manifest.json` locally without calling `gh` upload commands.

## Testing Decisions

- Good tests verify external behavior through high-level seams rather than mocking internal helper functions or asserting private implementation details.
- **Hub HTTP API seam (primary)**: Test the Hub update service and `/api/hub/updates/*` endpoints through the Flask application factory and test client, backed by a real local loopback HTTP server serving test `release-manifest.json` files and real ZIP archives, and an injected core-updater handoff callback (following the existing pattern of injected lifecycle callbacks in the Hub lifecycle and Plugin install test suites). Verify:
  - Hub version and adapter version reported on `/api/hub/health`.
  - Trusted Local Request enforcement on all mutating update endpoints.
  - Fail-closed rejection of missing, malformed, or mismatched SHA-256 digests.
  - Strict rejection of non-HTTPS or non-allowlisted download URLs.
  - `adapter_version` and `min_hub_version` compatibility gating for Plugin installs and updates.
  - Active Task blocking (`409 Conflict`) for both Hub core and Plugin updates.
  - End-to-end remote Plugin install and upgrade producing a discoverable Plugin on disk and preserving rollback on bad archives.
  - Hub core download, SHA-256 verification, safe staging validation, refusal in non-frozen mode, and handoff invocation in simulated frozen mode.
  - Graceful error handling when the manifest endpoint is unreachable or returns invalid JSON.
- **Detached PowerShell updater seam (OS-level)**: Execute the real Windows updater script in a subprocess against a disposable temporary directory containing a dummy Hub executable, `_internal/` folder, user data directories (`plugins/`, `data/`, `models/`, `runtimes/`, `uploads/`, `outputs/`), and a real short-lived process + local loopback health endpoint. Verify:
  - Waiting for the old process PID to exit before swapping files.
  - Successful replacement of `ToolsHub.exe` and `_internal/` while leaving all user data directories intact.
  - Automatic rollback to the backup copy when the staged executable fails its post-update health check or swap fails.
- **Release script dry-run seam**: Execute the local PowerShell release script in `-DryRun` mode against a temporary output directory to verify archive creation, `.sha256` generation, and valid `release-manifest.json` output without touching live GitHub Releases.
- Prior art: follows the conventions of the existing Hub lifecycle/services tests, Plugin installation tests, and packaged Hub smoke tests.

## Out of Scope

- Cryptographic manifest signing (Ed25519 / Authenticode code signing) and signing key management; integrity relies on HTTPS, allowlisted GitHub Releases URLs, and fail-closed SHA-256 digests.
- GitHub Actions CI/CD release workflows (publishing is handled by the local PowerShell + `gh` CLI script).
- Automatic background downloads, silent self-updates, or automatic restarts without explicit user confirmation.
- A combined "Update All" orchestration button that chains Hub core and multiple Plugin updates into a single transaction.
- Cross-platform (macOS/Linux) self-update support; Windows portable builds are the sole target.
- Delta/binary diff patching; updates transfer full component ZIP archives.

## Further Notes

- Unsigned `ToolsHub.exe` binaries replaced on disk may still trigger Windows Defender or SmartScreen prompts on some machines, the same as manually downloaded portable ZIPs.
- Existing `free_srt` Paxa runtime and model Artifact downloads remain managed inside the Plugin itself under ADR 0002; updating the Plugin via the Hub catalog naturally updates its pinned Artifact definitions.
- Once published, this spec can be broken into incremental implementation tickets (for example: Hub versioning & manifest schema, update service & API, detached Windows updater script, Hub UI updates panel, and local release script).
