---
name: web-reader-local
description: "Use for the Web Reader: login recording, crawling, path recording and local-only browsing."
---

# Web Reader (local network only)

**Deferred (D17): built after gate G4, in the product phases.** This skill is the specification to follow then; do not build it during G0-G4.

- Playwright with bundled Chromium; no browser download at run time.
- Before opening any address, check it against the network allow-list; refuse internet addresses with a plain message (UAT-24).
- Login recorder: open a visible window, record the admin's steps, store them; credentials encrypted.
- Crawl: same site only, depth and page limit from config, include/exclude paths, pause between pages.
- Never click elements whose text or role matches `web_reader.blocked_click_words`; never submit forms except the recorded login.
- Extract: page text, HTML tables to rows, downloadable CSV/Excel; save screenshot per page when enabled.
- Layout change: if a recorded step fails, stop safely and raise a Re-record alert.
- Test only against `poc/mock_website/mock_intranet.py` in the POC.
- Resolve every host name and check the resolved address against the allow-list; check every redirect target; at most `web_reader.max_redirects`; only `allowed_schemes`; never javascript:, data: or file:; download type and size limits (S13).
- Downloads go to the encrypted temp folder and are deleted after parsing (S14).
