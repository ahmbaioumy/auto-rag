# v6 fixture proof results

**Run date:** 2026-12-13. **Interpreter:** Python 3.13. **Scope:** inherited SQLite fixtures + in-memory synthetic freshness protocol. This is not an application-engine test. The source ZIP contains no engine/runtime, and no SQL Server service availability was established.

## Executed evidence

Command: `py -I poc/v6_validation/validate_fixtures.py`

| Check | Result |
| --- | --- |
| Reference SQL IDs present in base and renamed reference files | PASS: all selected 26 (G01–G22, RC1, RC2, RC5, W1) |
| Read-only SQL fixture query executions | PASS: 52 total, 26 against each original and renamed SQLite fixture; row counts and numeric result payload parity match |
| Source-write negative control | PASS: `DELETE` refused on both fixture DBs opened with `mode=ro` |
| Q26b in-memory simulated writer/reader | PASS: 8 checks covering initial live read, changed value, inserted row, deleted row, ACL revoke, connector write denial, pre-commit failure preserving active snapshot, replay idempotence |
| Service level grain trap | PASS: correct weighted/aggregate result = **64.37389771%**; naive interval-percentage mean = **76.05765079%** |
| False interval-only fact join | PASS: 284,107 offered becomes 1,704,642 (**6×**); 282,443 forecast becomes 1,694,658 (**6×**) when queue fact is joined to WFM fact on timestamp alone |
| Date-only daily-to-interval join | PASS: daily closing-balance sum 19,082 becomes 5,495,616 (**288×**) when email daily fact is joined to 288 queue intervals/day by date alone |
| Non-additive balance example | PASS: Nov 19–26 daily closing backlog sums to 13,702; correct point-in-time close on Nov 26 = **2,884** |
| WAPE vs unweighted MAPE | PASS: actuals 100/900, forecasts 80/990: WAPE=11%; unweighted interval MAPE=15% |

The synthetic Q26b writer and reader used separate connections to one shared in-memory SQLite database; the simulated writer is not the connector. The connector connection set `query_only`, fetched current rows and source/ACL versions on every “latest” call, and observed a changed row/delete/revocation immediately. The pre-commit failure and replay checks exercise a small in-memory protocol, not a production transaction engine. No on-disk DB was modified by this harness.

## Existing pack checks

Command: `py domain/packs/contact_center_wfm/tools/validate_pack.py domain/packs/contact_center_wfm/definitions.yaml`

PASS after v6 proposed CC/WFM pack edit: YAML/structural validator accepted pack v2.0.1 with **180 KPIs**, 234 standard fields, 166 glossary terms, 36 validation rules, 15 driver chains, and 20 benchmarks. Existing informational warning: 16 measure fields unused by a KPI formula (`amd_machine_detected`, `available_agents`, `backlog_opening`, `backlog_within_sla`, `callbacks_offered`, `consult_time`, `cost_technology`, `early_logout_time`, `forecast_horizon_days`, `forecast_received`, `headcount_opening`, `nps_score`, `overflowed_in`, `required_scheduled_agents`, `transfer_flag`, `wip_closing`). Structural validator pass does not prove metric meaning, type/unit/grain correctness, or source authority.

Command: `py domain/packs/contact_center_wfm/tools/check_erlang.py`

PASS: inherited reference vectors for Erlang C (3), Erlang B(10E,15), Erlang A limit as abandonment→0, and Erlang A flow/Little’s Law. These validate the inherited script’s specific equations/vectors only; they do not validate Erlang X (still unsupported), asynchronous channel assumptions, source modeling, or production metric calculations. The helper prints a generic third-party chat-concurrency attribution; that attribution is not adopted as a formula source by this v6 kit.

Command: `py -I poc/v6_validation/check_bundle_integrity.py`

PASS: 40 changed/new Markdown documents have valid local links; Q owner config IDs and Q26a/Q26b defaults parse; all owner requirements R01–R26 are mapped to explicit config choices; public website import is disabled by default and requires explicit admin action; embedded formula library has 120 unique IDs and source/CC-annex/crosswalk JSON parse; CC manifest/definitions both say 2.0.1; 21 inherited skills and matrix are present; `.git` and runtime `engine/` are absent as expected.

## Not run / not proven

* Product runtime, installer, model connector, authorization enforcement, live source query engine, atomic persistent refresh, external network monitoring, local offline model, parser/OCR quality, no-admin Windows launch, SQL Server fixture, concurrency or throughput: **not run**; source archive has no application code.
* The 52 query runs execute hand-authored reference SQL on the fixtures; they do not generate SQL from natural language and do not compare against the textual golden answer for semantic correctness. Numeric parity across renamed fixtures alone does not prove all entity-label resolution.
* No held-out/unseen evaluation set, model ablation or independent Senior RAG Auditor sub-agent verdict is included. A separate manager review rejects v5.6 as-is and accepts the hybrid layered architecture for the revised kit; see the handoff report. This is not a substitute for the required senior auditor.
* Benchmark values, universal formula coverage percentages and 300–700 concurrent capacity are not claimed.
# v6.1 core synthetic proof addendum (2026-12-13)

See `V6_1_BENCHMARK_RESULTS.md` and `poc/v6_1_core_validation/results.json`. Six IDs pass: `CORE-CONFIG-01`, `CORE-METRIC-01`, `CORE-LEX-01`, `CORE-ACL-01`, `CORE-FRESH-01`, `CORE-PERF-01`. This is a local synthetic in-memory SQLite harness (50,000 facts, 20,000 text rows), not SQL Server, vector, model, app, security-pentest, packaging, or capacity proof. It does not close any future implementation gate listed in the v6.1 matrix.

