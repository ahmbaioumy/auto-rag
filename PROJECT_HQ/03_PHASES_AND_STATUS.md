# Phases and Status

## Current Roadmap Phases

| Phase | Description | Status | Notes |
|---|---|---|---|
| 1 | Skills installation (8 project skills) | ✔ Done | Installed to `.claude\skills\` with `SOURCE.txt` |
| 2 | Kit review (product, team, reuse) | ✔ Done | Produced B1–B3, M1–M11, N1, role sheet, reuse map |
| 3 | K1 kit fixes | ✔ Done | 20 files + `OWN-09` Tier-S; 81 tests passing |
| 4 | K2 core design contracts (`WO-K2`) | **IN PROGRESS** | Scope v1 rejected by panel B (GPT Sol) with 6 required changes (panel A `approve_with_changes`); revision pending |
| 5 | G0 inventory & environment proof | Not started | Blocked on K2 design contracts closure |
| 6 | G1+ core build & subsequent gates | Not started | Follows G0–G10 sequence |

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
