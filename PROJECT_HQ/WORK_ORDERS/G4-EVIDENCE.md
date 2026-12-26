# G4 evidence

## S-A reuse confirmation

1. Existing pinned components: `sqlglot` (plan tree, SQL guard), `pydantic` (config), stdlib SQLite FTS5 (`text_route.py`). `structlog` is not yet used by the new modules.
2. `answer_router`, `policy_gate`, `answer_verifier` are project-owned must-write components (`REUSE_MAP.md` section 2: items 2, 3, 5).
3. Reused seams: `metric_guards.plan_metric`, `formula_ast.check_formula`, `sql_guard`, `sensitive.SensitivePolicy`, `knowledge_model.redact_hidden`, `refresh_contract` types. Not yet wired: `knowledge_store`, `knowledge_resolve`, `audit`, `egress_guard`, `sql_connector` (S-B integration).
4. No dependency added.
5. Patterns: the G3 decision-or-refusal plan (`metric_guards.Decision`), the G3 network-blocked test guard (`testsupport/g3_netguard.py`). They fit because a refusal builds no SQL and tests run offline.

S-A is not a gate proof. S-B adds routes end to end, live T-SQL parity and the proof.
