# Work Orders Index

Preserved work-order scopes, handoffs, briefs, panel reviews, kit policy/map, and run outcomes copied from the temporary work area.

| Work Order / Group | Key Files in `WORK_ORDERS\` | Outcome |
|---|---|---|
| **Kit Read & Cross-check** | `brief-reader.md`, `brief-crosscheck.md`, `brief-challenge.md`, `run-reader/`, `run-luna-direct/`, `run-sol-crosscheck/`, `run-nemotron-challenge*`, `run-astra-challenge*` | ✔ Completed full kit read and challenge |
| **Kit Stamp** | `brief-stamp.md`, `run-stamp-astra/` | ✔ Completed Astra/Sonnet stamp verification |
| **Batch A** | `brief-batchA.md`, `brief-audit-batchA.md`, `run-audit-batchA/` | ✔ Pass (8/8 audit checks; 18 files updated) |
| **Batch B1** | `brief-batchB1.md`, `brief-audit-batchB1.md`, `run-audit-batchB1/` | ✔ Pass (12/12 audit checks; 14 files changed) |
| **Batch B2a (WFM Plugins)** | `WO-B2a-scope.md`, `WO-B2a-handoff.md`, `brief-B2a-*.md`, `panel-A.md`, `panel-B.md`, `run-B2a-panelA*`, `run-B2a-panelB*`, `run-B2a-worker/`, `run-B2a-audit1/`, `run-B2a-challenge/`, `run-B2a-fix1/`, `run-B2a-fix2/`, `run-B2a-reaudit1/`, `run-B2a-reaudit2/` | ✔ Pass after 2 fix rounds (6/6 reaudit checks; 7 files, 81 tests) |
| **Skills Install & Validate** | `brief-skills-validate.md`, `brief-skills-core.md`, `brief-skills-install.md`, `run-skills-validate/`, `run-skills-project/`, `run-skills-install/` | ✔ Completed (8 external skills installed) |
| **Phase-2 Reviews** | `brief-p2-product.md`, `brief-p2-team.md`, `brief-p2-reuse.md`, `run-p2-product/`, `run-p2-team/`, `run-p2-reuse/` | ✔ Completed (B1–B3, M1–M11, N1, role sheet, reuse map) |
| **Kit Map & Usage Policy** | `brief-kitmap.md`, `KIT_FILE_MAP.md`, `KIT_USAGE_POLICY.md`, `run-kitmap/`, `run-kitmap2/`, `run-kitmap3/` | ✔ Completed (237 mapped: 38/149/50; kit copy updated in K1-fix3 to 239: 40/149/50) |
| **Kit Fix K1** | `brief-K1.md`, `brief-K1-audit.md`, `brief-K1-fix1.md`, `brief-K1-fix2.md`, `brief-K1-fix3.md`, `brief-K1-reaudit.md`, `run-K1/`, `run-K1-audit/`, `run-K1-fix1/`, `run-K1-fix2/`, `run-K1-fix3/`, `run-K1-reaudit/` | 21 files (5 new + 16 changed, incl. `OWN-09`); `run-K1-reaudit` failed before `fix3`; `fix3` closed 2 doc findings & passed `unittest` (81 OK) + `check_agent_skills.py` (OK) (`check_review_record.py` not re-run in `fix3`; no post-fix3 re-audit archived) |
| **K2 Core Design Contracts** | `WO-K2-scope.md` (v4), `WO-K2-scope-v2.md`, `WO-K2-scope-v3.md`, `panel-K2.md`, `panel-K2-A.md`, `panel-K2-B.md`, `panel-K2-C.md`, `run-K2-panelA/`, `run-K2-panelB/`, `run-K2v2-A/`, `run-K2v2-B/`, `run-K2v2-C/`, `run-K2v3-A/`, `run-K2v3-B/`, `run-K2v4-A/`, `run-K2v4-B/`, `run-K2v4-B2/` | **IN PROGRESS** — Scope v4 frozen (`9b04a853…`): Panel A (Gemini Neon) `approve`, Panel C (Claude Sonnet) `approve`, Panel B (GPT Sol) re-voting. Earlier: v1 `6eabc851…`, v2 `b52996cd…`, v3 `867531a6…`. |
| **Project HQ** | `brief-HQ.md`, `run-HQ/` | ✔ Initial build audited (`FAIL` → Fix Round 1 applied; checkpoint `hq-fix1`) |
