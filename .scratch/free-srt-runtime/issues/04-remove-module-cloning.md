# 04. Remove module cloning and forwarding

Type: task

Status: resolved

Blocked by: 02, 03

## What to build

Have both Hub and standalone FreeSRT construct an explicit Runtime. Remove the temporary bridge, UUID-based module cloning, and forwarding code with no remaining callers.

## Acceptance criteria

- [x] Both entry points construct a Runtime without loading the app module under a generated name.
- [x] Routes and workers use the Runtime directly. Launcher and build imports still resolve.
- [x] Integration checks verify two Hub instances have separate job state, locks, and writable roots.
- [x] Smoke checks verify Hub plugin loading and standalone startup from the Windows portable build.

## Answer

The Hub adapter and standalone entry point construct the same Runtime class. The temporary bridge and UUID module cloning are gone. Explicit Runtime state covers each app's paths, jobs, lock, and tools.

The final checkout passed 102 FreeSRT tests and 27 Hub source tests. A separate packaged smoke passed with a fresh FreeSRT ZIP installed into frozen Hub. A fresh standalone Windows executable served the home page, model listing, and JavaScript. The standalone route list and methods matched the baseline. Two configured standalone instances had independent state and preference files. GPT-6.2 Sol cleared the corrected diff on independent review.
