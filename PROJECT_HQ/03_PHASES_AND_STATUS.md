# Phases and Status

## Current Roadmap Phases

| Phase | Description | Status | Notes |
|---|---|---|---|
| 1 | Skills installation (8 project skills) | ✔ Done | Installed to `.claude\skills\` with `SOURCE.txt` |
| 2 | Kit review (product, team, reuse) | ✔ Done | Produced B1–B3, M1–M11, N1, role sheet, reuse map |
| 3 | K1 kit fixes | ✔ Done | 21 files (5 new + 16 changed, incl. `OWN-09`); `fix3` passed 81 tests + `check_agent_skills.py` (`check_review_record.py` not re-run in `fix3`; no post-fix3 re-audit archived) |
| 4 | K2 core design contracts (`WO-K2`) | ✔ **CLOSED** (2026-12-14, owner order) | Scope v4 built (`472be51`, `efaba9c`, `859472b`); final audit and final challenge (Gemini Neon, `WORK_ORDERS\HQ-final-audit.md`, `final-challenge.md`) fixed in `setup-final-fix` and `challenge-fix`. `client_proxy` and `area_manager` are recorded as covered by the final challenge plus `challenge-fix` (owner order); the round-3 re-audit by the strong auditors was not run. |
| 5 | G0 inventory & environment proof | ✔ **CLOSED** (exit stamp commit `7ff5eec`, `G0-EXIT-STAMP.md`) | Plan `WO-G0-plan.md` (`29dcb14e…`) stamped 2026-12-15; dev PC only, standard user (`OWN-19`), SQL disabled |
| 6 | G1 local model + DB connectors | ✔ **CLOSED** 2026-12-15 (exit stamp commit `aaa50b1`, `WO-G1-SQL-STAMP.md`) | G1 EXIT PASS (`OWNER-SQL-02` carried: company network); CI green |
| 7 | G2+ core build & subsequent gates | G2 **CLOSED (2026-12-16, exit stamp)**; G3 EXIT PASS (2026-12-22, G3-EXIT-STAMP.md); the `2b0e2ac` stamp was not effective: CI 50957616683 failed (intermittent live-reader lock wait); G3 closes on the green CI, at the first attempt, of the new final commit | Follows G0–G10 sequence |

**G0 plan stamped — execution authorized ([WO-G0-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md), 2026-12-15, plan SHA-256 `29dcb14e…`; prior start stamp [12_START_STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/12_START_STAMP.md), commit `99c8824`, GO with conditions C1–C4).** `OD-01..OD-07` are resolved (`OD-07` firewall is `post-POC`); `OWN-11..OWN-19` are recorded; `OWN-19` locks the POC to `single_pc` with **zero IT / PC-admin requirements** (standard-user `psutil`/audit/socket-guard proofs only; `OWN-15` shared-PC modes and `OD-08` stay designed-for / `post-POC`, due before P4 Stage 2). Conditions C1–C4 and re-check minors (`OI-34`) are tracked in `I\docs\OPEN_ITEMS.md`. Next: execute `WO-G0` on the dev PC only (standard user `OWN-19`, one-time downloads into `autorag_staging` only, SQL product connectivity disabled).

**Current status (2026-12-15):** G0 CLOSED (exit stamp commit `7ff5eec`, [G0-EXIT-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EXIT-STAMP.md)). G1 CLOSED ("G1 EXIT PASS (OWNER-SQL-02 carried: company network)", exit stamp in [WO-G1-SQL-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G1-SQL-STAMP.md), commit `aaa50b1`, CI green). Carried item `OWNER-SQL-02` (company-network TLS) stays open and locked. G2 CLOSED (2026-12-16, exit stamp in [WO-G2-DISC-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G2-DISC-STAMP.md)); G3 EXIT PASS (2026-12-22, G3-EXIT-STAMP.md); the `2b0e2ac` stamp was not effective: CI 50957616683 failed (intermittent live-reader lock wait); G3 closes on the green CI, at the first attempt, of the new final commit.

### K2 History (`WO-K2`, 2026-12-14; evidence in `WORK_ORDERS\INDEX.md`)
- **Scope:** v1 `6eabc851…` -> v2 `b52996cd…` -> v3 `867531a6…` -> v4 `9b04a853…` (frozen). v4 votes: A Gemini Neon approve, B GPT Sol approve (first try was an incomplete review, see `WORK_ORDERS\K2-panel-v4-votes.md`), C Claude Sonnet approve.
- **Build:** `472be51` (`K2-contracts`, worker agy Hydrogen); validator pass.
- **Audit round 1:** GPT Sol FAIL (5 blockers, 6 majors); Claude Sonnet FAIL (9 majors). **Fix1** `efaba9c`; fresh Hydrogen validator PASS.
- **Re-audit:** Claude Sonnet FAIL (4 majors); Gemini Neon (emergency same-family exception) FAIL (2 majors).
- **Fix2** `859472b`: worker reports 11/11 `CHECKS.md` checks, 82 vectors, 84 config rows with 0 code-only, 81 tests OK (worker report only; not independently re-verified).
- **Not run (closed by owner order):** round-3 re-audit (quota / usage gate); `client_proxy` and `area_manager` recorded as covered by `final-challenge.md` + `challenge-fix` (owner order 2026-12-14).
- **Git commits so far:** `be29099` baseline, `d4953bd` hq-fix1, `472be51` K2-contracts, `efaba9c` K2-fix1, `859472b` K2-fix2, `29cc413` setup-pending-batch, `6914dbc` kit-restamp-2026-12-14, `a6e84d3` setup-final-fix, `361cda9` challenge-fix, `62d126c` prestart-record, `221e3bb` stamp-fix, `99c8824` own19-zero-it-poc, then `START-STAMP-G0` (tag `start-stamp-g0`; see `git log`).
- **Start-stamp decision (Opus PM, `12_START_STAMP.md`):** **GO for G0 (with conditions C1–C4)**. Independent validator `PASS` (`run-start-validate2.md`); Auditors A & B re-checks both `start_with_conditions` (`run-start-recheck-A.md`, `run-start-recheck-B.md`). Build readiness: **G0 authorized — start stamp given**.
- **Final challenge (Gemini Neon, `WORK_ORDERS\final-challenge.md`):** `proceed_with_changes` (5 blockers, 3 majors); all fixed in `challenge-fix`.
- **Setup batch (2026-12-14, owner order, one round, no review):** launcher GPT 40% gate, K2 archive, HQ status update, `11_TOKEN_FLOW.md` (proposed), review-record checker (Tier-S, skills/sources, OWN-10). Full re-audit of the project base comes later.

### Owner Decisions (`OD-01..OD-07` Resolved; `OD-08` Open `post-POC` Before P4 Stage 2)
Source: `I\docs\OPEN_ITEMS.md` and `I\docs\OWNER_DECISIONS.md` (`OWN-11..OWN-19`).

| ID | Question (short) | Resolution | Status |
|---|---|---|---|
| `OD-01` | Index DB free-text columns (notes/comments)? | Per-source admin setting (`sources.index_db_free_text`), default OFF (`false`); privacy warning + ACL scope + retention/deletion rules required; ON for synthetic dev tests | Resolved |
| `OD-02` | Named pilot users and measurable exit criteria per P4 stage? | Decided at G10; PM proposes measurable criteria (answer accuracy, correct refusals, admin tasks done without help) for owner sign-off | Resolved |
| `OD-03` | Always-on host for scheduled refresh? | **Resolved by `OWN-11` / `OWN-15`:** `refresh.host_mode` setting; default `catch_up_on_wake` for `single_pc`, recommended `always_on_host` for shared PC | Resolved |
| `OD-04` | MS ODBC 17/18 (`pyodbc`) vs `pymssql 2.4.8` SQL auth? | `pymssql` SQL user/password, no IT install | Resolved |
| `OD-05` | Snapshot-bounded access up to `max_age_hours` or refuse? | Snapshot-bounded access up to `max_age_hours`, then blocked; `"latest"` always refused | Resolved |
| `OD-06` | Off-box backup and `revocation_ledger.jsonl` location & encryption? | Company network folder with app-level AEAD encryption (DPAPI + separate-custody offline recovery key per `B3`); share host on LAN egress allow-list; queue + warn if unreachable, NEVER fall back to unencrypted local copy | Resolved |
| `OD-07` | IT-managed Windows Firewall outbound block rules? | Strictly `post-POC` (`OWN-19`: optional, decided at company rollout Stage 2+); zero IT/admin tools in POC; standard-user app egress guard + `psutil` + audit logs always on | Resolved (`post-POC`) |
| `OD-08` | Shared-PC user access mode (Remote Desktop vs Run-from-share)? | **OPEN (`post-POC`, Owner + IT, before P4 Stage 2):** POC is `single_pc` only (`OWN-19`, zero IT); core is host-neutral; `post-POC` IT selects Mode A (`shared_pc_remote_desktop`, preferred) or Mode B (`shared_pc_run_from_share`, IT NTFS role folders) via `app.deployment_mode` | Open (`post-POC`, before P4 Stage 2) |

### Completed Earlier Batches (2026-12-14)
- **Batch A:** ✔ Done — 18 files updated (P1–P4, hardware, `refresh.*` schema, `check_review_record.py`, skills).
- **Batch B1:** ✔ Done — 14 changed files (plugin contract alignment, `PRD.md` 198/11 settings recount, `CORE-FRESH-01` harness, `test_upstream_regressions.py`).
- **Batch B2a:** ✔ Done — 7 files, 3 `contact_center_wfm` plugins (`erlang_c`, `driver_decomposition`, `backlog_flow`), 81 unit tests passing after 2 fix rounds (owner override: B2 before G0).

## Evidence Gates G0–G10

Source: `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md`.

| Gate | One-Line Purpose | Status |
|---|---|---|
| **G0** Environment & dependencies | Standard-user, offline-ready development proof repeatable on target Windows baseline. | CLOSED (`7ff5eec`) |
| **G1** Local model + DB connectors | User selects an existing local model and connects a read-only source; no model DB credentials. | CLOSED 2026-12-15 (`aaa50b1`; `OWNER-SQL-02` carried) |
| **G2** Automatic data discovery | Nontechnical owner can inspect discovered tables, columns, keys, comments, views, and safe samples. | CLOSED (2026-12-16, exit stamp) |
| **G3** Knowledge layer | Independently versioned company knowledge preserves source, scope, effective date, grain, and authority. | G3: exit pending; the `2b0e2ac` stamp was not effective: CI 50957616683 failed (intermittent live-reader lock wait); G3 closes on the green CI, at the first attempt, of the new final commit (`wo-g3-waitfix-evidence-15-stamp`) |
| **G4** QA answers | Answers use the right path (metric/SQL, identifier, text, or mixed) and show permitted evidence. | Not started |
| **G5** Refresh | Authorized source inserts, updates, deletes, and ACL changes become visible; "latest" fails closed if unknown. | Not started |
| **G6** PDF/Excel/hybrid | Users can retrieve precise document spans/tables alongside structured data. | Not started |
| **G7** Speed & accuracy | Measured, fair comparison shows useful response quality and latency under identical evidence. | Not started |
| **G8** Simple English UI | Nontechnical user can connect, test, build, and ask with visible status and citations (human-only usability study). | Not started |
| **G9** Security & scaling | Access controls, resource limits, and failure behavior are proven at defined test scale. | Not started |
| **G10** Portable package & pilot | Standard user can launch an offline package and complete a bounded, owner-approved pilot (per P4 stage). | Not started |
