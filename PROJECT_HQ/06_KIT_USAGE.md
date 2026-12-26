# Kit Usage Policy Summary

Source: [KIT_USAGE_POLICY.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/KIT_USAGE_POLICY.md) and [KIT_FILE_MAP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/KIT_FILE_MAP.md) (preserved copy in `WORK_ORDERS\KIT_FILE_MAP.md`).

## Precedence Order (Highest First)

1. Current session / work order / tool permissions and owner authorization.
2. `00_OPUS_HANDOFF.md` and active v6.4 clauses in outer/inner `CLAUDE.md`, `AGENTS.md`, `CONTEXT.md`.
3. `docs/OWNER_DECISIONS.md` (`P1–P4` 2026-12-14 and `Q01–Q28`/`Q26a/b`; supersede conflicting older wording; the Q26a default engine is partly superseded by `OWN-24`, from the S1-N build on).
4. `docs/V6_3_START_HERE.md` (active v6.4 G0–G10 despite inherited filename), v6.4 research delta, current ADRs/specs/contracts, and `config.schema.yaml`.
5. Readiness reports, test assets, and research (evidence with limits; generated indexes/manifests are inventory, not requirements).
6. Superseded/history files, old v5–v6.3 instructions, and frozen provenance ZIPs (historical only — never build from them).

## Kit File Counts (`KIT_FILE_MAP.md` — 248 Files Total)

*(Updated in `setup-final-fix`: +8 `docs/contracts/*` (ALLOWED) and `tests/test_review_record_tiers.py` (RESTRICTED) = 248. Originally 237 files / 38 ALLOWED before `KIT_FILE_MAP.md` and `KIT_USAGE_POLICY.md` were added in K1-fix3; the archived copy in `WORK_ORDERS\KIT_FILE_MAP.md` is the pre-fix3 237/38 snapshot.)*

| Status | Count | Rule |
|---|---:|---|
| **ALLOWED** | 48 | Active handoff, owner decisions, build rules, current specs/ADRs/schemas (includes `KIT_FILE_MAP.md` & `KIT_USAGE_POLICY.md`). |
| **RESTRICTED** | 150 | Usable only when stated condition is met (e.g., `contact_center_wfm` pack is use-case/test only; synthetic fixtures are not runtime proof; `business_formula_library/cc-wfm-reference-*` is stale vs pack v2.0.1). |
| **HISTORICAL** | 50 | Superseded v5–v6.3 artifacts, provenance ZIPs, prior audits. Cite for lineage only; never build product behavior from them. |

## Files That Write When Run (Do Not Execute Without Explicit Authorization)

- `poc/generator/build_golden.py` (regenerates golden CSV/MD/SQL even on `--help`)
- `poc/v6_1_core_validation/run_core_harness.py` (writes `results.json`)
- `build_v64_bundle.py` (writes index, manifest, archive, and temp extraction; `--check` is the non-writing mode)
- Other POC SQL loaders/generators, `mock_intranet.py`, validators/checkers/harnesses/tests, and historical bundle builders (`build_v61..63_bundle.py` — never execute).

## Top 10 Most Valuable Kit Files

1. `00_OPUS_HANDOFF.md` — Release stamp, verification steps, scope, and G0 entry instructions.
2. `CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md` — Binding P1–P4, OWN-09, Q01–Q28, and D1–D30 register.
3. `CX_Knowledge_Assistant_Build_Kit/docs/KIT_USAGE_POLICY.md` — Precedence rules, build-from boundaries, and conflict resolutions.
4. `CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md` — Pinned OSS choices, D-REUSE-01..06, 6 must-be-written components, licence traps.
5. `CX_Knowledge_Assistant_Build_Kit/docs/PRODUCT_GAPS_2026-12-14.md` — Ranked contract gaps (B1–B3, M1–M11, N1) for `WO-K2`.
6. `CX_Knowledge_Assistant_Build_Kit/docs/AI_TEAM_ROLE_SHEET.md` — 14 governance roles, model ladder, Tier-S/Tier-F, human-only gates.
7. `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md` — Authoritative G0–G10 evidence gates and P4 rollout gating.
8. `CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md` — Workflow-to-skill mapping across kit + installed skills.
9. `CX_Knowledge_Assistant_Build_Kit/docs/PRD.md` — Product requirements, user journeys, and 198-setting config model.
10. `CX_Knowledge_Assistant_Build_Kit/docs/KNOWLEDGE_LAYER_SPEC.md` — Knowledge layer architecture, L1–L3 evidence, and atomic refresh design.
