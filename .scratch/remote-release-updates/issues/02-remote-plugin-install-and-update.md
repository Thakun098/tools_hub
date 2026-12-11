# 02: Remote Plugin install and update from release catalog

**What to build:** Enable users to install available catalog Plugins or upgrade already-installed Plugins with one click from the Hub Updates panel. When the user clicks Install or Update on a Plugin, the Hub validates the Trusted Local Request, verifies no Active Task is running, verifies the Plugin is compatible with the running Hub version and `adapter_version`, streams the Plugin ZIP from the allowlisted GitHub Releases URL, enforces fail-closed SHA-256 verification before unpacking, and hands the verified archive to the existing staged Plugin installer (preserving its backup and rollback guarantees and setting restart-required state). The UI displays inline download/install progress, disables incompatible Plugins with an "Update Hub first" notice, preserves existing manual ZIP upload as a local fallback, and prompts the user to restart the Hub after installation.

**Blocked by:** 01: Hub version reporting, release catalog check, and startup update badge

**Status:** resolved

- [x] `POST /api/hub/updates/plugins/<plugin_id>` requires a Trusted Local Request (ADR 0001) and returns `409 Conflict` if any Active Task is running or if another update operation is already in progress.
- [x] Installing or updating a Plugin whose `adapter_version` does not match the running Hub or whose `min_hub_version` exceeds the running Hub version is rejected with a clear message instructing the user to update the Hub core first.
- [x] Plugin archive download rejects non-HTTPS or non-allowlisted URLs and fails closed if the manifest `sha256` is missing, malformed, or does not match the downloaded bytes (ADR 0002).
- [x] Verified Plugin archives are installed via the existing staged Plugin installer so backup, rollback, safe archive extraction limits, and `restart_required` tracking all apply automatically.
- [x] Hub UI provides individual Update buttons for installed Plugins with newer releases and Install buttons for catalog Plugins not yet installed, disables incompatible entries with an "Update Hub first" notice, shows inline progress and error feedback, and prompts to restart on completion.
- [x] Existing manual local Plugin ZIP upload continues to work unchanged.
- [x] HTTP API tests against a local loopback server cover one-click install of a new Plugin, upgrade of an installed Plugin, fail-closed SHA-256 mismatch/missing digest, URL allowlist rejection, `min_hub_version`/`adapter_version` gating, Active Task `409` blocking, and Trusted Local Request enforcement.
