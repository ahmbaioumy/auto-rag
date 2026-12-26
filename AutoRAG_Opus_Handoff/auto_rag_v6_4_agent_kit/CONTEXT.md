# v6.4 context and update record

**Version:** 6.4 AI Agent Skills Kit  
**Context reviewed:** 14 December 2026  
**Source baseline:** extracted from `AutoRAG_v6.4_Research_Refresh.zip` SHA-256 `e1dc4e0fcb997e63513468ff3d2b68f5c6f02422c53568126d64c930b8542c75`, then revised only for the Opus handoff; final archive hash is in the sibling `.sha256` file.  
**Purpose:** stamped, independently audited v6.4 engineering handoff derived from the v6.4 research-refresh kit; it remains a planning and synthetic-proof package, not product runtime.

## Current authoritative files

- `CLAUDE.md` and `AGENTS.md`: routing and pre-implementation reading order.
- `00_OPUS_HANDOFF.md`: dated conditional release stamp, exact verification commands, scope/caveats and copy/paste Opus prompt.
- `AutoRAG_Agent_Skills.md`: Agent Skills packages, trigger/evaluation checks, and v6.3 inventory metadata finding.
- `AutoRAG_Preimplementation_Reference.md`: reusable upstream code, algorithm, dataset and benchmark research.
- `AutoRAG_Knowledge_Layer_Refresh_Research.md`: dated source research on refresh lifecycle, scheduler realities, retrieval/evaluation and proposed per-gate numerical proof minima. Read as the newest evidence delta; it does not claim runtime proof.
- `CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md`, `audit/V6_3_READINESS_REPORT.md`, `audit/V6_3_GATE_MODULE_CROSSWALK.md`: inherited product gates, readiness evidence, and module mapping.
- `CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md`: project workflow → skill requirements.
- `INDEX.md`: generated complete list of archive members and their locations.
- `MANIFEST.sha256`: generated hashes for all package files other than the manifest itself.

## Update discipline

For every add/change/rename/delete, update this context summary and date; then from this outer directory run `python build_v64_bundle.py`. That rebuild generates a new complete `INDEX.md` and `MANIFEST.sha256`, creates the ZIP, extracts it safely to a disposable temp directory, verifies exact member inventory and hashes, and runs inherited plus v6.4 checks. Run `python build_v64_bundle.py --check` to fail closed if the source index, source hashes, or archive contents are stale. Never hand-edit the generated index/manifest.

Current scope changes: v6.4 Research Refresh source ZIP extracted and finalized as `OPUS-20261214-R1`; stamp and release-side instructions added; stale active pointers corrected to the v6.4 package and current G0–G10 entry; duplicate preimplementation reference copies repaired; inherited v6.1/v6.2/v6.3 material remains explicitly historical. No runtime engine, product dependency or product code is added.

## State 2026-12-14 (Batches A, B1, B2a & Kit Fix K1)

- **Batch A & B1:** Completed v6.4 kit handoff audit, plugin-contract/manifest/harness honesty alignment (`docs/OPEN_ITEMS.md` B1 notes), and PRD settings recount (198 settings, 11 locked).
- **Batch B2a:** Implemented 3 `contact_center_wfm` plugins (`wfm.driver_decomposition`, `wfm.backlog_flow`, `wfm.erlang_c`) with 81 unit tests passing (`python -B -m unittest discover -s tests`), `plugins/SPEC.md` addendum, and `manifest.yaml` hashes; runtime plugin isolation remains unbuilt (gated before engine loader).
- **Installed project skills (8):** `differential-review`, `hybrid-search-implementation`, `llm-evaluation`, `property-based-testing`, `python-background-jobs`, `python-testing-patterns`, `spec-to-code-compliance`, `webapp-testing` under `C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\`.
- **Phase-2 reviews & PM decisions (`D-REUSE-01..05`):** Completed product, AI-team, and reuse reviews. Recorded findings and decisions in new docs `CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md`, `PRODUCT_GAPS_2026-12-14.md` (B1–B3, M1–M11, N1 for WO-K2 before G1), and `AI_TEAM_ROLE_SHEET.md` (role sheet; Tier-S ACTIVE per OWN-09 (owner 2026-12-14); PM checks Tier-S records manually until the checker supports it; Tier-F for big/risky work; human-only G8/G10).
- **Kit Fix K1 updates:** Updated `V6_2_GATES_G0_G10.md` (real profile names + accountable owner per gate), deprecated `.claude/agents/senior-rag-auditor.md` (merged into `independent-auditor`; P1 offline rule enforced), updated `V6_SKILL_INVOCATION_MATRIX.md` (8 installed skills + `diagnosis-engine`), upgraded 9 thin `.claude/skills/*/SKILL.md` files, added `CX_Knowledge_Assistant_Build_Kit/docs/KIT_FILE_MAP.md` and `KIT_USAGE_POLICY.md`, and added pointers in `OPEN_ITEMS.md`. `MANIFEST.sha256`, `INDEX.md`, and ZIP are not rebuilt in K1.
- **Mandatory work-order rule:** Every work order must follow `CX_Knowledge_Assistant_Build_Kit/docs/KIT_USAGE_POLICY.md` and `CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md`.
- **WO-K2 Core Design Contracts (2026-12-14, Fix Round 2):** Added `CX_Knowledge_Assistant_Build_Kit/docs/contracts/` (`SEMANTIC_CONTRACT.md`, `ACCESS_CONTRACT.md`, `PUBLICATION_CONTRACT.md`, `ENFORCEMENT.md`, `OFFLINE_RUNTIME_CONTRACT.md`, `TRACEABILITY.md`, `FIXTURES.md`, `CHECKS.md`), `D-REUSE-06` (`psutil 7.0.0`) in `REUSE_MAP.md`, `OWN-10` (non-technical admin, zero hard-coded values, built-in manual/glossary) in `OWNER_DECISIONS.md`, and `OWNER DECISIONS REQUIRED` (`OD-01..OD-07`) in `OPEN_ITEMS.md`.
