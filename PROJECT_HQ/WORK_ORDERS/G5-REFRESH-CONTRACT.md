# G5 refresh contract (S0 freeze)

Consumers use `autorag.engine.refresh_contract`; all user-facing failures carry message IDs, never inline English text. Source capture includes a completion marker. Publication accepts only complete, validated captures; incomplete pages, credential failures, and over-limit captures preserve prior source content and cursor. A complete empty capture is publishable and removes that source's prior records. A source refresh preserves every other source and its watermark. Cursor, publication, and successful run status commit atomically; replay is idempotent.

`AnswerEntrypoint.prepare` is the G4 handoff. It supplies a pinned generation, principal and effective role scope, ACL version, per-source watermarks, freshness decisions and the cache identity. Authorization occurs before retrieval and cache access/use, then is checked again before release. A changed ACL denies affected evidence and prevents cache write. Cache identity consists of the question, principal, effective role scope, pinned knowledge generation, ACL version, and relevant source watermarks.

| Request/source state | Decision |
| --- | --- |
| `latest` (POC policy OD-05) | Always refuse with `MSG-REF-01` (live confirmation path removed for POC). |
| Historical snapshot with known age `<= max_age_hours` | Allow and label historical with snapshot time and age. |
| Unknown age or age `> max_age_hours` | Block all contribution from that source, including cache and mixed answers; if required, refuse the answer. |

At the exact age boundary, historical is allowed; just over the boundary and unknown age are refused. Restart and warm-cache paths apply the same decisions. A blocked optional source contributes nothing; a blocked required source blocks the answer; empty or all-optional-blocked source selection contributes nothing.

## Known failure classes

- [ ] Unicode/encodings and names-as-data: hidden names must not leak via labels, filenames or HTML.
- [ ] T-SQL dialect: `N''` literals, `AVG` over `CAST DOUBLE`, `SUM(int)` overflow, CI collation, reserved words and dates.
- [ ] Fail-closed: refusal beats guess; unknown `latest` fails closed.
- [ ] Crash/rollback: use real killed processes.
- [ ] Non-vacuous tests: no empty lists; no expected value taken from the product under test; no caught-and-ignored exceptions.
- [ ] Offline: bind `127.0.0.1`, zero egress, per-process guard.
- [ ] OWN-10 zero hard-coded values: every setting appears on the admin settings page with default/recommended/hover; add manual/glossary entries.
- [ ] English-only questions: `MSG-SEM-05`.
- [ ] `privacy.mask_customer_data` default ON.
- [ ] ACL before retrieval.

S0 ownership: Unicode/name sink scan, inherited T-SQL connector regression, freshness vectors and red tests, non-vacuous cases, offline guard design, settings inventory carry-forward, `MSG-SEM-05`, mask default, and ACL-before-retrieval trace. Real-kill boundaries are defined for S-B. Settings UI proof is carried to G8.
