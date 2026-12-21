SUSPENDED 2026-12-22 (top PM, Dr.RAG audit 6): Approved-to-start withdrawn until v3 is verified and re-stamped.

# WO-G10-PKG — PM Plan Stamp

- PM: Opus PM, 2026-12-22. Authority: Opus PM approves plan v2 for build under `OWN-20`, Lean bar 2026-12-21 (`07_DECISIONS_LOG.md`).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md`, SHA-256 `5e8d74cfa7388994816ecaa9f3fd5f18fa53235ad690b9e5eece7268abd4126d` (frozen; changes need a new version and a new stamp).
- Tier: F (offline packaging, dependencies, backup encryption, uninstall, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: v1 plan author GPT Astra (`gpt-6-astra`). v1 challenge agy Gemini Neon (`run-G7G10-planchal`, `WO-G7-G10-plan-v1-CHALLENGE.md`). v2 writer main-account Claude Sonnet. Verify-only re-check agy Neon (`run-G7G8G10-planverify2`): HOLDS after the plan line-17 split (applied before this SHA-256). Writer judgment calls (a)–(e) ACCEPTED by Neon.
- Builder lane & Rule A7: builder lanes are assigned at dispatch. The plan writer (Sonnet) never builds oracle/metric-checked code for G10; the result challenger is never Sonnet. Never review own work.
- Merge order: `g5-build`, G4, G6, G7, G9, G8, G10.
- Scope highlights: portable offline package with hash-verified assets, rollback, encrypted backup/restore, local support export, standard-user uninstall and launcher startup/resume (closes `BL-G5-04`); `G10-PILOT` is human-only and separate from `G10-ENG`.
- Sequencing: G10 builds only after G3–G9 are merged and passed, in its own worktree; `G10-PKG-CONTRACT.md` (including the size budget) is frozen and PM-stamped before S-A.
- Gate rules: zero internet runtime egress; bind `127.0.0.1`; standard-user `single_pc` (`OWN-19`); back up approved kit edits to `_backup_before_G10/` and validate with `build_v64_bundle.py --check` only; never run `build_golden.py` or `run_core_harness.py`.
- Approved to start: S-A per plan, after its listed dependencies merge to `master`.
