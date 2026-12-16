WORKER RULES: no skills, no ~/.claude, no relays or other models.

# Task: G3 requirement map (research only; write ONE output file, edit nothing else, commit nothing)

Repo: C:\Users\lenovo\Desktop\Auto_RAG. Kit root: AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit (inner kit `I` = CX_Knowledge_Assistant_Build_Kit). Read-only toward all files except the output file below. Do not run build_golden.py, run_core_harness.py, build_v64_bundle.py. No internet.

Gate G3 "Knowledge layer" (I/docs/V6_2_GATES_G0_G10.md line 10): "Independently versioned company knowledge preserves source, scope, effective date, grain and authority." Tests: source/effective-date conflict test; metric grain/nonadditivity; atomic build/rollback; formula and pack provenance. CORE-METRIC-01 existing limited proof; CORE-METRIC-02 planned. Fail: stale, conflicting or untraceable fact presented as current.

Write `C:\Users\lenovo\Desktop\Auto_RAG\PROJECT_HQ\WORK_ORDERS\run-G3-map\G3-REQ-MAP.md` with these sections, every claim with file:line citations (quote short phrases verbatim):

1. Kit requirements for G3. Search the whole kit (docs/, contracts, PRD, TRACEABILITY.md, FIXTURES.md, ADRs, config.schema.yaml, v6-defaults.json / v6_1-core-defaults.json, skills under I/.claude/skills such as knowledge-lifecycle, metric-*, pack-*). For each requirement ID (e.g. CORE-METRIC-01/02, KNOW-*, PUB-*, MSG-*, PACK-*, SEM-* that touch knowledge, versioning, effective dating, grain, additivity, authority, provenance, atomic publish/rollback, conflicts, stale/max_age, OD-05/MSG-PUB-06): ID, one-line requirement, file:line, whether it is G3 scope or a later gate (say which gate and why). Mark each kit file as ALLOWED / RESTRICTED / HISTORICAL using I/docs or the kit's usage policy (PROJECT_HQ/06_KIT_USAGE.md); never treat HISTORICAL as a source.
2. Data model the kit expects for a knowledge item / fact / metric definition / pack: exact fields named (source, scope, effective_from/to, grain, additivity, authority/owner, version, formula, provenance hash, etc.), with citations. Note conflicts between kit files.
3. Conflict and precedence rules: what the kit says happens when two facts share subject+scope with overlapping effective dates or different authority; what is shown to users (message IDs).
4. Atomic build / rollback / publication: what the kit says (staging, swap, manifest hash, rollback to previous version, max_age, OD-05 block). Cite PUBLICATION_CONTRACT.md and ACCESS_CONTRACT.md lines.
5. Existing proof: what CORE-METRIC-01 currently proves and where (file + test name); what CORE-METRIC-02 must add. Search kit tests and repo `autorag/` (engine, proofs, tests).
6. Existing repo code reusable for G3: list modules in `autorag/engine/` and `autorag/tests/` relevant (pack_validator.py, config.py, audit.py, discovery outputs/snapshot JSON format, join_evidence.py), with what each offers G3 (function names, line numbers). Also how G2 discovery output (snapshot JSON, relationship labels) can be the input for G3 (cite fields).
7. Settings: existing config keys related to knowledge/publication/max_age in autorag/config/*.yaml and the kit config.schema.yaml (key, default, file:line). Which new keys G3 would need (OWN-10: no hard-coded values).
8. Reuse-first candidates already approved in the kit: read I/docs/REUSE_MAP.md and list every row relevant to G3 (versioning, SQLite/transactions, hashing, YAML/JSON schema validation, pydantic, sqlglot, formula parsing/evaluation, date handling), with row text, status (approved/rejected) and pinned version/licence if given. Also list what is already installed in the repo's pinned deps (autorag/pyproject.toml, autorag/requirements-ci.txt, autorag/manifests/offline_manifest.json, autorag/manifests/LICENCES) that G3 can use with NO new dependency.
9. Carried G2 items (PROJECT_HQ/WORK_ORDERS/WO-G2-DISC-STAMP.md lines 66-87): for each, say whether G3 needs it (yes/no + one-line reason).
10. Open questions / contradictions you found.

Keep it factual; no plan, no recommendations beyond section 9. Final message: the output path plus a 10-line summary.
