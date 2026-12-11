# 01. Run the subtitle editor on an explicit Runtime

Type: task

Status: resolved

Blocked by: None

## What to build

Use an explicit Runtime for the FreeSRT subtitle editor in Hub and standalone mode. Keep a temporary bridge to the existing job state for callers that have yet to migrate.

## Acceptance criteria

- [x] Save, reset, and backup recovery work through the existing editor routes in both launch modes.
- [x] Save still validates SRT before writing. Reset still restores the preserved original. Recovery still creates a completed job without source media.
- [x] A recovered job is visible to existing callers in the same app instance. The bridge shares the same registries and lock within that instance.
- [x] Two configured app instances have separate job state and writable roots.

## Answer

The editor uses the explicit Runtime for writable paths and job state. Legacy routes share its registries and lock during migration. The isolated implementation passed 81 standalone tests and the 3 Hub integration and isolation tests.
