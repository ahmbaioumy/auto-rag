# WO-G4-QA — QA answer routing and permitted evidence (plan v2)

Status: proposed plan; implementation requires the applicable PM stamp and separate authorization. Gate G4; Tier-F; Lean bar, 2026-12-21. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K\docs\REUSE_MAP.md:1-56`; `K\docs\V6_2_GATES_G0_G10.md:11`; `K\docs\SEMANTIC_QUERY_PLANNER.md:41,88` (including R12 plan certificate); `K\docs\contracts\SEMANTIC_CONTRACT.md:81-108,147,259-281,419-435`; `K\docs\contracts\ACCESS_CONTRACT.md:46-55,77-110`; `K\docs\contracts\TRACEABILITY.md:15-28`; `K\config\strings.en.yaml`; `K\config\config.schema.yaml`; `K\domain\packs\contact_center_wfm\definitions.yaml`. Confirm exact active line mappings before implementation.
- No skills are authorized by this plan. No new dependency without licence, transitive dependency, offline-vendoring and PM review.
- **Builder lanes (load order GPT → agy → claude-alt):** oracle-checked metric code is NEVER GPT Luna (A7); assign it to agy Hydrogen or claude-alt Sonnet. Fixture authoring by a model other than the metric builder, docs, and other non-metric parts may use Luna. Builder identity and handoffs are recorded per session.
- **Review/Lean bar:** two builder sessions (S-A, S-B), then one gate audit and one result challenge by independent eligible reviewers; tag findings `GATE-BLOCKING` or `BACKLOG`. One fix round, then verify-only. No per-step review rounds and no “3 rounds per step” language. PM is final judge.
- **OWN-10/19:** zero hard-coded operational literals, proven with `autorag/tests/test_literal_scan.py`; every new config key has full `K/config/config.schema.yaml` metadata (label, default, recommended value, help, safe range); create `PROJECT_HQ/WORK_ORDERS/G4-MANUAL-DRAFT.md` with manual/glossary entries. No settings UI exists in `autorag/`; settings UI save/restart proof and loopback web app belong to G8. S2 proves the Python engine vertical slice directly.
- Synthetic data only, except authorized read-only acceptance queries against the owner’s local SQLEXPRESS dummy DB. No company data, internet/runtime egress, admin requirement, or password in files. Bind any local service to `127.0.0.1`; `privacy.mask_customer_data` defaults ON. Never run `build_golden.py` or `run_core_harness.py`; `build_v64_bundle.py` is allowed only with `--check`.
- Before any approved kit edit, create a complete `_backup_before_G4/` backup. Restamp/validate the kit with `build_v64_bundle.py --check` only.

## Gate and coordination contract

G4 passes only when held-out positive and negative questions select the correct metric/SQL, identifier, text, mixed or refusal path; metric values and evidence are exact and permitted; citations/spans are correct; ACL is enforced before retrieval/ranking/cache and rechecked before release; and there are no wrong numbers, privacy leaks, or security holes. Runtime proof is offline. Preserve the gate’s task-value condition with this utility bar: **100% correct route plus value/citation on held-out answerable positives across all four answer routes, 0 false abstentions on answerable positives, and 100% refusal on negative/unanswerable cases.** Cases must be nonempty and expectations independently authored.

**G4/G5 coordination (mandatory):** G5 S0 freezes `PROJECT_HQ/WORK_ORDERS/G5-REFRESH-CONTRACT.md` and its typed interface first; G4 reads and consumes that contract. G5 owns `knowledge_store.py`, `knowledge_resolve.py`, `sql_connector.py` completeness work, and `egress_guard.py` edits; G4 reads/uses these and does not edit them. G4 owns routing, SQL/metric compilation, response assembly and evidence presentation. G5 closure runs against the G4 answer path (or the G5 S0 frozen minimal entrypoint followed by a G4 closure rerun).

Shared edits are strictly sequenced, never concurrent: (1) G5 contract/interface, G5 writes then G4 reads; (2) `K/config/strings.en.yaml` and `K/config/config.schema.yaml`, coordinated single sequenced edit/PR or disjoint-key handoff with one backup; (3) `autorag/engine/config.py`, sequenced schema/validator changes; (4) G5-owned `knowledge_store.py` and `knowledge_resolve.py`, G4 read/use only; (5) G5-owned `sql_connector.py` completeness edits, G4 read/use only; (6) G4 read/use of `egress_guard.py`, G5 owns any G5 integration edit; (7) `autorag/tests/test_literal_scan.py` and G4 manual/glossary draft. Confirm file ownership and handoff before each shared-file change.

## Exact carried KPI and SQL contract

The eight KPIs are the eight entries with `formula_variants` identified in the WFM definitions’ change note: **AHT, UTILISATION, CES, QA_SCORE, IVR_CONTAINMENT, ABSENTEEISM, ADHERENCE, RPC_RATE**. Rule: include every KPI named in that change note as now carrying `formula_variants` (exactly eight); use its declared active variant and pack parameters, without silently selecting or redefining a variant. Keep WFM names and constants in the WFM pack, not generic core.

`EXPLAIN` parity means the semantic planner’s **plan certificate (SEMANTIC_QUERY_PLANNER.md R12) agrees with the compiled SQL plan/AST and execution semantics**, with parity checked against independent expected results; AST assertions alone are only a floor. `metric_guards.Measure` gains `column_type` so `SUM(int)` can safely emit `CAST(... AS BIGINT)` before aggregation; unknown types fail closed. `sql_guard.py` must narrowly allow `exp.National` and the required `CAST(... AS BIGINT/FLOAT/DATE)` forms. Test these generated forms first; make the narrow allowlist edit if needed because current G3 non-ASCII metric SQL fails closed at `sql_guard`.

Acceptance parity follows the G3 pattern in `autorag/tests/test_g3_tsql_parity.py`: run live read-only T-SQL `VALUES` CTE cases through `ReadOnlySqlConnector` against local SQLEXPRESS for 32-bit `SUM(int)` overflow, all eight named KPIs, and `month_key` month/year and half-open boundary cases. Compare with independent expected values and the equivalent fixture case. On unconfigured CI only, mark explicit `_LIVE_SKIP` with reason; do not count skipped live cases as local acceptance evidence. Keep static AST, parameter-binding, cast and dialect assertions in all environments. Do not ban SQL Server use: only the owner’s dummy DB and read-only application connector are allowed.

## Known failure classes

Carry this checklist into both session briefs and mark owned checks:

- [ ] Unicode/encodings and names-as-data: hidden names must not leak via labels, filenames or HTML.
- [ ] T-SQL dialect: `N''` literals, `AVG` over `CAST DOUBLE`, `SUM(int)` overflow, CI collation, reserved words and dates.
- [ ] Fail-closed: refusal beats guess; unknown `latest` fails closed.
- [ ] Non-vacuous tests: no empty lists; no expected value taken from the product under test; no caught-and-ignored exceptions.
- [ ] Offline: bind `127.0.0.1`, zero egress, per-process guard.
- [ ] OWN-10 zero hard-coded values: `test_literal_scan.py`, complete schema metadata, manual/glossary draft; settings UI is G8.
- [ ] English-only questions: `MSG-SEM-05`.
- [ ] `privacy.mask_customer_data` default ON.
- [ ] ACL before retrieval and before release.

Crash/rollback harness is not a G4 item; publication crash/recovery is covered by G3 and G5.

## S-A — Freeze held-out oracle and build the answer engine

**Allowed work/files:** Freeze independent synthetic fixtures and oracle in `autorag/tests/fixtures/g4/**` and `autorag/testsupport/g4_oracle.py`; tests under `autorag/tests/test_g4_*.py`; `PROJECT_HQ/WORK_ORDERS/G4-MANUAL-DRAFT.md`; and narrowly scoped G4 product modules. Read the frozen G5 contract first. G4-owned/new: `answer_router.py`, `answer_verifier.py`, and `policy_gate.py` (or the agreed PolicyGate module name). Narrowly edit `formula_ast.py` to support declared pack-parameter substitution and `knowledge_import.py` if required. Must call/use `knowledge_resolve.py`, `knowledge_store.py`, `sensitive.py`, `audit.py`, and `egress_guard.py`; use `model_adapter.py` only if LLM prose is used. `knowledge_store.py`, `knowledge_resolve.py`, `sql_connector.py`, and `egress_guard.py` are read/use only per G5 ownership. `metric_guards.py`, `sql_guard.py`, `config.py`, test files, kit strings/schema and draft docs are editable only within the coordinated scope above.

S-A includes this five-line reuse confirmation (no separate scout):
1. Existing pinned components: `sqlglot`, `pydantic`, SQLite FTS5, `structlog`.
2. `answer_router`, `PolicyGate`, and `answer_verifier` are project-owned must-write components per `REUSE_MAP.md`.
3. Reuse G3's read-only connector and existing resolution, store, sensitive-data, audit and egress seams.
4. Add no dependency; if a gap requires one, stop for PM review of licence, transitive dependencies and offline vendoring.
5. Record exact paths/patterns reused and why they fit in the session evidence.

Before implementation, freeze held-out positives/negatives, route classes, citations, exact answers, SQL expectations, and independent oracle. Bind tests to **SEM-VER-005, SEM-LEAK-012, SEM-SWAP-021, SEM-VER-023, SEM-M8-018, SEM-LANG-024, CORE-MIX-01**. Cover swapped label/value pairs, off-by-one, ungrounded claims, prompt injection, English-only refusal, and a mixed SQL metric plus FTS5 text span under identical ACL scope. Explicitly authorize adding **MSG-SEM-01, MSG-SEM-02, MSG-SEM-03, MSG-SEM-05** to `K/config/strings.en.yaml`; use message catalogue keys, not literals. Do not edit shared kit/config files concurrently with G5.

PolicyGate must consume G5 contract types and implement default-deny; parent `DENY` inheritance; fail-safe row predicates (`ALLOW EXCEPT DENY`, null-safe `CASE`); D26 blocking of `secret` and `contact_data` columns; cache identity bound to principal, effective role scope, knowledge version, ACL epoch and source watermark(s); authorization before query/retrieval and again before response release. If epoch/access changes in flight, refuse or remove affected evidence and do not cache the response. Test row and column denial, inherited deny, cache partitioning, and pre-query plus pre-release checks.

For WFM pack parameters, allow only declared pack parameters with validated types/substitution; never arbitrary formula injection or SQL text. Metric builder supplies `Measure.column_type`, safe widening, and typed SQL. Test `sql_guard` handling of `exp.National` plus only required CAST forms before changing its narrow allowlist. Establish S0/S-A red tests and independent oracle provenance; do not run the gate proof yet.

## S-B — Mixed-route integration and gate proof

Integrate all routes in the Python engine vertical slice. Add `autorag/proofs/prove_g4_qa.py` and only necessary narrow integration edits. Demonstrate metric/SQL, identifier, text and mixed paths; exact WFM results; citation/span checks; refusals; masking; per-process offline enforcement; ACL event order and pre-release recheck. Include local read-only SQLEXPRESS parity cases described above and record `_LIVE_SKIP` only for unconfigured CI. No G4 crash/rollback harness and no HTTP app/UI startup.

Produce `PROJECT_HQ/WORK_ORDERS/G4-EVIDENCE.md` with revision and file hashes, synthetic fixture/oracle IDs and nonempty case counts, route/value/citation outcomes, independent expected-value provenance, the eight KPI outcomes, SQL plan-certificate parity and `month_key` boundaries, local live T-SQL outcome (or CI skip marker), ACL row/column/cache/pre-release traces, mask/leak scan, offline evidence, dependencies, OWN-10 schema/manual/literal-scan proof, affected test output and review dispositions. Run the affected test modules during development and one final G4 proof; full suite remains CI per project policy. The final proof emits `G4_QA_PROOF_PASS` only when every gate bar above passes.

## Backlog and exit

Deferred to `PROJECT_HQ/BACKLOG.md` with owner and reason: PDF/DOCX/XLSX parsing and vector/hybrid reranking (G6); p50/p95 latency benchmarks and GPT comparison (G7); web UI and settings-page save/restart proof (G8); load ramp and scale security (G9); multilingual questions beyond `MSG-SEM-05`; fuzzy natural-language route discovery; broad SQL Server runtime integration beyond the authorized local read-only parity cases; advanced citation presentation, performance tuning and cosmetic polish. Do not defer any gate bar, required KPI, ACL control, or live local acceptance parity.

**Authorization boundary:** this is a plan only. It does not authorize implementation, kit edits, a commit, push, CI submission or gate closure. Execution requires the applicable PM plan stamp and separate recorded authorization. Preserve unrelated worktree changes.
