# 01: Include FreeSRT tests in unified test runner

**What to build:** Update the monorepo test runner so the FreeSRT Python test run executes both its scratch suite and its dedicated tests suite alongside the Hub and Image Universal Tools suites, failing the overall run if any test fails.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Running the unified monorepo test runner executes the Hub suite, both FreeSRT Python suites (`scratch` and `tests`), the FreeSRT JavaScript suite, and the Image Universal Tools suite.
- [x] All existing tests across every suite pass under the unified runner.
- [x] A failing test in FreeSRT's dedicated `tests` suite causes the unified runner to exit with a non-zero status code.
