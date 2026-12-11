# SVG packaged verification ledger

| Experiment | Result | Implication |
| --- | --- | --- |
| Source plugin suite, including embedded/vector SVG API conversion | 30 passed; packaged test skipped pending artifact paths | Engine and adapter work from source. |
| Fresh image engine build and probe | Passed; frozen converter includes current SVG mode validation | New sidecar is built and VTracer is collected. |
| Packaged test with pre-existing dist/ToolsHub/ToolsHub.exe | Failed before conversion; only FreeSRT loaded | Failure is in Hub plugin startup, not SVG conversion. |
| Repeat with plugin status diagnostics | Same failure: cannot import PluginRegistration from frozen hub.plugin_loader | Existing Hub executable predates the adapter API required by the current image plugin. |
| Build current Hub separately at dist/svg-release/ToolsHub; rerun same test with unchanged plugin ZIP | Passed WebP, default embedded SVG, vector SVG downloads, and engine shutdown | Confirms the old Hub artifact caused the startup failure. No Hub source change was needed. |

Hypotheses: stale Hub API; missing plugin archive files; missing VTracer dependency. The first startup error identifies the missing Hub API, before engine startup. Archive integrity, expected adapter files, source API tests, and engine probe do not contradict this explanation. Change only the Hub executable build, then rerun the same packaged test and same plugin ZIP.
