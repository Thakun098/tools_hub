# Tools Hub

Tools Hub is a local-first desktop workspace that hosts isolated, separately packaged utility plugins inside a single browser-based shell.

## Language

**Hub**:
The local host application that discovers, frames, and manages plugins, storage, logs, and process lifecycle.
_Avoid_: Shell, server, host app

**Plugin**:
An isolated, separately packaged tool mounted under its own URL prefix and rendered inside the Hub.
_Avoid_: Module, extension, add-on

**Trusted Local Request**:
A same-origin loopback request originating from the Hub or an embedded Plugin rather than an external website.
_Avoid_: Authorized request, internal request

**Artifact**:
A downloadable runtime or AI model archive fetched on demand by a Plugin and verified against a pinned SHA-256 digest before installation.
_Avoid_: Asset, bundle, weight file

**Active Task**:
An in-progress Plugin operation registered with the Hub that blocks non-forced restart, shutdown, uninstall, and storage cleanup.
_Avoid_: Running job, background worker
