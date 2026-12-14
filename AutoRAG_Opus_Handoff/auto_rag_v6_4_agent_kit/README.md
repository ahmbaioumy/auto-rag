# Auto-RAG v6.4 AI Agent Skills Kit

**Handoff:** begin with [00_OPUS_HANDOFF.md](00_OPUS_HANDOFF.md). It stamps this release, gives the exact extract/check steps and the prompt for Opus. Then read [AGENTS.md](AGENTS.md), [CLAUDE.md](CLAUDE.md), [CONTEXT.md](CONTEXT.md), [AI Agent Skills Guide](AutoRAG_Agent_Skills.md), [Preimplementation Reference](AutoRAG_Preimplementation_Reference.md), [Knowledge-Layer Refresh Research](AutoRAG_Knowledge_Layer_Refresh_Research.md), the active G0–G10 guide at [V6_3_START_HERE.md](CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md), inherited readiness evidence, the [skill invocation matrix](CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md), and the manual `.claude/skills/autorag-team/SKILL.md`.

This v6.4 final derivative carries inherited v6.3 planning/proof material forward, adds the dated refresh-research delta and release stamp, and repairs three YAML description scalars in the v6.4 copy. It is not the AutoRAG product runtime. The user-facing product remains a local connector between a customer model, company knowledge layer, and existing sources.

## Rebuild and verify

From this outer directory, run `python build_v64_bundle.py`. The stdlib builder regenerates `INDEX.md` and `MANIFEST.sha256`, packages `../AutoRAG_v6.4_Agent_Kit.zip`, safely extracts a clean copy, checks hashes and the exact inventory, and runs inherited fixture/review/readiness validators plus the v6.4 skill checks. Run `python build_v64_bundle.py --check` for a read-only stale-index/manifest/archive check.

After adding, changing, renaming, or deleting any file, update [CONTEXT.md](CONTEXT.md), then rebuild. The index lists every ZIP member, including hidden paths and itself; the manifest hashes every package file except its own self-referential file. The builder excludes `.git`, caches, and `.pyc` only.

The inherited v6.1, v6.2, and v6.3 build scripts are disabled in this copy so they cannot overwrite the older sibling ZIPs. Use only `build_v64_bundle.py` here.

## Retained v6.3 README

The following v6.3 entrypoint text is retained as source history; use the v6.4 links and commands above.

---

# Auto-RAG v6.3 Opus readiness kit

Start with [CLAUDE.md](CLAUDE.md), then open the inner [v6.3 start guide](CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md) and [readiness report](CX_Knowledge_Assistant_Build_Kit/audit/V6_3_READINESS_REPORT.md).

This is a separate, versioned planning and validation package. It preserves the full v6.2 source kit, its inherited v6.1 material and provenance ZIP, and adds a frozen sourced checklist, owner overlay, readiness ledger, upstream project research, exact G0–G10/18-module crosswalk and a tested review-handoff correction. It does not include a working desktop app or model/database connector. Product runtime findings remain unverified.

## Build and validate

Historical v6.3 instruction (do not run in this package): `python build_v63_bundle.py` created a v6.3 archive in its original layout. That builder is disabled here. Use the active v6.4 `python build_v64_bundle.py` command documented above.

The package excludes `.git`, `__pycache__`, pytest caches and `.pyc` files. It does not install dependencies, download model artifacts, connect to live sources, publish or change account/system settings.

The baseline measured results are synthetic SQLite only. No actual SQL Server connector, model call, local document parser, app UI, enterprise load or client pilot is included. See the report for exact limits and prioritized proof work.
