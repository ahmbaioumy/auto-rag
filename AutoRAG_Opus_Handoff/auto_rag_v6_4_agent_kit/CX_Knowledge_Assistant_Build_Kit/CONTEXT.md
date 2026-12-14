# v6.4 inner kit context

**Handoff:** read the outer [`00_OPUS_HANDOFF.md`](../00_OPUS_HANDOFF.md) before implementation. The release stamp contains the exact G0-first instructions and caveats.

**Latest research delta:** read [`AutoRAG_Knowledge_Layer_Refresh_Research.md`](AutoRAG_Knowledge_Layer_Refresh_Research.md) for scheduled refresh requirements, source-level lifecycle findings, numerical gate proposals and limits. It is not product proof.

**Current:** 14 December 2026. Active project docs are the v6.4 notices in `CLAUDE.md`, `AGENTS.md`, `README.md`, and this file. The prior v6.3/v6.2 instructions are preserved below active notices as history; current owner decisions and session instructions take precedence.

Read the AI agent [skills guide](AutoRAG_Agent_Skills.md) and [preimplementation reference](AutoRAG_Preimplementation_Reference.md) first. There are 13 role profiles, 23 inherited skill packages, and a workflow-to-skill matrix at `docs/V6_SKILL_INVOCATION_MATRIX.md`. The skill guide addresses SKILL.md packages and AI workflows; it is not a list of human job qualifications. Three invalid baseline skill frontmatter descriptions are quoted in v6.4. The guide includes one trigger, near-miss, and expected-evidence example for every skill. `work-protocol`, `desktop-cross-platform`, and `audit-checklist` provide explicit code-debug/TDD, standard-user packaging, and independent review procedures. `tools/check_agent_skills.py` checks current skill/profile metadata; `tests/test_agent_skills.py` exercises valid and invalid controls.

Core references: `docs/V6_3_START_HERE.md`, `audit/V6_3_READINESS_REPORT.md`, `audit/V6_3_GATE_MODULE_CROSSWALK.md`, `audit/V6_3_UPSTREAM_SOURCE_TRACE.md`, and `poc/v6_1_core_validation/README.md`. All runtime claims remain limited by their evidence labels; this package does not implement the product connector.

Any file change requires updating this summary and the outer `../CONTEXT.md`, then rebuilding from the outer root with `python build_v64_bundle.py`. The builder regenerates `../INDEX.md` and `../MANIFEST.sha256`; those are generated, not manually edited. Run `python build_v64_bundle.py --check` from the outer root to fail if files, hashes, or ZIP inventory drift.

## State 2026-12-14 (Batches A, B1, B2a & Kit Fix K1)

- **Batch A & B1:** v6.4 handoff audit, plugin-contract/manifest/harness honesty fixes, and PRD settings recount (198 settings, 11 locked).
- **Batch B2a:** 3 `contact_center_wfm` plugins (`wfm.driver_decomposition`, `wfm.backlog_flow`, `wfm.erlang_c`) + 81 unit tests passing (`python -B -m unittest discover -s tests`); runtime plugin isolation remains gated.
- **Installed project skills (8):** `differential-review`, `hybrid-search-implementation`, `llm-evaluation`, `property-based-testing`, `python-background-jobs`, `python-testing-patterns`, `spec-to-code-compliance`, `webapp-testing` in `C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\`.
- **Phase-2 reviews & K1 updates:** Added `docs/REUSE_MAP.md` (`D-REUSE-01..05` + 6 must-be-written components + licence traps), `docs/PRODUCT_GAPS_2026-12-14.md` (B1–B3, M1–M11, N1 for WO-K2 before G1), `docs/AI_TEAM_ROLE_SHEET.md` (role sheet; Tier-S ACTIVE per OWN-09 (owner 2026-12-14); PM checks Tier-S records manually until the checker supports it; Tier-F for big/risky work; human-only G8/G10), `docs/KIT_FILE_MAP.md`, and `docs/KIT_USAGE_POLICY.md`. Updated `docs/V6_2_GATES_G0_G10.md`, `.claude/agents/senior-rag-auditor.md` (deprecated/merged into `independent-auditor`), `docs/V6_SKILL_INVOCATION_MATRIX.md`, 9 `.claude/skills/*/SKILL.md` files, and `docs/OPEN_ITEMS.md`. `../MANIFEST.sha256`, `../INDEX.md`, and ZIP are not rebuilt in K1.
- **Mandatory work-order rule:** Every work order must follow `docs/KIT_USAGE_POLICY.md` and `docs/REUSE_MAP.md`.
- **WO-K2 Core Design Contracts (2026-12-14, Fix Round 2):** Added `docs/contracts/` (`SEMANTIC_CONTRACT.md`, `ACCESS_CONTRACT.md`, `PUBLICATION_CONTRACT.md`, `ENFORCEMENT.md`, `OFFLINE_RUNTIME_CONTRACT.md`, `TRACEABILITY.md`, `FIXTURES.md`, `CHECKS.md`), `D-REUSE-06` (`psutil 7.0.0`) in `docs/REUSE_MAP.md`, `OWN-10` (non-technical admin, zero hard-coded values, built-in manual/glossary) in `docs/OWNER_DECISIONS.md`, and `OWNER DECISIONS REQUIRED` (`OD-01..OD-07`) in `docs/OPEN_ITEMS.md`.
