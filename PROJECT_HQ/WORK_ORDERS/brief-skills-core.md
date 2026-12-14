WORKER RULES: no skills, no ~/.claude edits, no relays or other models. READ-ONLY: do not edit, install or download anything. Reading ~/.claude/skills and plugin folders to list what is installed is allowed.

# TASK: Decide which skills the AI team needs to UNDERSTAND, CHECK and BUILD the WHOLE Auto-RAG project (all gates G0–G10, every module and phase — not only the core engine), and which must be installed first.

Kit: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\ (outer) and its CX_Knowledge_Assistant_Build_Kit\ (inner I).
Owner principles: P1 100% offline runtime, P2 domain-agnostic builder (WFM only a use case), P3 scheduled per-source refresh, P4 staged rollout.

## Steps
1. From the kit, list ALL project competencies across G0–G10 and every module/role (core engine AND: connectors/SQL Server read-only, document/web ingestion & OCR, knowledge layer & refresh scheduler, ACL/security/secrets, local LLM ops & bake-off, evaluation/goldens/UAT, non-tech UX/UI & wizards, desktop packaging/offline install & cross-platform, domain packs & plugin security, planning/PRD/ADR/review protocol, testing/TDD, code review, release/stamp, documentation, rollout P4). Sources (AutoRAG_Agent_Skills.md, I\docs\V6_SKILL_INVOCATION_MATRIX.md, V6_2_SKILL_GAP_AUDIT.md, PRD.md, AutoRAG_Preimplementation_Reference.md, AutoRAG_Knowledge_Layer_Refresh_Research.md, ADRs, gates doc) list the CORE ENGINE competencies: grouped by gate and module.
2. For each competency: which of the kit's 23 project skills (I\.claude\skills\*\SKILL.md — read each) covers it, how well (full/partial/none), and whether the skill is real procedure or a thin stub.
3. Check what the owner already has installed for Claude Code (list folder names under C:\Users\lenovo\.claude\skills and the plugin skill names visible in C:\Users\lenovo\.claude\plugins; do not read credentials).
4. For each GAP or thin stub, find at most one best public skill (GitHub, Anthropic official plugins first) — verify: repo exists, license, last update, read its SKILL.md content, offline-safe, no hidden network/exec hooks. Reject duplicates of what exists.

## Report (compact)
COMPETENCY MAP: table gate/module | competency | kit or installed skill | coverage | stub? 
GAPS: list
INSTALL SHORTLIST (max 8, ranked by which gate needs it first): name | source URL + exact path | license | why | risk | read? yes
DO NOT INSTALL: one line each with reason
NEXT ACTION: one line
