# 01: Hub version reporting, release catalog check, and startup update badge

**What to build:** Deliver the end-to-end update discovery slice across the Hub backend, Hub UI, and HTTP API tests. The Hub exposes its semantic version and supported adapter version on the health endpoint, fetches and caches `release-manifest.json` from the official `Thakun098/tools_hub` GitHub Releases catalog URL (with an offline opt-out and graceful error reporting when offline), compares the manifest against the running Hub and all locally discovered Plugins (including `adapter_version` and `min_hub_version` compatibility), and serves update status and manual refresh endpoints. In the Hub UI, a non-blocking startup check surfaces a subtle update badge in the header whenever the Hub core or any installed Plugin has an update, without auto-downloading or auto-restarting, and opens an Updates panel showing current vs. latest versions, release notes links, compatibility status, and a manual Check Now button.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Hub core defines a single semantic version string and exposes both Hub version and supported `adapter_version` on `/api/hub/health`.
- [x] Hub fetches `release-manifest.json` using HTTPS only, rejecting any URL outside the allowlisted `https://github.com/Thakun098/tools_hub/releases/download/` prefix (while allowing a test-configured base URL in test mode), with bounded response size and short timeout.
- [x] Manifest validation enforces `schema_version` and required metadata fields for Hub core and each Plugin, failing gracefully with clear diagnostics on network errors or invalid JSON.
- [x] Update status categorizes Hub core (up-to-date vs. update-available) and every Plugin (up-to-date, update-available, incompatible with running Hub version or `adapter_version`, or available-to-install from the catalog).
- [x] `GET /api/hub/updates/status` returns cached/current status and `POST /api/hub/updates/check` refreshes the manifest on demand; `POST /api/hub/updates/check` enforces Trusted Local Request protection (ADR 0001).
- [x] An environment opt-out disables the automatic startup check for strictly offline use.
- [x] Hub UI performs a non-blocking update check on startup, renders an update badge only when Hub core or an installed Plugin has an update, and provides an Updates panel with Check Now, last-checked status/errors, Hub core version comparison, and Plugin compatibility notices.
- [x] HTTP API tests against a local loopback test server verify health version reporting, manifest fetching/caching, URL allowlist rejection, compatibility classification, offline error handling, and Trusted Local Request enforcement.
