---
status: accepted
---

# Centralized Local Security Boundary in Hub

Tools Hub enforces cross-origin mutation protection and default iframe framing headers (`frame-ancestors 'self'`, `X-Frame-Options: SAMEORIGIN`) centrally in `hub/app.py` rather than delegating security enforcement to each Plugin. Privileged `/api/hub/*` routes keep strict same-origin `Origin` plus `X-Tools-Hub: 1`, while all other non-`GET`/`HEAD`/`OPTIONS` Plugin routes enforce loopback `Host`, reject `Sec-Fetch-Site: cross-site`, and require same-origin `Origin` when present. Plugins previously diverged—`image_universal_tools` blocked Hub framing with `DENY` while `free_srt` had no cross-origin guard at all—so centralizing this two-tier boundary protects every current and future Plugin by default without breaking existing Plugin frontends or tests.
