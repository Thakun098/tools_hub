# Issue tracker: Local Markdown

Issues and specs live as Markdown files under `.scratch/`.

## Conventions

- Use one directory per feature at `.scratch/<feature-slug>/`.
- Write the spec to `spec.md` and each implementation ticket to its own `issues/<NN>-<slug>.md` file, numbered from `01`.
- Record triage state on a `Status:` line near the top of each ticket. See [triage labels](triage-labels.md).
- Append comments under `## Comments` at the end of the ticket.

## Tracker operations

- When a skill says to publish, write the spec or ticket to its local path. Create the feature directory if needed.
- When a skill says to fetch a ticket, read the referenced file and its comments.

## Wayfinding and dependencies

- Write the wayfinder map to `.scratch/<feature-slug>/map.md` and link its child tickets.
- Record each child's `Type:` as `research`, `prototype`, `grilling`, or `task`.
- List blocker numbers on a `Blocked by:` line near the top of the ticket. Use `None` for a ticket without blockers.
- Select the first open, unclaimed ticket in number order whose blockers are all `resolved`. Set its status to `claimed` before starting.
- To resolve a ticket, record the answer and evidence under `## Answer`, set its status to `resolved`, and add a decision summary and ticket link to the map.
