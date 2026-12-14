WORKER RULES: no skills, no ~/.claude, no relays or other models. READ-ONLY: edit nothing, install nothing.

# TASK: Phase-2 kit review C — REUSE MAP. For every part of the Auto-RAG builder, name the existing open-source project/library/algorithm to reuse, so nothing is built from scratch.

Kit: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\ — read AutoRAG_Preimplementation_Reference.md (the upstream/common open-source project reference), AutoRAG_Knowledge_Layer_Refresh_Research.md, CX_Knowledge_Assistant_Build_Kit\ (I) PRD.md, ADRs, I\.claude\skills\core-reuse-benchmark\SKILL.md (method), I\provenance\ (list contents), config schema, OWNER_DECISIONS.
Principles: P1 100% offline runtime (no cloud APIs; local model via loopback), P2 domain-agnostic, P3 per-source scheduled refresh, P4 staged rollout; Windows standard user, no admin, read-only SQL Server; licence must allow internal commercial use.

## For each component
connect/SQL Server read-only driver; SQL safety guard (single SELECT AST); schema discovery & profiling; semantic layer / metric definitions; text-to-SQL / query planner; document parsing (PDF/DOCX/XLSX) & OCR (Arabic + English); chunking; embeddings (local, Arabic-capable); vector store; keyword/FTS; hybrid fusion + rerank; ACL filtering before retrieval; local LLM runtime (OpenAI-compatible loopback); answer verification & citations; scheduler / refresh & change detection; secrets storage (Windows); UI (local web, non-tech); evaluation harness (retrieval + answer metrics); offline Windows packaging; user/role management & login; audit logging.

Give: component | what the kit already pins/recommends (file:line) | best reuse candidate(s) — project, exact version/commit, licence, offline OK?, Windows no-admin OK? | reuse type (library / copy pattern / study only) | gap or risk. Verify candidates on their real repo/PyPI pages (licence, last release, maintenance). Prefer what the kit already traced; add new only if it fills a gap.

## Report (compact, ≤ 70 lines)
REUSE MAP table
COMPONENTS WITH NO REUSE (must be written) — why
LICENCE/OFFLINE RISKS
TOP 5 reuse decisions to lock before G1
