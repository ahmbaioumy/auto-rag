# Docs commit 2026-12-22 — notes (docs-g3-closed-and-decisions-2026-12-22)

## Waits for the S1-N kit step (kit files NOT edited here; backup + restamp + `build_v64_bundle.py --check` needed)
Change to "built-in runner (`bundled_llama_cpp`) is the default and recommended; `openai_compatible_local` is the admin-switchable option with a plain internet warning" (OWN-24). `K/` = `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/`.
- `K/config/config.schema.yaml:1769` default; `:1771` help; `:1773` description; `:1774` recommended (`:1771/1773/1775/1776` in the g6 worktree)
- `K/config/default.yaml:198` `engine_type`
- `K/config/v6-defaults.json:74` `model_engine` (and `:12` Q26a)
- `K/config/v6_1-core-defaults.json:5, :38, :61, :90`
- `K/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md:38`
- `K/docs/OWNER_DECISIONS.md:7, :46, :105` (also gets OWN-24/OWN-25 entries there; OWN-20..23 already exist in it)
- `K/docs/ADR-004-...md:8`, `K/docs/ADR-005-...md:11`, `K/docs/V6_3_START_HERE.md:11`, `K/docs/V6_REQUIREMENTS_TRACEABILITY.md:33`, `K/docs/PRD.md:7, :788`
- `K/CLAUDE.md:31`, `K/source_v6/CLAUDE.md:11`, `K/README.md:5`, `K/AutoRAG_Preimplementation_Reference.md:23`
- kit `AutoRAG_Agent_Skills.md:67` (local-llm-ops line)
- `K/poc/v6_validation/check_bundle_integrity.py:75-77` (Q26a default check, test; adjust only with the schema change)
- Also kit-side: OWN-25 admin "no customer data" confirmation, MSG-SEM-07/08 strings, G5 `release_check_min_length` (range 1-4) + the new refused-refresh message ("...Please refresh again.", next free id at the kit step), G6 chunk help text + MSG-DOC id, G9 MSG-SEC-11/12/13 — each in its own owner-approved kit step.

## Old-default texts changed in PROJECT_HQ (history kept)
`05_SKILLS.md:27`, `07_DECISIONS_LOG.md` D-REUSE-04, `09_BACKGROUND.md:9`, `README.md:3`, `06_KIT_USAGE.md:9`. Each now says: default from the S1-N build on; today's code still has the old default.

## Left out (reason)
- `WO-G9-S1N-plan-v1/v2/v3.md`, `WO-G9-S1N-STAMP.md` (old-default lines at v3:12, v3:100, STAMP:14): these exist only in the `Auto_RAG-g9` worktree/branch, not on master; the G9 worker must update them there (stamp line 5 "default unchanged until the owner decides" is now decided by OWN-24; the default switches with the S1-N build).
- `brief-batchA.md:24`, `brief-audit-batchA.md:13`, `start-audit-B.md:74`: historical work orders; history kept untouched.
- Worker-brief-only instructions in the queue (run orders, who audits which run, ordering of chores, the G6 "Sol re-check -> start step 0" dispatch, G4 oracle chores/moves, test-run slot orders, brief file names): not project documentation.
- Plan files (`WO-G7/G8/G10-plan-v3.md` etc.): not edited (no plan edit); stamp notes only.
- Per-gate "forbidden places" paths of the G4 oracle: not written into a committed doc (they name sealed locations; they live in the builder brief).
