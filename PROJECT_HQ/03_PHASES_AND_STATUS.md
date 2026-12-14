# Phases and Status

## Current Roadmap Phases

| Phase | Description | Status | Notes |
|---|---|---|---|
| 1 | Skills installation (8 project skills) | ✔ Done | Installed to `.claude\skills\` with `SOURCE.txt` |
| 2 | Kit review (product, team, reuse) | ✔ Done | Produced B1–B3, M1–M11, N1, role sheet, reuse map |
| 3 | K1 kit fixes | ✔ Done | 21 files (5 new + 16 changed, incl. `OWN-09`); `fix3` passed 81 tests + `check_agent_skills.py` (`check_review_record.py` not re-run in `fix3`; no post-fix3 re-audit archived) |
| 4 | K2 core design contracts (`WO-K2`) | ✔ **CLOSED** (2026-12-14, owner order) | Scope v4 built (`472be51`, `efaba9c`, `859472b`); final audit and final challenge (Gemini Neon, `WORK_ORDERS\HQ-final-audit.md`, `final-challenge.md`) fixed in `setup-final-fix` and `challenge-fix`. `client_proxy` and `area_manager` are recorded as covered by the final challenge plus `challenge-fix` (owner order); the round-3 re-audit by the strong auditors was not run. |
| 5 | G0 inventory & environment proof | Not started | Next, awaiting start stamp |
| 6 | G1+ core build & subsequent gates | Not started | Follows G0–G10 sequence |

**Setup complete; G0 next (awaiting start stamp).** All owner decisions `OD-01..OD-07` are now resolved (no open owner decisions remain); `OWN-11`, `OWN-12`, and `OWN-13` are recorded. Remaining before G0 starts: `12_START_CHECKLIST.md` start stamp (skill-based validation) and frozen `WO-G0` scope packet (naming the product-code root and both target PCs). Re-verification of the post-challenge contracts is part of the later full HQ re-audit.

### K2 History (`WO-K2`, 2026-12-14; evidence in `WORK_ORDERS\INDEX.md`)
- **Scope:** v1 `6eabc851…` -> v2 `b52996cd…` -> v3 `867531a6…` -> v4 `9b04a853…` (frozen). v4 votes: A Gemini Neon approve, B GPT Sol approve (first try was an incomplete review, see `WORK_ORDERS\K2-panel-v4-votes.md`), C Claude Sonnet approve.
- **Build:** `472be51` (`K2-contracts`, worker agy Hydrogen); validator pass.
- **Audit round 1:** GPT Sol FAIL (5 blockers, 6 majors); Claude Sonnet FAIL (9 majors). **Fix1** `efaba9c`; fresh Hydrogen validator PASS.
- **Re-audit:** Claude Sonnet FAIL (4 majors); Gemini Neon (emergency same-family exception) FAIL (2 majors).
- **Fix2** `859472b`: worker reports 11/11 `CHECKS.md` checks, 82 vectors, 84 config rows with 0 code-only, 81 tests OK (worker report only; not independently re-verified).
- **Not run:** round-3 re-audit (quota / usage gate); challenger; client_proxy; area_manager.
- **Git commits so far:** `be29099` baseline, `d4953bd` hq-fix1, `472be51` K2-contracts, `efaba9c` K2-fix1, `859472b` K2-fix2, `29cc413` setup-pending-batch, `6914dbc` kit-restamp-2026-12-14, `a6e84d3` setup-final-fix, then `challenge-fix` (see `git log`).
- **Final setup audit (Gemini Neon, `WORK_ORDERS\HQ-final-audit.md`):** FAIL on `6914dbc` (8 majors, 6 minors, plus G0/G1 readiness list); all fixed in `setup-final-fix`; no re-audit run yet. Build readiness: still HOLD (K2 challenger/client_proxy/area_manager, owner decisions `OD-04` and `11_TOKEN_FLOW.md`, frozen `WO-G0` scope are open).
- **Final challenge (Gemini Neon, `WORK_ORDERS\final-challenge.md`):** `proceed_with_changes` (5 blockers, 3 majors); all fixed in `challenge-fix`.
- **Setup batch (2026-12-14, owner order, one round, no review):** launcher GPT 40% gate, K2 archive, HQ status update, `11_TOKEN_FLOW.md` (proposed), review-record checker (Tier-S, skills/sources, OWN-10). Full re-audit of the project base comes later.

### Owner Decisions (`OD-01..OD-07` — All Resolved 2026-12-14)
Source: `I\docs\OPEN_ITEMS.md` and `I\docs\OWNER_DECISIONS.md` (`OWN-11..OWN-13`). Zero open owner decisions remain.

| ID | Question (short) | Resolution (2026-12-14) | Status |
|---|---|---|---|
| `OD-01` | Index DB free-text columns (notes/comments)? | Per-source admin setting (`sources.index_db_free_text`), default OFF (`false`); privacy warning + ACL scope + retention/deletion rules required; ON for synthetic dev tests | Resolved |
| `OD-02` | Named pilot users and measurable exit criteria per P4 stage? | Decided at G10; PM proposes measurable criteria (answer accuracy, correct refusals, admin tasks done without help) for owner sign-off | Resolved |
| `OD-03` | Always-on host for scheduled refresh? | **Resolved by `OWN-11`:** `refresh.host_mode` setting; default `catch_up_on_wake`, option `always_on_host` | Resolved |
| `OD-04` | MS ODBC 17/18 (`pyodbc`) vs `pymssql 2.4.8` SQL auth? | `pymssql` SQL user/password, no IT install | Resolved |
| `OD-05` | Snapshot-bounded access up to `max_age_hours` or refuse? | Snapshot-bounded access up to `max_age_hours`, then blocked; `"latest"` always refused | Resolved |
| `OD-06` | Off-box backup and `revocation_ledger.jsonl` location & encryption? | Company network folder with app-level AEAD encryption (key in Windows vault/DPAPI); share host on LAN egress allow-list; queue + warn if unreachable, NEVER fall back to unencrypted local copy | Resolved |
| `OD-07` | IT-managed Windows Firewall outbound block rules? | Optional, decided at company rollout (Stage 2+); app's own egress guard always on | Resolved |

### Completed Earlier Batches (2026-12-14)
- **Batch A:** ✔ Done — 18 files updated (P1–P4, hardware, `refresh.*` schema, `check_review_record.py`, skills).
- **Batch B1:** ✔ Done — 14 changed files (plugin contract alignment, `PRD.md` 198/11 settings recount, `CORE-FRESH-01` harness, `test_upstream_regressions.py`).
- **Batch B2a:** ✔ Done — 7 files, 3 `contact_center_wfm` plugins (`erlang_c`, `driver_decomposition`, `backlog_flow`), 81 unit tests passing after 2 fix rounds (owner override: B2 before G0).

## Evidence Gates G0–G10

Source: `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md`.

| Gate | One-Line Purpose | Status |
|---|---|---|
| **G0** Environment & dependencies | Standard-user, offline-ready development proof repeatable on target Windows baseline. | Not started |
| **G1** Local model + DB connectors | User selects an existing local model and connects a read-only source; no model DB credentials. | Not started |
| **G2** Automatic data discovery | Nontechnical owner can inspect discovered tables, columns, keys, comments, views, and safe samples. | Not started |
| **G3** Knowledge layer | Independently versioned company knowledge preserves source, scope, effective date, grain, and authority. | Not started |
| **G4** QA answers | Answers use the right path (metric/SQL, identifier, text, or mixed) and show permitted evidence. | Not started |
| **G5** Refresh | Authorized source inserts, updates, deletes, and ACL changes become visible; "latest" fails closed if unknown. | Not started |
| **G6** PDF/Excel/hybrid | Users can retrieve precise document spans/tables alongside structured data. | Not started |
| **G7** Speed & accuracy | Measured, fair comparison shows useful response quality and latency under identical evidence. | Not started |
| **G8** Simple English UI | Nontechnical user can connect, test, build, and ask with visible status and citations (human-only usability study). | Not started |
| **G9** Security & scaling | Access controls, resource limits, and failure behavior are proven at defined test scale. | Not started |
| **G10** Portable package & pilot | Standard user can launch an offline package and complete a bounded, owner-approved pilot (per P4 stage). | Not started |
