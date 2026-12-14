WORKER RULES: no skills, no ~/.claude, no relays or other models. READ-ONLY: edit nothing anywhere.

Usage gate reading (PM, 2026-12-14): GPT 5h ≥ 90%, weekly ~58%. Proceed.

# TASK: Phase-2 kit review A — the PRODUCT: core engine algorithm, system structure, and the app's own user roles/permissions. Find what is missing or weak before any build.

Kit: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\ (outer docs + CX_Knowledge_Assistant_Build_Kit\ = I). Start from 00_OPUS_HANDOFF.md, I\PRD.md, I\docs\V6_3_START_HERE.md, gates doc, ADRs, THREAT_MODEL, OWNER_DECISIONS, OPEN_ITEMS, config/schema, Preimplementation Reference, Knowledge-Layer Refresh Research.
Owner principles (binding): P1 100% offline runtime; P2 domain-agnostic builder — WFM is only the first use case; P3 per-source scheduled refresh critical; P4 rollout WFM team → contact center → company.

METHOD: use these skill files as your review checklists (read them first): C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\spec-to-code-compliance\SKILL.md (spec vs design consistency), hybrid-search-implementation, llm-evaluation, python-background-jobs (same folder), and kit skills I\.claude\skills\generic-core-boundary, semantic-layer, semantic-query-planner, rag-pipeline, knowledge-lifecycle, sqlserver-readonly, security-baseline, local-llm-ops.

## Answer
1. CORE ALGORITHM: write the end-to-end builder pipeline as the kit defines it (connect → discover → profile → meaning/semantic layer → knowledge cards/index → question → plan → retrieve/query → verify → answer with citations → refresh). For each step: where it is specified (file:line), is it complete, testable, domain-agnostic (P2)? Mark missing/contradictory/underspecified.
2. SYSTEM STRUCTURE: modules and boundaries (core vs domain pack vs connector vs model slot vs UI), data stores, scheduler (P3), offline packaging (P1). Gaps, contradictions, single points of failure.
3. APP USER ROLES & PERMISSIONS: where does the kit define who can do what inside the app (admin/builder/owner/viewer, per-source ACL, row/document-level filtering, audit log, login)? Is role/permission CREATION and management specified (screens, storage, defaults, tests)? List what is missing.
4. Rank all findings: blocker (cannot build core without it) / major / minor, each with file:line evidence and a one-line fix proposal.

## Report (compact, ≤ 60 lines)
PIPELINE MAP: step | spec file:line | status
STRUCTURE GAPS
USER ROLES & PERMISSIONS: what exists | what is missing
FINDINGS ranked with evidence
TOP 5 FIXES before building
