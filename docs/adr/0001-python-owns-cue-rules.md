# Python owns cue rules; the editor never re-implements them

FreeSRT's SRT parsing, display length, break points, cue issues and style limits live only in the Python `freesrt` package. The browser editor sends cues as JSON and asks the server to split and check them (`POST /api/cues/split`, `POST /api/cues/check`); it keeps only timestamp formatting for its input boxes.

## Considered Options

- **Ship the rules to JavaScript** (constants plus `Intl.Segmenter`) so splits and checks run without a request. Rejected: it is how the rules drifted before. `Intl.Segmenter` and the vendored PyThaiNLP dictionary disagree on Thai word ends and grapheme counts, and every fix had to land twice with no test tying the copies together.

## Consequences

Issue badges lag typing by a short debounce, and a manual split waits for one local request. Both run on the loopback interface, so the delay is a few milliseconds plus the debounce.
