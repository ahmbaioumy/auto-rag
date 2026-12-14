**VERDICT: `start_with_conditions`** — G0 may start; resolve the authentication inconsistency before G1 and the share-security issue before enabling Mode B.

Reviewed `62d126c..99c8824` statically. No edits, tests, scripts, or relays. Paths below are relative to the inner kit; ACC/SEM/PUB/OFF mean the corresponding `docs/contracts/*_CONTRACT.md`.

| Item | Result | Evidence |
|---|---|---|
| B1 governance blocker | **RESOLVED** | Active gates/protocol classified ALLOWED: `docs/KIT_FILE_MAP.md:343`, `:345`; positive preflight test: `tests/test_review_record_tiers.py:341`. |
| B2 numerical tolerance | **RESOLVED** | Separate verification tolerances, exact counts, code-rendered numbers and negatives: `SEM:217`, `:220`, `:281`. |
| B3 backup recovery | **RESOLVED** | Separate-custody recovery key, import and clean-host drill: `PUB:119`, `:125`, `:183`. |
| B4 backup egress | **RESOLVED** | SMB transport, pinning/referrals, guard propagation and vectors: `OFF:87`, `:98`, `:172`, `:173`. |
| B5 bootstrap reveal | **RESOLVED** | Owner-only handoff and unauthenticated-client denial: `ACC:118`, `:201`. |
| OWN-14 | Recorded consistently | Model source, approved LAN HTTPS, vault, pre-send ACL and audit: `OFF:34`, `:68`, `:88`. |
| OWN-15 / OD-08 | Consistent deferral; technical defect below | Loopback-only, post-POC modes and open decision: `OFF:121`, `:128`; `docs/OPEN_ITEMS.md:146`. |
| OWN-16 | Consistent | English-only refusal preserves Arabic data: `SEM:228`, `:248`. |
| OWN-17 | Consistent | Masking defaults ON, confirmation before disabling: `ACC:36`; `config/default.yaml:246`. |
| OWN-18 | **Inconsistent** | Local-only decision conflicts with retained `sql_table`: `ACC:22`, `:121`. |
| OWN-19 | Boundary recorded; Check 12 incomplete | POC locked `single_pc`: `OFF:24`, `:66`; checker defect below. |
| Discovery D1–D6 | **Closed by specification or explicit deferral** | D1 `OFF:121`; D2 `SEM:48`; D3 `ACC:146`; D4 `ACC:145`; D5 `SEM:225`; D6 `SEM:248`. D1 inherits Mode B defect. |

**NEW defects**

- **[major] Mode B bypasses combined DENY rules.** `PUB:138` publishes per-role snapshots directly readable through NTFS. A user holding both an ALLOW role and a DENY role can read the ALLOW snapshot outside the app—for example, restricted admin `bob` in `ACC:187`. **Fix:** publish snapshots for effective permission sets after all DENYs, map Windows identities to those sets, or keep Mode B disabled.

- **[major] Local-only authentication remains selectable as database authentication.** `ACC:22`, `:121` and `config/config.schema.yaml:191` retain `sql_table`, contradicting `docs/OWNER_DECISIONS.md:20`. **Fix:** lock product authentication to `local`; explicitly isolate any legacy fixture adapter.

- **[minor] Check 12 overstates its coverage.** `docs/contracts/CHECKS.md:123` scans only contract Markdown and skips any line containing `post-POC`; it cannot reject an IT-dependent work order as promised by `ENFORCEMENT.md:99`. **Fix:** inspect the submitted work order/proof scope, use explicit scope markers, and add a negative case outside the contracts directory.