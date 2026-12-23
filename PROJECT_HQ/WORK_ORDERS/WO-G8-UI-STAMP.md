SUSPENDED 2026-12-22 (top PM, Dr.RAG audit 6): Approved-to-start withdrawn until v3 is verified and re-stamped.

# WO-G8-UI — PM Plan Stamp

- PM: Opus PM, 2026-12-22. Authority: Opus PM approves plan v2 for build under `OWN-20`, Lean bar 2026-12-21 (`07_DECISIONS_LOG.md`).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md`, SHA-256 `2b3f020a84eadf5c4d00cef11298d3d443cde14880439ba725459b30057a981e` (frozen; changes need a new version and a new stamp).
- Tier: F (UI, login and access control, privacy masking, dependencies, offline, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: v1 plan author GPT Astra (`gpt-6-astra`). v1 challenge agy Gemini Neon (`run-G8-planchal`, `WO-G8-UI-plan-v1-CHALLENGE.md`). v2 writer main-account Claude Sonnet. Verify-only re-check agy Neon (`run-G7G8G10-planverify2`): HOLDS. Writer judgment calls (a)–(e) ACCEPTED by Neon.
- Builder lane & Rule A7: builder lanes are assigned at dispatch. The plan writer (Sonnet) never builds oracle/metric-checked code for G8; the result challenger is never Sonnet. Never review own work.
- Merge order: `g5-build`, G4, G6, G7, G9, G8, G10.
- Scope highlights: simple English administration and answer screens with a settings page covering 100% of schema keys; G9 owns engine auth, G8 owns the HTTP route wall; G8 lifespan wires `BL-G5-04` startup/wake; strict CSP, no CDN or remote asset.
- Sequencing: S-A starts only after `g5-build`, G4 (+ kit restamp `BL-G5-03`), G6, G7 (schema keys + manual) and G9 S-A are merged; S1 step 1 dependency gate and `G8-UI-CONTRACT.md` come before UI code.
- Gate rules: zero internet runtime egress; bind `127.0.0.1`; standard-user `single_pc` (`OWN-19`); back up approved kit edits to `_backup_before_G8/` and validate with `build_v64_bundle.py --check` only; never run `build_golden.py` or `run_core_harness.py`.
- Builder note: htmx `includeIndicatorStyles` must be `false` (meta `htmx-config`) so the strict `style-src 'self'` CSP holds.
- Approved to start: S-A per plan, after its listed dependencies merge to `master`.

## v3 STAMP 2026-12-22

- PM approval: Opus PM; top PM pre-approved 2026-12-22 on condition that the Hydrogen re-check HOLDS (it does).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v3.md`, SHA-256 `57b6b8a9ff6fb15d7bf44d301715a211921d9b70ce68f78bda1e7d180d5d96da` (taken after the last edit; frozen; changes need a new version and a new stamp).
- This stamp **REPLACES the suspended v2 stamp** above; the SUSPENDED line applies to v2 only.
- Verify: `PROJECT_HQ/WORK_ORDERS/run-G7G8G10-v3verify-hyd/` (agy `gemini-4-hydrogen-medium`, 11 items + rulings, file:line). It found G7 HOLDS, and G8 and G10 needing one wording fix.
- Re-check: `PROJECT_HQ/WORK_ORDERS/run-v3-recheck-hyd2/` (same model): the changed lines HOLD and the three plan SHA-256 values match.
- Start conditions (the plan entry line): "Entry: G3 exit stamped; `g5-build`, G4, G6, G7 (engineering pass, OWN-10 page open) and G9 S-A merged and passed."
- **OD-06 real company share:** not a G8 row; it stays OPEN in G10 until the pilot.
- Independence: v1 written by GPT Astra, v2 and v3 by Claude Sonnet, v3 verify by agy Hydrogen. The result challenger for this plan is never GPT Astra or Claude Sonnet.
- Approved to start: S-A per plan v3, once the start conditions above are met.

## Top PM addendum 2026-12-22 (Dr.RAG audit 9; stamp note only, no plan edit)
- Top PM approved 22/12: 5 tries per code (`auth.lockout_after_failures`, cancels only the code), bootstrap 10,000 / 95% / seeded.
- G10-ENG may START when: G3 exit stamped; G5, G4, G6, G9 merged and passed; G7 has its dev-PC engineering pass; G8 engineering merged and passed incl. the DOM test covering every G7 key.
- The G8 user study does not block the START of G10-ENG; it must pass before the pilot; anything it finds is fixed first.
- The target-PC speed and accuracy run uses the G10-ENG package, on the pilot PC, by a standard user, with G7 frozen numbers; it must pass BEFORE any pilot user starts. If the target PC misses the G7 numbers: HOLD, raw results to the top PM; no lowering of targets.
- Status words are exactly: G7 = "engineering pass, not final"; G8 = "engineering pass, study open"; G10 = "engineering build, not released". No record, summary or commit message may shorten these to "passed".

EARLY-SLICE AMENDMENT, top PM, 22/12 23:2x: early slices may start now in this worktree (g8-build from master 2d985e1): NEW files only, no edit to an existing engine/config/kit/test file, all UNTESTED, nothing merges before this gate's full entry condition is met and re-checked against the merged services; tests first; no download, no new dependency (list wanted packages for the owner); settings and message texts go to a proposal list, not into the kit; a slice that needs an existing file stops and lists it. Everything else keeps its entry condition.
