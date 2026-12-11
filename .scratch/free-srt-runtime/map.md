# FreeSRT Runtime

## Notes

Move FreeSRT from module globals to an explicit per-instance Runtime. Keep the editor, transcription and downloads, and video rendering working in both standalone and Hub mode throughout the migration.

| Ticket | Blocked by |
| --- | --- |
| [01. Run the subtitle editor on an explicit Runtime](issues/01-subtitle-editor-runtime.md) | None |
| [02. Move transcription and downloads onto the Runtime](issues/02-transcription-and-downloads-runtime.md) | 01 |
| [03. Move video rendering onto the Runtime](issues/03-video-rendering-runtime.md) | 01 |
| [04. Remove module cloning and forwarding](issues/04-remove-module-cloning.md) | 02, 03 |

## Decisions so far

- [01](issues/01-subtitle-editor-runtime.md) verified that the editor and legacy routes share one Runtime's job state and lock. Standalone and Hub checks passed.
- [02](issues/02-transcription-and-downloads-runtime.md) and [03](issues/03-video-rendering-runtime.md) migrated transcription, downloads, and video onto the same Runtime. The combined snapshot passed standalone and Hub checks.
- [04](issues/04-remove-module-cloning.md) removed the module clones and temporary bridge. Both Windows package smoke tests and both source suites passed.
- Migrate the editor first. During migration, legacy and migrated callers share one set of job registries and one lock per app instance.
- Transcription and video can migrate independently once the editor slice lands.
- Preserve launcher and build imports. Cue-rule parity and the Job registry redesign are outside this effort.

