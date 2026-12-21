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
