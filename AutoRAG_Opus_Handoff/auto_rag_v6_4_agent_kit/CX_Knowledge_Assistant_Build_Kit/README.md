# Auto-RAG v6.4 agent kit — inner project root

**Handoff:** start with [release stamp and Opus instructions](../00_OPUS_HANDOFF.md). Then read [AGENTS.md](AGENTS.md), [CLAUDE.md](CLAUDE.md), [CONTEXT.md](CONTEXT.md), the AI agent [skills guide](AutoRAG_Agent_Skills.md), [preimplementation reference](AutoRAG_Preimplementation_Reference.md), [refresh research](AutoRAG_Knowledge_Layer_Refresh_Research.md), active G0–G10 guide ([inherited filename](docs/V6_3_START_HERE.md)), [inherited readiness evidence](audit/V6_3_READINESS_REPORT.md), [gate/module crosswalk](audit/V6_3_GATE_MODULE_CROSSWALK.md), [skill matrix](docs/V6_SKILL_INVOCATION_MATRIX.md), and generated outer [INDEX](../INDEX.md).

This is the active v6.4 project root for inherited v6.3 planning, source-research and fixture-verification materials. Its 13 agent profiles and 23 project skills are build-time instructions, not the runtime AutoRAG app. The product remains the local connector between user-supplied model(s), a company-owned knowledge layer, and existing authorized DB/files; no live connector capability is asserted here.

Use the project work-order and review handoff before any worker. Inspect the body of every required skill. No document grants production access, tool permissions, installs, external writes, or network access. Do not use private data in public web research.

From the outer package root, `python build_v64_bundle.py` regenerates and verifies the complete ZIP. `python build_v64_bundle.py --check` checks for stale inventory, hashes, or archive contents. After any file mutation, update `CONTEXT.md` and rebuild; do not hand-edit generated `INDEX.md` or `MANIFEST.sha256`.

## Retained v6.3 inner README

The preceding v6.3 README is retained below as source history; use this v6.4 entrypoint and linked current kit documents.

---

## Retained v6.3 README text — historical source only

The following v6.3 README material documents inherited artifacts. It is not the active project read order or builder instruction; follow the v6.4 handoff and entrypoints above.

# Auto-RAG v6.3 implementation-readiness and Opus team kit

**Start here:** [v6.3 implementation guide](docs/V6_3_START_HERE.md), then the [readiness report](audit/V6_3_READINESS_REPORT.md). The frozen external-derived checks and their v6.2 artifact/runtime audit are in `audit/`; owner-specific Q/G choices remain in a separate overlay. The v6.2 archive and all inherited v6.1 assets are preserved as source material in this v6.3 package. No aggregate readiness percentage is used.

Before choosing or writing an engine component, read the [pinned upstream source trace and adaptation plan](audit/V6_3_UPSTREAM_SOURCE_TRACE.md). It follows actual SQL semantic, connector refresh, ACL retrieval, FTS/vector and desktop code paths at immutable commits and distinguishes upstream parameters from proposed experiments. Run `python tests/test_upstream_regressions.py` for the synthetic interrupted-poll, ACL-before-RRF and external-content FTS lifecycle controls; these tests are not application-runtime proof.

**The product is still not an implemented application.** This package prepares implementation: it does not itself connect a live database, local model, files, UI or vector index. Product runtime evidence remains unverified.

**Active handoff safety:** use `docs/V6_3_REVIEW_RECORD_SCHEMA.json` and the updated `tools/check_review_record.py`. Preflight ends before authorization. The PM/orchestrator then explicitly authorizes one named worker for the frozen scope; `--handoff` structurally verifies that recorded action before a worker exists. The checker never authorizes the work. The original v6.2 record schema is retained as historical material.

## Previous v6.2 package guidance

The section below is retained v6.2 source history only. For this v6.4 package use the G0–G10 start guide at `docs/V6_3_START_HERE.md` and the v6.4 builder from the outer package root.

Open `CLAUDE.md` first. This directory contains the active v6.2 development governance and the preserved v6.1 core design/proof materials. The standalone `business_formula_library/` and original v6 assets remain included. The exact frozen v6.1 ZIP is retained at the outer package’s `provenance/AutoRAG_v6.1_Core_Kit.zip`.

This deliverable is a build-time team operating package, not a product application or agent framework. The product runtime remains the local database/file connector and knowledge layer from v6.1. No application capability is promoted to implemented by these documents.

## First work order

The entry workflow uses these phases without fixed calendar dates:

1. Capture a real problem, user need, measurable benefit, and evidence-based acceptance checks.
2. Inventory existing project code and documentation; research ready components and upstream examples before proposing new code.
3. Assess licenses, provenance, hashes, CVEs/advisories, security boundaries, offline/zero-install fit, permissions, and rollback.
4. Obtain unanimous, independent, scope-bound committee signoff from 2–4 separate reviewer contexts, including technical/security and value/usefulness review.
5. Authorize one worker for a narrow work order; validate tests, then audit, challenge, have the client proxy assess written needs, and have the area manager review. The main Opus PM/orchestrator records the final internal recommendation last.
6. Require a real human owner/client decision for any pilot or release. Synthetic client simulation, team consensus, and checker output never count as that decision.

The main session is the PM/orchestrator. Invoke `.claude/skills/autorag-team/SKILL.md` manually. The packaged agent profiles are ordinary Claude Code subagents; agent teams are experimental and remain off unless the owner deliberately enables them. Never change a flag, permission, credential, source connection, or publish destination without an explicit owner instruction.

## Status and proof boundary

The active v6.1 harness tests only synthetic in-memory SQLite behaviors using Python standard library. Its existing checks include `CORE-CONFIG-01`, `CORE-METRIC-01`, `CORE-LEX-01`, `CORE-ACL-01`, `CORE-FRESH-01`, and `CORE-PERF-01`. The inherited fixture validator and bundle/link validator remain part of release checks. SQL Server integration, product UI, local model calls, document extraction/OCR, vector search, enterprise load, and customer acceptance are future gates, not demonstrated results.

The new review-record checker supports a pre-worker `--preflight` mode that ends at committee review and returns `PREFLIGHT_COMPLETE_NOT_AUTHORIZED`; final-record mode checks downstream change-hash consistency. Both verify structure only. They cannot authenticate identities or signatures, inspect the truth of evidence, guarantee independent reasoning, authorize data access, or approve a project gate. Examples are synthetic; the full record is pending human approval.

## Package build

From the outer `auto_rag_v6_2_team_kit/` directory run `python build_v62_bundle.py`. It checks the embedded frozen v6.1 ZIP, all 18 engine rows, all v6.1 inherited payload paths, manifests, skill and agent coverage, then validates a temporary clean extraction with the inherited tests and new checker suite. It emits only the new sibling `AutoRAG_v6.2_Team_Kit.zip`; it never overwrites the v6.1 archive. The app team and product runtime remain separate.
