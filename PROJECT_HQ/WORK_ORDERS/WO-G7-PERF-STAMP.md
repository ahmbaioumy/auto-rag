SUSPENDED 2026-12-22 (top PM, Dr.RAG audit 6): Approved-to-start withdrawn until v3 is verified and re-stamped.

# WO-G7-PERF — PM Plan Stamp

- PM: Opus PM, 2026-12-22. Authority: Opus PM approves plan v2 for build under `OWN-20`, Lean bar 2026-12-21 (`07_DECISIONS_LOG.md`).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md`, SHA-256 `b79a5d52252ceea7257c49d9ea2eedb7a725759de1655a08ff63ab8f210f881a` (frozen; changes need a new version and a new stamp).
- Tier: F (speed and accuracy measurement, user-facing numbers, reranker enablement, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: v1 plan author GPT Astra (`gpt-6-astra`). v1 challenge agy Gemini Neon (`run-G7G10-planchal`, `WO-G7-G10-plan-v1-CHALLENGE.md`). v2 writer main-account Claude Sonnet. Verify-only re-check agy Neon (`run-G7G8G10-planverify2`): HOLDS. Writer judgment calls (a)–(e) ACCEPTED by Neon.
- Builder lane & Rule A7: builder lanes are assigned at dispatch. The plan writer (Sonnet) never builds oracle/metric-checked code for G7; the result challenger is never Sonnet. Never review own work.
- Merge order: `g5-build`, G4, G6, G7, G9, G8, G10.
- Scope highlights: fair quality/latency measurement with per-tier budgets frozen before code; always-on timing/failure events; sole ownership of the reranker enablement gate (`retrieval.rerank_enabled=false` until a valid record); schema metadata and manual for G7 settings (settings page is G8); no new dependency.
- Sequencing: S-A starts only after `g5-build`, G4 and G6 are merged; `G7-PERF-CONTRACT.md` is frozen and PM-stamped before S-A; exact SHAs recorded (RR-1).
- Gate rules: zero internet runtime egress; bind `127.0.0.1`; standard-user `single_pc` (`OWN-19`); back up approved kit edits to `_backup_before_G7/` and validate with `build_v64_bundle.py --check` only; never run `build_golden.py` or `run_core_harness.py`.
- Approved to start: S-A per plan, after its listed dependencies merge to `master`.

## v3 STAMP 2026-12-22

- PM approval: Opus PM; top PM pre-approved 2026-12-22 on condition that the Hydrogen re-check HOLDS (it does).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v3.md`, SHA-256 `ed6d4ea8cf9ee026555bc1e413ad756990d32913c9b94a114afa546cc548160e` (taken after the last edit; frozen; changes need a new version and a new stamp).
- This stamp **REPLACES the suspended v2 stamp** above; the SUSPENDED line applies to v2 only.
- Verify: `PROJECT_HQ/WORK_ORDERS/run-G7G8G10-v3verify-hyd/` (agy `gemini-4-hydrogen-medium`, 11 items + rulings, file:line). It found G7 HOLDS, and G8 and G10 needing one wording fix.
- Re-check: `PROJECT_HQ/WORK_ORDERS/run-v3-recheck-hyd2/` (same model): the changed lines HOLD and the three plan SHA-256 values match.
- Start conditions (the plan entry line): "Entry: G3 exit stamped; `g5-build`, G4 and G6 merged and passed."
- **E4 question list:** needs the **OWNER's approval before any measuring**; only the measurement waits for it.
- **OD-06 real company share:** not a G7 row; it stays OPEN in G10 until the pilot.
- Independence: v1 written by GPT Astra, v2 and v3 by Claude Sonnet, v3 verify by agy Hydrogen. The result challenger for this plan is never GPT Astra or Claude Sonnet.
- Approved to start: S-A per plan v3, once the start conditions above are met.

## Top PM addendum 2026-12-22 (Dr.RAG audit 9; stamp note only, no plan edit)
- Top PM approved 22/12: 5 tries per code (`auth.lockout_after_failures`, cancels only the code), bootstrap 10,000 / 95% / seeded.
- G10-ENG may START when: G3 exit stamped; G5, G4, G6, G9 merged and passed; G7 has its dev-PC engineering pass; G8 engineering merged and passed incl. the DOM test covering every G7 key.
- The G8 user study does not block the START of G10-ENG; it must pass before the pilot; anything it finds is fixed first.
- The target-PC speed and accuracy run uses the G10-ENG package, on the pilot PC, by a standard user, with G7 frozen numbers; it must pass BEFORE any pilot user starts. If the target PC misses the G7 numbers: HOLD, raw results to the top PM; no lowering of targets.
- Status words are exactly: G7 = "engineering pass, not final"; G8 = "engineering pass, study open"; G10 = "engineering build, not released". No record, summary or commit message may shorten these to "passed".
