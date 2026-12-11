# 06: Reject non-finite storage cleanup ages

**What to build:** Validate `max_age_hours` in Hub storage cleanup to reject non-finite floating-point values (`NaN`, `Infinity`, `-Infinity`) with a clear HTTP 400 validation error so malformed requests can never bypass the age threshold and delete recent files.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Hub storage cleanup rejects `NaN`, `Infinity`, and `-Infinity` for `max_age_hours` with a validation error and HTTP 400 response without deleting any files.
- [x] Valid finite non-negative numbers (including `0`) continue to behave identically to before.
- [x] Hub API tests verify that `NaN` and infinite `max_age_hours` payloads return HTTP 400 and leave recent uploads and outputs intact.
