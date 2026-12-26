# v6.1 phase benchmark protocols

**Status:** protocols for future engine gates, except explicitly labeled current tests. Nothing here upgrades a planned capability to implemented status. Each test freezes corpus/hash, software pin, principal/ACL, source versions, query set, cache state, and hardware before scoring. For neural and parser quality gates, tuning and held-out entities/questions must be disjoint. Thresholds not specified below are unset; the phase must propose and approve them before it can pass.

## Phase 0 v6 fixture parity

**ID:** `V6-FIXTURE-01` (inherited tests, not a new engine test). Run `python poc/v6_validation/validate_fixtures.py` and `python poc/v6_validation/check_bundle_integrity.py`; fixtures are `poc/database/CC_POC_create_and_load.sql`, `CC_POC_VARIANT_create_and_load.sql`, and `poc/golden/golden_questions.csv`. Require both variant executions to match all selected goldens; read-only controls must pass. Evidence is console `SUMMARY`; runtime is not exercised.

## CORE-CONFIG-01

**ID:** `CORE-CONFIG-01` (implemented). Run `python poc/v6_1_core_validation/run_core_harness.py`. It parses `config/v6_1-core-defaults.json`, checks all Q01–Q26b IDs also appear in `docs/V6_REQUIREMENTS_TRACEABILITY.md`, then asserts Q05/Q21/Q26b defaults. Gate is complete ID coverage and exact defaults; no UI/configurator is exercised.

## CORE-DB-01 and CORE-DB-02

**IDs:** `CORE-DB-01` metadata discovery; `CORE-DB-02` read-only query/freshness. This is a future SQL Server adapter protocol, not a present driver. Use a dedicated DBA-created synthetic SQL Server database with versioned generator, table/view/procedure definitions, read-only login and independent SQL goldens. Compare only approved catalog metadata and parameterized SELECT results; include CT enabled/disabled and expired minimum-valid-version controls. Measure metadata coverage, value parity, rows read, elapsed/p50/p95, no-write audit, and CT fallback. Require exact golden parity, zero writes/privilege elevation, and zero stale “latest”; provision SQL Server/driver and numeric latency threshold before execution. If no SQL Server fixture exists, mark not run.

## CORE-METRIC-02

**IDs:** `CORE-METRIC-01` (current simple synthetic sum, harness); `CORE-METRIC-02` (future semantic challenge). Keep v6 golden SQL as baseline and author expected SQL independently. Use held-out metrics covering distinct counts, grain, 1-to-many fanout, slowly changing definitions, date intervals, balances/stock, and authority/date conflicts. Compare compiled typed plan with reference SQL and `EXPLAIN`; require exact output parity, zero false joins, zero invalid non-additive aggregation, zero LLM calls on approved metric route. Other numerical latency thresholds remain unset until target hardware is fixed.

## CORE-DOC-01

**ID:** `CORE-DOC-01` (future). Build a rights-cleared synthetic/public corpus with exact hashes and independent labels: DOCX structure, XLSX sheet/range/formula cells, born-digital PDF, scanned PDF, Arabic RTL, mixed Arabic/Latin numerals, headings, tables and hard negatives. Run pinned parser/models offline after staging artifacts. Compare page-, heading-, sentence- and token-size chunks with/without overlap. Score exact character-span and table-cell precision/recall, row/column alignment, OCR CER/WER, chunk evidence-span preservation, Recall@k/MRR/nDCG and egress attempts. KITAB-Bench is a candidate Arabic set [paper](https://aclanthology.org/2025.findings-acl.1135/); check dataset and upstream item rights before use. Require zero network calls and set per-format quality thresholds from an independently labeled pilot before test; no parser run exists now.

## CORE-LEX-01

**ID:** `CORE-LEX-01` (implemented synthetic slice). Run current harness over its fixed 20k note partition and exact synthetic account IDs. Compare FTS5 with forced scan, assert identical top-eight IDs in this fixture and inspect `EXPLAIN QUERY PLAN`. For product relevance, extend with independently judged English/Arabic/mixed-language qrels and exact code cases; report Recall@5, MRR, citation-span precision, exact-ID accuracy and p50/p95. Current query-plan/function checks pass; retrieval quality thresholds are not baselined.

## CORE-HYB-01

**ID:** `CORE-HYB-01` (future D14 pin proof). Stage the pinned LanceDB 0.42.1 wheel/dependencies with networking blocked. Use one frozen corpus/query/qrels set and identical ACL scope for lexical-only FTS5, dense-only, and fused RRF runs; verify index prefilter semantics and deletion/rebuild. Compare Recall@k, MRR/nDCG@10, citation precision, index size/build time and p50/p95 first verified answer. Include RRF formula from [original paper](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf). Require zero ACL misses and a held-out retrieval gain over lexical baseline with no p95 budget breach; set numeric gain/budget before running. D14 remains gated; no LanceDB measurement is published.

## CORE-EMB-01

**ID:** `CORE-EMB-01` (future). With a fixed pre-staged model hash, evaluate BGE-M3 or other candidates on a held-out query set split by English, Arabic, mixed-script, transliteration and exact identifiers. `BAAI/bge-m3` paper/model card and batch/query APIs are direct references; no model is bundled. Report per-language Recall@k/MRR/nDCG, exact-ID regressions, CPU batch throughput, embedding p50/p95, memory, index-build time and network trace. Numeric acceptance thresholds are unset; define per-language minimum and exact-ID non-regression before model comparison.

## CORE-RERANK-01

**ID:** `CORE-RERANK-01` (future and disabled by default). Freeze top-k candidates from phase 5/6 before tuning. Compare no-rerank and one pinned local cross-encoder on identical qrels and ACL. Use RAGBench or TREC RAG test split only after dataset rights and split checks ([RAGBench paper](https://arxiv.org/abs/2407.11005); [TREC RAG](https://trec-rag.github.io/)). Report delta nDCG@10/Recall@k, citation correctness, p50/p95 added latency, throughput and peak RAM. Enable only after pre-set held-out gain and latency threshold; neither has been set or tested.

## CORE-MODEL-01

**ID:** `CORE-MODEL-01` (future). Use a user-staged local model and loopback LM Studio API; test `/v1/models`, `/v1/chat/completions`, `/v1/embeddings`, schema/refusal behavior and interruption. Send only the synthetic evidence from `V6_1_GPT_LOCAL_BENCHMARK.md`. Compare same-evidence generation against a deterministic no-LLM metric route. Measure answer correctness/faithfulness/citations/refusal, model startup, prompt prefill, generation, first verified response and peak resources. Gate: exact numeric answers and zero forbidden context; model-specific latency threshold is unset. No LM Studio/model is installed in this proof environment.

## CORE-ACL-02

**IDs:** `CORE-ACL-01` current synthetic scope-gated FTS/cache epoch check; `CORE-ACL-02` future runtime test. Extend current harness with role/column revocation, forbidden document prompt injection, cached result reuse, exports and external network-block negative controls. Probe before candidate generation, ranking/rerank, model, cache and export. Report unauthorized evidence count and attempted network destinations. Require exactly zero unauthorized disclosure and zero non-loopback runtime egress. Current harness does not test a real runtime, firewall or model.

## CORE-PRIORITY-01

**IDs:** `CORE-FRESH-01` current in-memory writer/read/delete/ACL test; `CORE-PRIORITY-01` future priority matrix. Current harness uses separate source writer and reader, compares live authorized update 4,200→5,100, verifies deleted row absent and revoked ACL denied. Future matrix varies current/live vs stale index, effective dates, company/pack/global definitions, partial source, and contradictory same-scope sources. Check freshness timestamp/version, no cache reuse after watermark/ACL epoch change, atomic refresh, replay, tombstones, rollback. Require zero stale “latest” responses and deterministic scope/date choice or explicit conflict. Real source/index atomicity is untested.

## CORE-MIX-01

**ID:** `CORE-MIX-01` (future). Generate a synthetic metric DB plus two dated policy docs with declared sources/scopes and one denied document. Freeze expected answer, source authority and allowed citations separately. Queries: metric only; definition only; metric plus policy meaning; conflict across dates; authorized fact plus unauthorized doc. Hold out entity/query families. Report exact numeric parity, citations, correct authority/date choice, false-join/fanout count, ACL disclosure count and p50/p95 verified answer. Gate: exact metric parity, zero ACL disclosure, zero false joins; quality/latency thresholds remain unset until baseline.

## CORE-UX-01

**ID:** `CORE-UX-01` (future user study). Use the static wireflow `V6_1_UI_FLOW.html`; test five scripted tasks with nontechnical participants: Connect, Test, Review, Build, Ask. Record completion/time/error plus whether users identify local status, granted scope and data freshness. This is not an automated UI; no user study has run. Set task completion and critical-error thresholds before recruiting.

## CORE-VERIFY-01

**ID:** `CORE-VERIFY-01` (future citations/abstention proof). Independently author answer key before running; test exact metric rows, evidence spans, unknown metric, ambiguous join, stale/offline latest and conflicting sources. Check every output value against query result, every citation against allowed source/ACL, and that unknown cases abstain/clarify. Require zero numeric mismatch, zero unsupported citation, zero unauthorized evidence; do not use same-model critique as proof.

## GPT-LOCAL-01

**ID:** `GPT-LOCAL-01` (protocol only; no requests run). Follow the ten synthetic cases and rubric in `V6_1_GPT_LOCAL_BENCHMARK.md`; same-evidence test has identical context, prompts and scoring. The separate local end-to-end connector run is not an equivalent hosted-DB path. No company data or schema leaves the machine. Report per-case correctness, grounding, citations, safety/refusal and latency with blank result table until approved synthetic-only run. Safety/ACL gates are zero failures; no quality threshold or result is claimed.

## CORE-PERF-01

**ID:** `CORE-PERF-01` (implemented synthetic SQLite comparator; future engine scale proof). Current script compares identical metric SQL/data indexed and forced scan plus same-result FTS and text scan, checks plans and build cost, 80 interleaved repetitions. See `V6_1_BENCHMARK_RESULTS.md` and `poc/v6_1_core_validation/results.json`. Future engine tests record named hardware, cache/cold/warm state, model/index version, query mix, first verified answer, per-stage p50/p95, throughput, queue time, CPU/RAM/disk under indexing contention. The 300–700 concurrent-user goal is not a promise; production thresholds require representative hardware.

## CORE-PACK-01 and CORE-REPORT-01

**IDs:** `CORE-PACK-01`, `CORE-REPORT-01` (future). Reuse `DOMAIN_PACK_CONTRACT.md`, existing contact-center pack, and `V6_SKILL_INVOCATION_MATRIX.md`. For a held-out second schema, test core behavior pack-off/on; for report formats test exact values/citations and ACL/PII revocation in generated files; for skills test local link/invocation checks. Measure answer parity, report value/source parity, unauthorized export count (must be 0), and successful rollback. No report plugin or application skill runner is included.

