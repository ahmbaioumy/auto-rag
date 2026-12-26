# Auto-RAG preimplementation reference for Opus

**Research snapshot:** 14 December 2026. **Purpose:** prepare an implementation agent to study reusable projects, algorithms, datasets, and validation practices before writing product code. This briefing is part of the v6.4 Research Refresh handoff package; its recommendations do not approve a dependency or claim product behavior.

**Verified source baseline:** `AutoRAG_v6.4_Research_Refresh.zip`, SHA-256 `e1dc4e0fcb997e63513468ff3d2b68f5c6f02422c53568126d64c930b8542c75`. The handed-off v6.4 package remains planning, research and synthetic proof, not an Auto-RAG application. Product connector, runtime ACL, model calls, SQL Server connector, scheduled execution, file ingestion, dense search and user interface remain unimplemented/unverified.

## Start here

Before proposing implementation, read the actual package in this order:

The archive root is `auto_rag_v6_4_agent_kit/`; the active project root is `auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/`. All subsequent package paths are relative to the archive root, irrespective of which duplicate copy of this reference you open.

1. `auto_rag_v6_4_agent_kit/00_OPUS_HANDOFF.md`, `auto_rag_v6_4_agent_kit/README.md`, and `auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/CLAUDE.md`.
2. `.../docs/V6_3_START_HERE.md` (the active G0–G10 guide, with an inherited filename) and `.../audit/V6_3_READINESS_REPORT.md` (historical readiness evidence).
3. `.../audit/V6_3_GATE_MODULE_CROSSWALK.md`, `.../audit/V6_3_EXTERNAL_CHECKLIST.json`, and `.../audit/V6_3_OWNER_ADAPTATIONS.md`.
4. `.../audit/V6_3_UPSTREAM_SOURCE_TRACE.md` for the pinned project code paths, exact defaults and call sequences; `.../audit/V6_3_RESEARCH_COMPARISON.md` for broader project and release notes.
5. `.../docs/V6_3_REVIEW_RECORD_SCHEMA.json`, `.../docs/V6_2_REVIEW_PROTOCOL.md`, `.../.claude/skills/autorag-team/SKILL.md`, and the relevant module staffing/role files.

The source trace contains two flow diagrams, a comparative code-path table, source defaults versus proposed test ranges, a repeatable benchmark recipe and prioritized gaps. Its pinned upstream source review is the technical source of truth for the project summary below. Public pages change: recheck exact commits, current release, package-path license, model/data terms, advisories and offline artifact closure immediately before an adoption decision.

## Binding product boundary and architecture

The product is a **local connector** between user-supplied interchangeable local model(s), a separate per-company knowledge layer, and the company’s existing database/file sources. It does not train a model or require source-data migration. Source credentials stay in the connector; model APIs receive only authorized evidence. The default POC is strict offline, one PC, standard-user, local browser UI. The first proof is a local model plus a synthetic/read-only source, answer with evidence, then observe an independently committed admin update. Enterprise/LAN access, remote AI, website import, production sources, and staff rollout remain separate gates.

```mermaid
flowchart LR
  Q[Question + user identity] --> P[Policy and source scope]
  P --> R{Route by intent}
  R -->|current numbers / exact IDs| SQL[Approved semantic plan → bounded live read-only SQL]
  R -->|document answer| D[Parse spans → exact/FTS5 + dense candidates]
  R -->|mixed question| M[Plan both branches with explicit authority/date/grain]
  D --> ACL[Filter permissions before candidates are exposed]
  ACL --> F[Fuse permitted lists; optional measured rerank]
  SQL --> E[Verify live value, grain, bounds, source and ACL versions]
  F --> E
  M --> E
  E --> L[Local model receives cited evidence, never DB credentials]
  L --> V[Independent answer / citation / numeric check]
  V -->|verified| A[Answer with timestamp and expandable evidence]
  V -->|unknown, denied, stale, ambiguous| X[Clarify or fail closed]
```

**Data authority rules:** use the live authorized source for “latest/current” facts, even between background refreshes. Scope and ACL precede scanning, ranking, fusion, cache, logging, model context, citations, and export. A background knowledge layer stores searchable/provenance metadata, not authority to override a current source fact. For a source refresh, stage changes; verify complete rows/docs, watermark, deletes and ACL; promote atomically; otherwise keep the previous valid generation and mark freshness unknown. Do not infer deletion from a failed or truncated poll. Company definitions have explicit authority, scope, valid dates and grain. A join is only a proposal until keys, cardinality, grain and negative controls support it.

## What comparable code actually does

These are code-study targets, not whole applications to copy. Pin and inspect a selected path again before reuse. The local v6.3 trace records exact symbols, module paths, observed tests/gaps and limitations.

| Project and immutable source | Observed flow worth studying | Reuse boundary and tests to adapt |
|---|---|---|
| **WrenAI** — [commit `6e8ac818d443eb3a42bd58f63b564a4b459c2da6`](https://github.com/Canner/WrenAI/commit/6e8ac818d443eb3a42bd58f63b564a4b459c2da6). [`WrenEngine.dry_plan` / `_plan`](https://github.com/Canner/WrenAI/blob/6e8ac818d443eb3a42bd58f63b564a4b459c2da6/core/wren/src/wren/engine.py#L921-L944); [`query`](https://github.com/Canner/WrenAI/blob/6e8ac818d443eb3a42bd58f63b564a4b459c2da6/core/wren/src/wren/engine.py#L950-L1050). | SQLGlot parses/qualifies SQL; the engine identifies semantic models/fields, creates a minimal manifest, expands model/view SQL and CTEs, then validates the planned SQL. The generic `query()` API has `read_only=False` by default; an optional caller flag is not a safety boundary. | Study semantic model/plan contracts and AST validation. Keep connector read-only policy unconditional and use a DB identity with no write grants. Test multi-statement, mutation hidden in expanded views/CTEs, unknown tables/functions, limits and ambiguity. Wren’s README gives unit/E2E test commands; its multi-component Rust/Python stack is not a desktop drop-in. Apache coverage is path-dependent; inspect selected package license. |
| **Onyx** — [commit `6b210cbba5a811e78d3bd0c9a16b93dbdae1ff98`](https://github.com/onyx-dot-app/onyx/commit/6b210cbba5a811e78d3bd0c9a16b93dbdae1ff98). [`interfaces.py`](https://github.com/onyx-dot-app/onyx/blob/6b210cbba5a811e78d3bd0c9a16b93dbdae1ff98/backend/onyx/connectors/interfaces.py); [`indexing_pipeline.py`](https://github.com/onyx-dot-app/onyx/blob/6b210cbba5a811e78d3bd0c9a16b93dbdae1ff98/backend/onyx/indexing/indexing_pipeline.py). | `LoadConnector` full load, `PollConnector` incremental window, `SlimConnector` ID-only reconciliation, checkpoint iteration and permission sync are distinct paths. Ingest moves fetched items through processing, chunk/enrichment/embed, ACL attachment and index writes. | Adapt the lifecycle and test contracts, not its distributed service stack. Incomplete page, failed delete listing, ACL failure or bad checkpoint must not promote or advance watermark. The connector guide names test locations and parity requirements, but the trace does not claim an independently executed Onyx test. MIT vs enterprise paths differ; full topology needs services that conflict with POC constraints. |
| **RAGFlow** — [commit `c33cf3d741340164b2866548fa674e9e04bace20`](https://github.com/infiniflow/ragflow/commit/c33cf3d741340164b2866548fa674e9e04bace20). [`SearchDatasets`](https://github.com/infiniflow/ragflow/blob/c33cf3d741340164b2866548fa674e9e04bace20/internal/service/dataset/search.go); [retrieval testing guide](https://github.com/infiniflow/ragflow/blob/c33cf3d741340164b2866548fa674e9e04bace20/docs/guides/dataset/retrieval_testing.md). | Search resolves readable document scope/IDs first, then carries permission-checked IDs and retrieval parameters into its service. The documented user workflow separates parsing/chunk inspection, retrieval testing and chat. | Use the stage gates and ACL test idea, not its full deployment. Test query/config parity between retrieval preview and actual answer route; lexical-only/dense-only/RRF/rerank; Arabic, identifier, no-overlap and cited-span cases. Report settings as snapshot-specific because source/UI values differ by version. |
| **AnythingLLM** — [commit `53ac2230e3c7d90cc66c7cb31a61bab70862bda9`](https://github.com/Mintplex-Labs/anything-llm/commit/53ac2230e3c7d90cc66c7cb31a61bab70862bda9). [Lance provider code](https://github.com/Mintplex-Labs/anything-llm/blob/53ac2230e3c7d90cc66c7cb31a61bab70862bda9/server/utils/vectorDbProviders/lance/index.js#L432-L478). | Provider embeds query, runs cosine vector search, filters threshold and namespace/source metadata, then returns cited source metadata; a separate rerank path has its own candidate cap and latency. Desktop/local UX is single-player; desktop network discovery is an API exposure, not a secured multiuser browser UI. | Study the thin provider interface and simple desktop flow. Test repeated upsert/update/delete/reindex, source↔vector mappings, namespace isolation, ACL filtering and reranker failure. MIT license does not eliminate dependency/model terms or multiuser security work. |
| **SQLite FTS5** — [official reference](https://www.sqlite.org/fts5.html). | `CREATE VIRTUAL TABLE ... USING fts5(...)` maintains inverted token postings; parameterized `MATCH` queries retrieve lexical candidates; `ORDER BY rank` uses the default ranking, normally BM25. The documented default tokenizer is `unicode61` (Unicode 6.1); SQLite’s BM25 has fixed `k1=1.2`, `b=0.75`, and lower scores sort better. External-content synchronization is the application’s responsibility. Triggers do not backfill pre-existing content; use transactional insert/update/delete handling and integrity checks/rebuild. | Suitable local lexical/exact retrieval component, not Arabic morphology or semantic understanding. Benchmark it against an equivalent scan and labeled qrels. Existing synthetic FTS tests cover only toy rows; v6.3 adds a protocol test for external-content synchronization, rollback and integrity. |

**Other targeted materials already in the v6.3 source trace:** Docling for local document parsing/offline model-artifact requirements; LM Studio as an optional loopback local model API and simple setup UX reference; llama.cpp for controlled prompt-processing/generation/server measurements; SQL Server Change Tracking documentation for watermark expiry/fallback. These are not approved dependencies or validated deployments. LM Studio’s [official offline docs](https://lmstudio.ai/docs/app/offline) say local model use/server can work offline after model files are present; its [API docs](https://lmstudio.ai/docs/developer/core/server) describe OpenAI-compatible endpoints. Bind only to loopback in the POC; verify there are no telemetry/download/background calls under network denial. Model weights and license terms must be pinned independently.

**Observed settings are not target settings:** Wren’s generic `query()` uses `read_only=False` and optional `limit=None`; RAGFlow’s inspected retrieval UI guide lists similarity threshold 0.2, keyword/vector weighting 0.7/0.3, and rerank candidate count 64 with 64–256 UI range, while the pinned Go path exposes a rerank-count value of 100 in its retrieval request; this is an API/UI-version mismatch to resolve by runtime tests. AnythingLLM’s inspected Lance provider uses plain `topN=4`, threshold 0.25 and a rerank pool bounded from 10 to 50 (also capped by 10% of namespace). Its ingestion overlap fallback is 20 splitter units. Do not copy these values or treat cross-project scores as commensurate. Pin the exact component/config version and evaluate only on development data before freezing a held-out result.

## Algorithms, controls, and useful metrics

| Method | What it does | Correct use and common trap |
|---|---|---|
| **Constrained SQL / semantic layer** | Route current structured metrics and exact database values to a typed semantic plan plus live SQL. Resolve approved names, joins, filters, metric formula, time grain and user scope before execution. | SQL generation accuracy is not just syntactic validity. Validate one SELECT-only statement, expanded view/CTE AST, approved models/columns, row/time budgets and DB no-write principal. Check exact result, unit, grain, non-additivity and current watermark. |
| **Lexical BM25 / FTS5** | Term matching is strong for identifiers, codes, exact phrases and rare vocabulary; FTS5 BM25 normalizes by document length and term frequency. | Use parameterized `MATCH`; escape/control query syntax; return source span/ACL metadata. BM25 scores are not comparable to vector cosine scores. Validate indexing updates/deletes and Arabic token behavior; default Unicode tokenization alone does not stem Arabic. |
| **Dense vector retrieval** | Embedding maps semantically related text into vectors; nearest-neighbor distance finds paraphrases and cross-wording matches. | Score depends on chosen model, dimension, normalization, language and corpus. Pin embedder/model/tokenizer; measure English, Arabic and mixed language separately. Filter by ACL before candidate output. Embeddings are sensitive derived data and remain local under owner policy. |
| **Hybrid fusion / RRF** | Reciprocal Rank Fusion adds reciprocal rank contributions from lexical and dense ranked lists: `score(d) = Σ 1/(k + rank_i(d))`. The original SIGIR paper used `k=60` after pilot experiments; that is a paper setting, not an Auto-RAG default. [Primary paper](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf). | Apply ACL/source filters before each list enters fusion. RRF avoids pretending BM25 and cosine scores share a scale. Compare lexical, dense and RRF on the same qrels/candidate budget; tune `k` only on a dev split and report held-out quality/latency. Deduplicate IDs consistently. |
| **Reranking** | A cross-encoder or local model scores a shortlist jointly against the query; may improve ordering at greater latency and memory. | Use a fixed shortlist and bounded pool; compare its retrieval gain against p50/p95 cost, load and failure fallback. A reranker never grants permission. Do not use a generation model to silently authorize evidence. |
| **Metrics** | Retrieval: Recall@k, MRR@k, nDCG@k, success/coverage and per-language/source recall. SQL: execution/test-suite accuracy and exact numeric/grain parity. OCR: CER/WER plus table/layout structure. Answers: correctness, citation support/faithfulness, abstention, and usefulness. Performance: index/build cost, p50/p95 latency per phase and time to first *verified* answer, throughput/error/queue rate on named hardware. | LLM judges are diagnostic. Keep a blinded human-labeled subset and adjudicate disagreement. A high aggregate score can mask ACL failures, unsupported citations, wrong formulas or one weak language. A fast answer is not good if it was wrong, stale or unauthorized. |

### Worked business-data failure controls from the local kit

The actual v6.3 fixture suite demonstrates why grain and aggregation must be specified before schema auto-joins:

- A false interval-only join multiplies offered counts and forecast totals by **6×** in the fixture.
- A date-only daily-to-interval join multiplies daily balance by **288×**.
- A service-level daily recomputation is **64.3739%**, while the naive mean of interval SL percentages is **76.0577%** because intervals have unequal denominators.
- The correct weighted absolute percentage error (WAPE) fixture is **11%**; unweighted interval MAPE is **15%**.
- Closing balance/backlog is a point-in-time measure: report the latest balance, not a sum across dates.

These are fixture-specific examples, not universal numbers. Reproduce with `python poc/v6_validation/validate_fixtures.py` from the inner kit directory. Any discovered link remains a candidate until the intended keys, uniqueness, fanout, grain, ACL and independently calculated answers pass.

## Public datasets and evaluation: use carefully

Dataset counts and terms below reflect primary pages/papers checked on 14 December 2026. Obtain the exact artifact version, record hash/split, inspect its license and third-party content rights, then stage it locally. Public datasets test components, not company-specific definitions, permissions, freshness or value. Do not send private company data/questions to web search, benchmark vendors, GPT or any online evaluator.

| Source | What and how to use it | Limits, split hygiene and license/operations |
|---|---|---|
| **BIRD-SQL** — [NeurIPS paper](https://papers.neurips.cc/paper_files/paper/2023/hash/83fc8fab1710363050bbd1d4b8cc0021-Abstract-Datasets_and_Benchmarks.html), [official project/data page](https://bird-bench.github.io/). | 12,751 NL-to-SQL pairs, 95 databases, 33.4 GB, 37 professional domains; includes real-valued/dirty contents, external knowledge and efficiency pressure. Useful for schema/value linking, ambiguous values, SQL execution and safe query planning. Official page says dataset license changed to CC BY-SA 4.0 (2024). | Keep train/dev separate from blind evaluation; do not repeatedly tune against a test set. Verify exact release, DB permission and attribution. Do not execute any generated SQL outside an isolated disposable copy; product must reject writes. The paper’s score is not a company acceptance target. |
| **Spider 1.0 / Spider 2.0** — [Yale Spider page](https://yale-lily.github.io/spider), [Spider 2.0](https://spider2-sql.github.io/). | Spider 1.0 has 10,181 questions/5,693 SQL queries over 200 databases and 138 domains. Good cross-schema SQL composition and test-suite accuracy examples. Data page identifies CC BY-SA 4.0. Spider 2.0 is the successor for more realistic enterprise schemas/workflows; inspect its current subset/protocol before selection. | Spider 1.0’s test set is now released and its official leaderboard submissions stopped in 2024; it is therefore not a fresh hidden holdout. Prefer a new company-specific unseen/renamed DB split for generalization. SQL dialects and benchmark scope differ from SQL Server. |
| **LiveSQLBench** — [official site](https://livesqlbench.ai/), [repo](https://github.com/bird-bench/livesqlbench), [code license](https://github.com/bird-bench/livesqlbench/blob/main/LICENSE). | Officially lists Base-Lite (18 DBs/270 tasks: 180 read queries + 90 management tasks), Base-Full v1 (22/600), and Large-v1 (18 DBs/480 tasks, ~1K columns/DB, ~84K average prompt tokens, business-rule drift). Base-Lite SQLite variant exists. Test cases support execution-based correctness. Useful for realistic schema exploration, doc+DB knowledge and multi-step tool-planning stress. | Public JSON omits gold SQL/test cases/external knowledge to prevent leakage; access to full labels may require contacting authors. The repo code is MIT, but dataset terms are separate. Official quick eval uses Python dependencies, API configuration and Docker DB/eval services. It conflicts with the offline/no-admin POC unless an isolated permitted subset is separately staged. Treat all management tasks as negative controls; never let product-side tests write to source DBs. |
| **BEIR** — [NeurIPS paper](https://openreview.net/forum?id=wCu6T5xFjeJ), [official repository](https://github.com/beir-cellar/beir). | 18 heterogeneous public retrieval datasets across tasks/domains; useful to compare lexical, sparse, dense, late interaction and reranking generalization. Choose only a small relevant dataset such as FiQA or NFCorpus for pipeline sanity, not all datasets as one score. | BEIR explicitly says it does not grant rights to component datasets; license, fairness and terms must be checked per corpus. Domain transfer to internal business content is limited. Freeze query/qrel versions and reserve held-out data. |
| **MIRACL Arabic retrieval** — [official project with splits/counts](https://project-miracl.github.io/index.html), [TACL paper](https://aclanthology.org/2023.tacl-1.63/). | Human-judged passage retrieval across 18 languages. Arabic corpus has ~2.06M passages; its table gives 3,495 train queries, 2,896 dev, 936 test-A and 1,405 test-B. Paper states CC BY 4.0. Use Arabic qrels to compare FTS/dense/RRF and test normalization; report Arabic separately from English. | It is monolingual Arabic Wikipedia retrieval, not Arabic business jargon or cross-lingual Arabic↔English. Assess Arabic morphology/diacritics/script normalization and unjudged passages; qrels are incomplete evidence, not proof unjudged=irrelevant. Include synthetic company bilingual heldout tests. |
| **KITAB-Bench Arabic document understanding** — [ACL Findings paper](https://aclanthology.org/2025.findings-acl.1135/), [author project page](https://ahmedheakl.github.io/). | 8,809 samples across 9 domains/36 subdomains, including text recognition, handwriting, tables, charts, diagrams/layout and PDF-to-Markdown. Use for extraction/OCR/structure error analysis before RAG retrieval testing. Paper reports OCR weaknesses and states the strongest compared PDF-to-Markdown result reached 65% accuracy. | Dataset combines sources with their own terms; the cited paper page does not establish a blanket redistribution license. Verify access/rights and labels per artifact. CER is not table correctness or downstream retrieval quality. No online OCR/VLM request for company files. |
| **ARES RAG evaluator** — [NAACL 2024 paper](https://aclanthology.org/2024.naacl-long.20/). | Evaluates context relevance, answer faithfulness and answer relevance; uses a small human-labeled subset with prediction-powered inference to correct judge estimates. Useful as a design reference for separating retrieval and answer quality. | It is not a magic offline test or a replacement for independent domain goldens. Check evaluator model/weights/license and label a human-audited sample before relying on scores. |

**Private goldens remain primary:** create owner-approved synthetic or non-confidential local cases with expected SQL/result, source authority, valid dates, grain, ACL principal, retrieval qrels, supported citations and abstention expectation. Split by schema/source/time *before* tuning; preserve a sealed holdout. Keep ambiguous and no-answer cases, deletes/revocations, bad OCR, Arabic mixed-script, false joins and arithmetic controls.

## Repeatable validation recipe before implementation

Use the exact v6.3 source trace and its protocol. For every component candidate, run this sequence on a disposable synthetic/local-approved fixture:

1. **Need/value:** name the user/task and current baseline; specify measurable outcome and a no-build condition. Simulated client proxy feedback is not real user acceptance.
2. **Local reuse inventory:** inspect existing code, tests, skills, build, Python/SQLite versions and artifact closure first. Search public sources only with sanitized queries; never put private schemas, records, account values or credentials into web research.
3. **Source walk:** for each serious candidate record immutable commit, exact source file and symbols, call sequence, key data and ACL movement, settings/defaults/units, error behavior, direct relevant tests, license at path and complete transitive/runtime requirements. Separate observed source facts, proposed choices and Auto-RAG test output.
4. **Security/offline fit:** confirm no remote calls, downloads, admin/services/network changes; local-only model artifacts; no-write source identity; ACL and cache epoch. Require dependency/license/CVE records and rollback.
5. **Freeze tests first:** a correctness golden, false-positive/control, ambiguous/no-answer, unauthorized denial, stale/delete/revoke and user-value check. Record expected outputs independently of the implementation.
6. **Run ablation fairly:** fixed corpus, questions, qrels, permissions, model/embedding, prompt and candidate budgets. Compare exact SQL/ID; FTS only; dense only; ACL-filtered RRF; optional reranker. Keep dev and heldout separate. Record Recall@k/MRR/nDCG, SQL test-suite accuracy, citation support/abstention, per-language scores, p50/p95 stage latency, first verified answer, throughput/errors, index build/size, hardware and config hashes.
7. **Run safety negatives:** multi-statement/write SQL, unsafe joins and fanout, missing ACL, ACL revoke with stale cache, failed/truncated poll, stale/expired watermark, tombstone, unknown authority/date, corrupt/unsupported file, no relevant result, incompatible embedding dimensions and reranker failure. Expected result is explicit denial/hold/abstention; no unsafe fallback.
8. **Compare to existing path:** if the reusable existing method delivers equal value with lower risk, record no-build. If a small glue module is necessary, state the exact missing capability before code.

The v6.3 local SQLite benchmark is a **comparator only**: on the saved 2026-12-14 run, 50,000 synthetic metric rows and 20,000 text rows produced indexed-vs-forced-scan metric p50/p95 of 0.4793/0.8179 ms vs 3.4465/4.65 ms; FTS5-vs-same-result scan was 2.1024/2.9842 ms vs 2.0262/3.1817 ms. Timings changed materially on a clean-release rerun, and neither run tested vector search, model response, SQL Server, production, Arabic quality or user experience. Do not extrapolate or set speed promises from them. See `.../poc/v6_1_core_validation/results_2026-12-14.json` and `.../docs/V6_1_BENCHMARK_RESULTS.md`.

## Team preflight, reusable evidence record, and work order

The v6.3 team is a **build-time review process**, not product runtime agents. Main Opus session is the PM/orchestrator, not a committee voter or implementation worker. A narrow work order starts with a real need/value/no-build check and reuse/security search, then **2–4 independent reviewer contexts** agree unanimously. At minimum reviewers cover technical/reuse, security/offline and value/usefulness; a reviewer’s vote must cite the same frozen scope/evidence. No self-voting and no claim that one context equals multiple reviewers. Dissent means revise and obtain fresh votes or reject/no-build. After unanimity, the PM separately records explicit worker authorization; only then one named worker gets the authorized work scope. Validator, read-only auditor, independent challenger, labeled client proxy/end-user advocate, area manager and PM-last review occur after implementation in the documented order. The client proxy is not real customer evidence. Checkers validate structure and never grant approval.

From the inner kit directory, the example commands are:

```powershell
python tools/check_review_record.py --preflight examples/preflight-record-example.json
python tools/check_review_record.py --handoff examples/handoff-record-example.json
python tools/check_review_record.py examples/review-record-example.json
python -m unittest tests.test_review_record tests.test_v63_readiness -v
python tools/check_v63_readiness.py
python poc/v6_validation/validate_fixtures.py
python tests/test_upstream_regressions.py
python poc/v6_1_core_validation/run_core_harness.py
```

Use a copy of the JSON schema/example and replace synthetic values with evidence references. Never claim sample success is a real work authorization. A useful evidence record for the committee contains:

```yaml
work_order: {id: "", scope_hash: "", user_need: "", value_target: "", no_build_condition: ""}
affected_gates_modules_checks: []
baseline_and_expected_negative_results: []
reuse_search:
  local_files_and_tests: []
  public_sources: [{repo: "", commit: "", file_symbol: "", observed_behavior: "", test_ref: ""}]
  alternatives_and_rejected_options: []
security_offline_license:
  data_acl_flow: ""
  licenses_and_dependency_hashes: []
  egress_admin_install_requirements: ""
  rollback: ""
reviewers: [{separate_context: "", dimension: "", yes_or_no: "", rationale: "", cited_evidence: []}]
decision: "hold | rework | reject-no-build | unanimously-reviewed"
authorized_worker: {actor: "", exact_scope_hash: "", pm_event: ""}
```

This is a study aid, not a replacement for `docs/V6_3_REVIEW_RECORD_SCHEMA.json`; the schema is inherited in the v6.4 package. Keep it authoritative, bind votes to the same exact artifacts, and re-review if evidence or scope changes.

## Recommended first Opus assignment

> Read `00_OPUS_HANDOFF.md`, this reference, `AutoRAG_Knowledge_Layer_Refresh_Research.md`, and the linked active G0–G10 guide, inherited readiness evidence, module crosswalk and source trace. Confirm the final archive SHA and run the v6.4 builder check from a clean extraction. Start with a real, bounded G0 work order that identifies user value/no-build criteria, exact environment and reuse evidence; do not write product code before G0 prework, independent committee review, and the authorized PM worker handoff pass. Then proceed gate by gate through the local connector proof, including scheduled refresh, live “latest” semantics, ACL revocation, fail-closed stale behavior and measured QA/speed. Keep the administrator-provided context distinct from auto-verified evidence; ask for optional admin corrections only when ambiguity matters. Do not invent product scope or company facts. Never use company data in public research. Report actual test output separately from proposed/runtime behavior.

## Direct local evidence and implementation checklist

| Read/validate | Path inside the active inner project root | Current evidence boundary |
|---|---|---|
| Owner gates and working sequence | `docs/V6_3_START_HERE.md`; `docs/V6_2_GATES_G0_G10.md` | Stage plan and exits; not calendar commitments or runtime. |
| Frozen outside criteria | `audit/V6_3_EXTERNAL_CHECKLIST.json`; `audit/V6_3_READINESS_LEDGER.json` | 20 external-derived checks and findings, separated from owner adaptations; no aggregate score. |
| Owner-specific product decisions | `audit/V6_3_OWNER_ADAPTATIONS.md`; `config/v6_1-core-defaults.json` | Product defaults and Q/G trace, not implemented controls. |
| OSS code trace and selected candidate stack | `audit/V6_3_UPSTREAM_SOURCE_TRACE.md`; `docs/ADR-008-upstream-source-trace-recommendations.md` | Pinned source research and gated target of embedded LanceDB + SQLite FTS5; no new dependency approved. |
| SQL goldens, metric grain and Q26b fixture | `poc/v6_validation/validate_fixtures.py` | Synthetic SQLite only: base/renamed selected query parity, fanout/metric controls, 8 freshness checks. |
| Core timing and FTS comparator | `poc/v6_1_core_validation/run_core_harness.py`; `poc/v6_1_core_validation/results_2026-12-14.json` | One-machine synthetic indexed-vs-scan/FTS benchmark only. |
| New protocol regressions | `tests/test_upstream_regressions.py` | Interrupted poll, ACL-before-RRF and FTS trigger update/delete/rollback; fixture, not product implementation. |
| Release/archive verification | Outer `build_v64_bundle.py`; `tools/check_v63_readiness.py`; `poc/v6_validation/check_bundle_integrity.py` | Clean extraction, manifest, link and synthetic tests passed for the verified research-refresh baseline; rerun for this final handoff derivative. |

**Gate order:** G0 environment/dependencies → G1 local model + DB connectors → G2 automatic discovery → G3 knowledge layer → G4 QA answers → G5 refresh → G6 PDF/Excel/hybrid → G7 speed/accuracy → G8 simple English UI → G9 security/scaling → G10 portable packaging/pilot. No fixed dates. Security, value checks and independent verification apply throughout; passing an early gate never implies later gate readiness.

**Unresolved by this briefing:** no dataset was downloaded or executed for this task; exact current release/license/dependency closure must be checked by the next researcher. KITAB source rights and some LiveSQLBench data terms require per-artifact review. No neural model, LanceDB, SQL Server, OCR engine, runtime ACL, application UX, offline install, concurrent workload or real user acceptance was run. This is a documented research plan for future work, not an implementation endorsement.
