# 02: Centralized local security boundary and iframe framing

**What to build:** Implement ADR-0001's centralized two-tier Trusted Local Request boundary in the Hub so every mutating request across the Hub and all mounted Plugins is protected against cross-origin browser requests by default, while allowing the Hub to embed every Plugin inside a same-origin iframe. Keep a matching Tier 2 cross-origin guard on FreeSRT standalone mode so running outside the Hub stays protected.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Privileged Hub API mutations continue to require loopback `Host`, HTTP same-origin `Origin`, and the Hub custom header, rejecting requests that omit or mismatch any of them with HTTP 403.
- [x] All other mutating HTTP requests (non-`GET`/`HEAD`/`OPTIONS`) to mounted Plugins require a loopback `Host`, reject `Sec-Fetch-Site: cross-site` with HTTP 403, and reject any present `Origin` header whose scheme/host does not match the request host with HTTP 403.
- [x] Existing FreeSRT and Image Universal Tools web UIs and test suites continue to work without requiring the Hub custom header on Plugin API calls.
- [x] FreeSRT standalone mode applies the same Tier 2 cross-origin guard on mutating requests.
- [x] Image Universal Tools returns `frame-ancestors 'self'` in `Content-Security-Policy` and `X-Frame-Options: SAMEORIGIN`, allowing the Hub to render it inside an iframe while still blocking external origins.
- [x] Hub sets default `X-Frame-Options: SAMEORIGIN` and `frame-ancestors 'self'` when a response does not already specify them.
- [x] Hub HTTP integration tests cover cross-origin rejection on both Hub and mounted Plugins as well as same-origin iframe framing headers.
