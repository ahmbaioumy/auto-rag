WORKER RULES: no skills, no ~/.claude, no relays or other models. READ-ONLY on the kit: do not edit any kit file (another worker is editing docs now). Write ONLY your two output files below.

Usage gate reading (supplied by PM at dispatch, 2026-12-14, from the Codex rollout log): GPT/Codex 5-hour window remaining 58%, weekly remaining 54%. The usage gate is satisfied; proceed.

# TASK: Build the KIT FILE MAP — for every file in the kit: what it is, its benefit, how the app builder will use it (build-time vs runtime vs history), and whether it is ALLOWED (authoritative), RESTRICTED (use only with conditions) or HISTORICAL (do not build from).

Kit: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\ (all files, recursive; ~240). Read 00_OPUS_HANDOFF.md, CLAUDE.md (outer+inner), AGENTS.md, CONTEXT.md, docs/OWNER_DECISIONS.md (P1–P4 + supersede marks), docs/V6_3_START_HERE.md first to know what is active vs superseded.
Target: offline (P1), domain-agnostic (P2) RAG builder, scheduled per-source refresh (P3), staged rollout (P4). WFM is only the first use case/test pack.

## Classification
- Use: BUILD-RULE (governs how we build: gates, roles, review, skills), SPEC (defines what the product must do: PRD, ADR, architecture, contracts, config schema), PRODUCT-ASSET (shipped/used by the app at runtime: config defaults, domain pack definitions/plugins), TEST-ASSET (fixtures, goldens, harness, checkers), REFERENCE (research, upstream study), HISTORY (superseded/provenance).
- Status: ALLOWED (authoritative, build from it) | RESTRICTED (allowed only with a stated condition, e.g. WFM-only, synthetic only, later gate, never run without --check, writes files) | HISTORICAL (superseded — cite only, never build from).
- Large homogeneous groups (poc SQL insert files, annex/catalog parts, provenance zip contents, many similar fixtures) = ONE row per group with file count.

## Outputs (write both, UTF-8)
1. C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\KIT_FILE_MAP.md — table: path | what it is | benefit to the builder | how we use it (gate/module) | use type | status | condition/why. Grouped by folder. Top section: counts per status and per use type.
2. C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\KIT_USAGE_POLICY.md — the allow/restrict rules (≤ 60 lines): precedence order of authoritative files; what agents may build from; restricted items and their conditions; historical items never to build from; files that write when run (never run unless the work order says so); conflicts found between files (file:line) needing a PM decision.

## Report (compact, ≤ 30 lines)
COUNTS: per status / per use type
TOP 10 MOST VALUABLE FILES for the builder base (one line each)
CONFLICTS needing PM decision (file:line)
NEXT ACTION: one line
