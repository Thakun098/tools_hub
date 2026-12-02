# Tools Hub

A local launcher that loads tool plugins. FreeSRT, the subtitle plugin, holds most of the domain language below.

## FreeSRT subtitles

**Cue**:
One subtitle event: a start time, an end time and the text shown between them.
_Avoid_: Line, block, segment, entry

**Fragment**:
A piece of a cue produced when one transcribed cue is too long or too slow to read and is cut into several cues.
_Avoid_: Chunk, sub-cue

**Display length**:
The number of visible characters a reader sees in a cue, counted in grapheme clusters and ignoring whitespace. A Thai consonant with its vowel and tone marks counts as one.
_Avoid_: Character count, string length

**Break point**:
A place between two grapheme clusters where a cue may be cut into fragments or wrapped onto a new line, ranked by how natural it reads (sentence end, phrase end, space, script change, Thai word end).
_Avoid_: Split index, cut

**Line wrap**:
The placement of a line break inside one cue so it shows as at most two lines.

**Manual split**:
An editor action that cuts one cue into two cues at a break point near the caret or the playback position.

**Cue issue**:
A rule a cue breaks that the editor reports, as an error (the cue cannot be saved) or a warning (it reads badly).
_Avoid_: Problem, lint

**Original subtitles**:
The cues as transcription first produced them, kept so the editor can reset to them.

**Subtitle style**:
How cues look when burned into a video: font, size, outline, background, shadow, position and vertical margin.

**Style limits**:
The allowed range and default of each numeric subtitle style value.
