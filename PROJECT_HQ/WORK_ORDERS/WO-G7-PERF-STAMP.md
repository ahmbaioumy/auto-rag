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
