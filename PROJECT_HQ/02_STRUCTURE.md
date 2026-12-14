# Workspace Structure

## Root: `C:\Users\lenovo\Desktop\Auto_RAG\`

| Path | Purpose | Status |
|---|---|---|
| `PROJECT_HQ\` | Durable project base, status, rules, logs, and preserved `WORK_ORDERS\` | Active |
| `.claude\skills\` | 8 installed external project skills (with `SOURCE.txt` provenance) | Active |
| `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\` | v6.4 planning & specification kit (read-only unless authorized WO) | Active (ref) |
| `_backup_before_batchA\` | Full kit backup before Batch A (14 Dec 2026) | Read-only |
| `_backup_before_batchB1\` | Full kit backup before Batch B1 (14 Dec 2026) | Read-only |
| `_backup_before_B2a\` | Full kit backup before Batch B2a (14 Dec 2026) | Read-only |
| `_backup_before_K1\` | Full kit backup before Kit Fix K1 (14 Dec 2026) | Read-only |
| `CLAUDE.md` | Root session entrypoint pointing to `PROJECT_HQ\README.md` | Active |
| `.git\` & `.gitignore` | Local Git repo at `Auto_RAG` root (baseline commit `be2909965f5f0a6b13ad1cb7908f9867a634f2b8`, 427 files tracked; `_backup_*` ignored) | Active |

## Planned Product Code Location

**Not created yet; decided in G0/G1 work order.**

## Key Folders Inside `auto_rag_v6_4_agent_kit\`

- `00_OPUS_HANDOFF.md`, `CLAUDE.md`, `AGENTS.md`, `CONTEXT.md`, `AutoRAG_*.md` — Top-level v6.4 handoff, governance, skills guide, preimplementation reference, and refresh research.
- `business_formula_library\` — Reference WFM/CC formula catalog and JSON (`cc-wfm-reference-*` marked historical/non-authoritative vs pack v2.0.1).
- `provenance\` — Frozen `AutoRAG_v6.1_Core_Kit.zip` and `AutoRAG_v6.2_Team_Kit.zip` (historical only).
- `source_v6\` — Archived v6 bundle metadata (`ARCHIVE_NOTE.md`, historical only).
- `CX_Knowledge_Assistant_Build_Kit\` (`I`) — Inner working kit:
  - `.claude\agents\` (13 role profiles; `senior-rag-auditor.md` deprecated) & `.claude\skills\` (23 kit skills)
  - `docs\` — PRD, architecture, ADRs (`001–008`), `OWNER_DECISIONS.md`, `REUSE_MAP.md`, `PRODUCT_GAPS_2026-12-14.md`, `AI_TEAM_ROLE_SHEET.md`, `KIT_USAGE_POLICY.md`, `KIT_FILE_MAP.md`, `V6_2_GATES_G0_G10.md`, `V6_SKILL_INVOCATION_MATRIX.md`
  - `config\` — `config.schema.yaml` (198 settings, 11 locked), `default.yaml`, `v6-defaults.json`, `v6_1-core-defaults.json`
  - `domain\packs\contact_center_wfm\` — First use-case pack (`definitions.yaml` v2.0.1, `manifest.yaml`, `plugins\{erlang_c,driver_decomposition,backlog_flow}.py`, `SPEC.md`)
  - `poc\` — Synthetic SQLite fixtures (`cc_poc_reference.sqlite`, `retail_minimal`), golden questions, `mock_intranet.py`, `run_core_harness.py`, `validate_fixtures.py`
  - `tests\` & `tools\` — 81 unit tests (`unittest discover`) and kit/skill/review-record checkers
