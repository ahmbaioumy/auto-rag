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
| **K2 scope (`WO-K2`, v1-v4)** | `WO-K2-scope.md` (v4), `WO-K2-scope-v2.md`, `WO-K2-scope-v3.md`, `panel-K2*.md`, `K2-panel-v4-votes.md`, `run-K2-panelA/`, `run-K2-panelB/`, `run-K2v2-A/B/C/`, `run-K2v3-A/B/`, `run-K2v4-A/`, `run-K2v4-B/`, `run-K2v4-B2/` | ✔ v4 (`9b04a853…`) approved by A Neon, B Sol, C Sonnet. Hashes: v1 `6eabc851…`, v2 `b52996cd…`, v3 `867531a6…`. B's first v4 run was an incomplete reject (no-commands ban), re-run approved; C has no archived run |
| **K2 build** | `brief-K2-worker.md`, `K2-worker-report.md`, `run-K2-work/` | ✔ Built (agy Hydrogen), commit `472be51` (`K2-contracts`) |
| **K2 validate (round 1)** | `brief-K2-validate.md`, `K2-validator-report.md`, `run-K2-validate/` | ✔ PASS on `472be51` |
| **K2 audit round 1** | `brief-K2-audit.md`, `K2-audit-gpt.md`, `K2-audit-claude.md`, `run-K2-auditGPT/` | ✘ GPT Sol FAIL (5 blockers, 6 majors); Claude Sonnet FAIL (9 majors) (Sonnet report only; no run folder archived) |
| **K2 fix1** | `brief-K2-fix1.md`, `K2-fix1-report.md`, `run-K2-fix1/` | ✔ Commit `efaba9c` (`K2-fix1`); worker reports 10 checks + 81 tests + `check_agent_skills.py` |
| **K2 validate (round 2)** | `K2-validator2-report.md`, `run-K2-validate2/` | ✔ PASS on `efaba9c` (fresh Hydrogen) |
| **K2 re-audit** | `brief-K2-reaudit.md`, `K2-reaudit-claude.md`, `K2-reaudit-neon.md`, `run-K2-reauditN/`, `run-K2-reauditX/` | ✘ Sonnet FAIL (4 majors N-1..N-4); Neon (emergency same-family) FAIL (2 majors). `run-K2-reauditX` (Sol) produced no verdict (usage gate line missing in brief) |
| **K2 fix2** | `brief-K2-fix2.md`, `K2-fix2-report.md`, `run-K2-fix2/` | ✔ Commit `859472b` (`K2-fix2`); worker reports 11/11 `CHECKS.md`, 82 vectors, 84 config rows (0 code-only), 81 tests OK |
| **K2 re-audit round 3** | `brief-K2-reaudit3.md`, `K2-reaudit3-neon.md`, `run-K2-reaudit3/` | ⏸ Not completed by the strong auditors (closed by owner order, see Final challenge row): Neon limited, Sol attempt 2 blocked (usage gate line missing). Challenger, client_proxy, area_manager not run. K2 status: built, final checks deferred to the HQ full re-audit by owner order |
| **Project HQ + audits** | `brief-HQ.md`, `run-HQ/`, `run-HQ-audit/`, `run-HQ-audit2/`, `hq-audit-findings.md`, `run-HQ-fix1/` | ✔ Built; audit 1 `FAIL` (5 major, 3 minor); fix1 commit `d4953bd` (`hq-fix1`); audit 2 `PASS` (3 minors, fixed in setup batch) |
| **Git baseline** | `run-git/` | ✔ Baseline commit `be29099`, 427 files |
| **Launcher fix (non-git cwd)** | `run-launcherfix/` | ✔ PASS (GPT runs add `--skip-git-repo-check` outside git). GPT 40% gate fixed later in the setup batch (tooling, outside the repo) |
| **Final setup audit** | `HQ-final-audit.md` | ✘ FAIL on `6914dbc` (Gemini Neon, read-only): 8 majors, 6 minors, G0/G1 readiness list; all fixed in `setup-final-fix` (no re-audit run yet) |
| **Final challenge** | `final-challenge.md` | ⚠ `proceed_with_changes` on `a6e84d3` (Gemini Neon, owner-approved exception): 5 blockers, 3 majors; all fixed in `challenge-fix`. K2 `client_proxy` and `area_manager` recorded as covered by this challenge plus the fix (owner order 2026-12-14); K2 CLOSED |
| **Platform reuse check** | `PLATFORM_REUSE_CHECK_2026-12-15.md` | ✔ Completed (19 projects evaluated; no whole-platform replacement; BORROW DESIGN references added to `REUSE_MAP.md`) |
| **User & client discovery** | `..\13_USER_DISCOVERY.md` | ✔ Completed (7 personas, top 30 asks, 6 contract gaps, 5 technical questions, G10 user criteria) |
| **Start-stamp audits (round 1)** | `start-audit-A.md`, `start-audit-B.md` | ⚠ A (Gemini Neon) `start_with_conditions` (3 majors, 4 minors); B (GPT Sol) `do_not_start` (1 blocker B1, 4 majors B2–B5, 1 minor B6) |
| **Stamp-fix & OWN-19 fixes** | `stamp-fix-report.md`, `own19-report.md` | ✔ Closed all round-1 audit findings, recorded `OWN-14..OWN-19` & PM rulings, added Check 12 (`ZERO_IT_POC_OK`); commits `221e3bb` and `99c8824` |
| **Start-stamp re-checks & validator** | `run-start-recheck-A.md`, `run-start-recheck-B.md`, `run-start-validate2.md` | ✔ Validator `PASS` on `99c8824` (`124` tests, `12/12` CHECKS, `--check`, fresh clone); Re-checks A & B both `start_with_conditions` -> **START STAMP — G0 AUTHORIZED** (`12_START_STAMP.md`, conditions C1–C4) |
