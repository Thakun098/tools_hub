# 05: Local PowerShell release and catalog publishing script

**What to build:** Deliver the local maintainer PowerShell release script using the `gh` CLI so publishing a Hub core release or any Plugin release and updating the floating `catalog` manifest is a single repeatable command. For Hub core (`-Target hub -Version X.Y.Z`), the script stamps/verifies the Hub version, runs the clean portable build, packages a core ZIP containing only `ToolsHub.exe` and `_internal/`, generates its `.sha256` sidecar, creates or updates the `vX.Y.Z` GitHub Release, and updates `release-manifest.json` on the floating `catalog` release. For a Plugin (`-Target plugin -PluginId <id>`), the script reads Plugin metadata (`version`, `adapter_version`, `min_hub_version`, name, description, icon), packages the Plugin ZIP, generates its `.sha256` sidecar, publishes `plugin-<id>-vX.Y.Z`, and updates that Plugin's entry in `release-manifest.json` on the `catalog` release. A `-DryRun` mode produces the archives, `.sha256` files, and updated `release-manifest.json` locally without invoking `gh` uploads.

**Blocked by:** 01: Hub version reporting, release catalog check, and startup update badge

**Status:** resolved

- [x] Running the release script for Hub core builds a clean portable bundle with the requested semantic version, packages a ZIP containing only `ToolsHub.exe` and `_internal/`, and generates a matching `.sha256` sidecar file.
- [x] Running the release script for a Plugin reads its manifest metadata, packages the Plugin ZIP, and generates a matching `.sha256` sidecar file.
- [x] Publishing creates or updates the component GitHub Release (`vX.Y.Z` or `plugin-<id>-vX.Y.Z`) via `gh` CLI and updates the corresponding entry in `release-manifest.json` on the floating `catalog` release without clobbering other entries.
- [x] Generated `release-manifest.json` conforms strictly to the schema validated by the Hub update service (including `schema_version`, allowlisted GitHub Releases download URLs, exact SHA-256 digests, sizes, versions, `adapter_version`, and `min_hub_version`).
- [x] `-DryRun` mode runs end-to-end into a local output directory without making any `gh` write calls, and automated tests execute `-DryRun` to verify archive contents, `.sha256` digests, and manifest validity.
