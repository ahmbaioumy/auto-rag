# Knowledge Sources Index

Key specifications, ADRs, and research under `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\` (`I` = `CX_Knowledge_Assistant_Build_Kit\`).

| Source | Path | One-Line Summary |
|---|---|---|
| **PRD** | `I\docs\PRD.md` | Product requirements, user journeys, setup checklist, and 198-setting config model. |
| **Architecture (`ALLOWED`)** | `I\docs\ARCHITECTURE.md` | Active system architecture specification (`SPEC | ALLOWED` in `KIT_FILE_MAP.md`; check against P1–P4). |
| **Architecture v5 (`HISTORICAL`)** | `I\docs\AUTO_RAG_ARCHITECTURE_v5.md` | **HISTORICAL / SUPERSEDED** (lineage/reference only for `M1–M4`/`M7` gap citations; never build from it). |
| **ADRs (001–008)** | `I\docs\ADR-001..008-*.md` | Architecture decisions: stack, reuse/licences (`003`), connector boundary (`004`), retrieval/model (`005`), team/gates (`006`), readiness (`007`), upstream trace (`008`). |
| **Core Contracts (K2)** | `I\docs\contracts\` | `WO-K2` deliverables (CLOSED by owner order 2026-12-14): `SEMANTIC_CONTRACT`, `ACCESS_CONTRACT`, `PUBLICATION_CONTRACT`, `OFFLINE_RUNTIME_CONTRACT`, `ENFORCEMENT`, `TRACEABILITY`, `FIXTURES`, `CHECKS`. |
| **Contract Checks (K2)** | `I\docs\contracts\CHECKS.md` | Read-only docs acceptance checks for the K2 contracts (11 checks; run by validators, worker reported 11/11 after fix2). |
| **Knowledge-Layer Spec** | `I\docs\KNOWLEDGE_LAYER_SPEC.md` | Independent company knowledge layer, L1–L3 evidence, industry-first step, and refresh invariants. |
| **Semantic Planner** | `I\docs\SEMANTIC_QUERY_PLANNER.md` | Typed query planning, ambiguity clarification, and read-only SQL routing. |
| **Domain Pack Contract** | `I\docs\DOMAIN_PACK_CONTRACT.md` | Generic interface isolating domain packs (`definitions.yaml`, `manifest.yaml`, `plugins/`) from core. |
| **Plugin Security** | `I\docs\PLUGIN_SECURITY_MODEL.md` | Static import rules, manifest SHA-256 verification, and runtime fault-isolation requirements. |
| **Threat Model** | `I\docs\THREAT_MODEL.md` | Security threats and controls across auth, ACLs, SQL, cache, LLM context, and egress. |
| **Refresh Research** | `AutoRAG_Knowledge_Layer_Refresh_Research.md` | v6.4 research delta on per-source scheduled refresh, watermarks, revocation, and proposed gate thresholds. |
| **Preimplementation Ref** | `AutoRAG_Preimplementation_Reference.md` | Pre-implementation research synthesis and OSS/benchmark reference baseline. |
| **Reuse Map** | `I\docs\REUSE_MAP.md` | Pinned OSS choices, `D-REUSE-01..06`, 6 must-be-written components, and licence traps. |
| **Product Gaps** | `I\docs\PRODUCT_GAPS_2026-12-14.md` | Ranked Phase-2 review findings (`B1–B3`, `M1–M11`, `N1`) to close in `WO-K2` before G1. |
| **Diagnostic Validation** | `I\docs\DIAGNOSTIC_VALIDATION.md` | Reference vectors (`P1–P5`) and edge cases (`DV-01..19`) for diagnostic/WFM calculation primitives. |
| **WFM Pack** | `I\domain\packs\contact_center_wfm\` | First use-case pack (`definitions.yaml` v2.0.1, `manifest.yaml`, `plugins/SPEC.md`, 3 plugins) — test/use-case only (P2). |
