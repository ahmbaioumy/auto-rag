# v6.1 core architecture and research

**Status:** decision-ready architecture and runnable synthetic proof, not a running product. Research checked 13 Dec 2026. Version claims below refer to cited releases/pages and must be rechecked before packaging.

## Product boundary and first-answer path

The app is the connector between existing company data sources, an independent company knowledge layer, and user-supplied interchangeable model(s). It does not train models, migrate source data or hand source credentials to a model. All user-visible data flows through source adapters, the permission gate, and verification. POC remains one standard-user PC, loopback UI, no installs/services/firewall changes. The user steps are Connect → Test → Build → Ask. Only material ambiguity prompts a user. Latest facts come from live authorized SQL; derived indexes are for discovery and verified knowledge, not a stale mirror of operational truth.

```text
Browser (127.0.0.1)
  → Session/identity → Policy gate (deny unknown; ACL before scan/rank/cache/model/export)
  → Question router
      ├─ exact key / verified metric → typed, parameterized bounded SQL → independent checks
      ├─ document/text → FTS5 lexical → citations
      ├─ paraphrase / Arabic-English mixed → FTS5 + LanceDB dense search → RRF → optional rerank
      └─ mixed question → separately authorized/live subqueries + provenance-aware synthesis
  → permitted compact context → optional local ModelAdapter → verifier → concise answer + evidence

Source DB/files → allowlisted read-only adapters → versioned company knowledge layer
  ├─ semantic catalog: stable table/field/entity/metric IDs, grain, joins, authority/scope/effective dates
  ├─ freshness: source commit/watermark + ACL epoch + file hashes + schema version + delete tombstones
  └─ local retrieval indexes: SQLite FTS5 + gated embedded LanceDB
```

The model may propose intent, aliases or a typed plan. The model does not select a join or authority on its own, execute arbitrary SQL, determine ACL, invent numbers, or self-verify. Exact identifiers are preserved. Known approved metrics have a no-LLM deterministic route so model latency and hallucinations do not burden a simple question. Query results include proof state, source time/version and citations; SQL/formula/assumptions expand on demand.

## Routing, source priority and conflict rules

1. Authorize principal and intent before any source/index access; resolve requested fields/rows against allowlists.
2. Exact identifier/code → exact equality/index; never paraphrase an identifier.
3. Known metric → authoritative company definition in matching scope/effective interval, typed metric plan, live SQL, and deterministic checks. Preserve grain; reject fan-out or non-additive sums.
4. Current operational fact → live authorized source query. “Latest” must not be satisfied by an old index/cache. If source offline, partial, stale or ACL cannot be checked, refuse current answer; only offer explicitly requested last-known data with its date and status.
5. Document question → source type/authority/effective date filter then FTS5; paraphrase or mixed Arabic/English → hybrid FTS5 + dense vectors. A verified source conflict is displayed with the conflicting scope/date; do not rank away a real conflict.
6. Mixed request → separate authorized subqueries and combine only when same grain, scope and period can be proved. Otherwise explain the ambiguity or ask one focused clarification.
7. Model explanation is optional and receives only the allowed evidence. Its output is checked against retrieved evidence and query result values before display.

Authority is contextual: a live current fact answers a request for current fact; company definitions own company-specific terms; verified domain pack definitions apply to their declared scope and dates; global formulas/industry intelligence are candidates until company verification. Do not collapse policy, business truth, and recency into one global scalar ranking.

## Fast and quality path, index lifecycle

- Fast path: auth/policy, route, parameterized SQL or exact lookup, verification, concise answer. No LLM call for known verified metrics. Profile stages separately: authorization/router, live source query, FTS/vector, fusion/rerank, local model load, prompt prefill, generation, verification, total and time-to-first-verified-answer. First raw token is not a verified answer.
- Lexical: SQLite FTS5 is present in the inspected environment and included in SQLite; use stable IDs and tokenization configured for English and Arabic normalization. Keep exact codes/IDs as a separate exact field. Never depend on substring scores as proof.
- Dense/hybrid: D14 remains the selected target: embedded LanceDB 0.42.1 (stable release in cited PyPI/release records) + FTS5. LanceDB docs expose embedded/no-server operation and hybrid search with RRF. Version, Python ABI, Windows package size, dependencies, ACL prefilter semantics and transitive licenses still require exact-pin offline build verification. Do not replace stable pin with 0.43 prerelease. The installed environment did not have LanceDB; the current harness is explicitly SQLite-only.
- Fusion: reciprocal-rank fusion (RRF) combines ranks, not probabilities. Original paper uses score `sum(1/(k + rank))` (original k=60). Preserve lexical exact matches; benchmark RRF against lexical-only and vector-only. Rerank only a bounded candidate set if a held-out set shows a useful NDCG/recall gain within measured latency and ACL tests.
- Refresh: stable source/object IDs; capture source watermark or consistent snapshot boundary; reconcile changes/deletes/schema and ACL epoch; stage index deltas and tombstones; independently validate; atomic publish; idempotent replay; keep prior verified index on failed build. For changed text, compute hash and embed only changed chunks. Operational “latest” reads still go live.
- SQL Server: default connector uses least-privilege read-only queries and snapshot reconciliation. Change Tracking can be an incremental cursor only if DB/table CT is enabled by the database owner and old sync version remains valid; otherwise full bounded snapshot. Do not require DBA changes for the POC. No SQL/permission data goes to model.
- Arabic/English: preserve original Unicode and value, normalize into a derived search field, retain code/number exactness, add curated company aliases, measure Arabic, English, transliterated, mixed-language and exact-ID queries separately. BGE-M3 is a candidate only: paper reports multilingual dense/sparse/multi-vector retrieval; model card lists MIT, but no local performance/quality proof was run. Batch-size/device needs tuning. Optional BGE reranker is large and disabled until CPU latency and gain are measured.
- Ingestion and chunking quality: keep source file ID/page/sheet/table/cell coordinates, headings, language, extraction version and content hash; compare one-page/heading-aware chunks against fixed sentence/size baselines with overlap and no overlap. Score extraction using hand-labeled character/span and table-cell precision/recall, row/column alignment, OCR character error rate (CER/WER), and chunk evidence-span preservation. Score retrieval separately on qrels with Recall@k, MRR/nDCG@k and citation span precision. DOCX direct structural extraction and scanned PDF OCR are separate cohorts; Arabic OCR needs a separately labeled Arabic cohort, including right-to-left layout, mixed Arabic/Latin numerals and tables. Official Docling source maps DOCX to its Word backend; its FAQ says PDF processing needs model artifacts and OCR engines can need their own files, so offline execution requires all artifacts staged first. KITAB-Bench is a public multi-domain Arabic OCR/document-understanding benchmark candidate; license and redistributability of individual data/assets must be checked before any benchmark run. RAGBench/TREC RAG and BEIR subsets have heterogeneous upstream licenses; use only after per-source rights check, and hold query/document groups out before tuning.
- Resource control: bounded independent indexing and inference queues; one user-selected model runtime; no eager reindex on model switch unless embedding contract changes. Show model/index compatibility. Backpressure yields an actionable busy message rather than unbounded tasks. Benchmarks for 3–4k staff and 300–700 concurrent users remain scale targets, not claims.

## Model adapter and LM Studio reference

LM Studio docs report that a downloaded local model can run offline and its API supports a local server and OpenAI-compatible `GET /v1/models`, `POST /v1/chat/completions`, `POST /v1/responses` and `POST /v1/embeddings` endpoints. Default CLI bind is `127.0.0.1`; docs explicitly identify non-loopback bind as network exposure. CORS is off unless requested, and the docs call enabling it a security risk. App updates, model search/download and runtime downloads require connectivity; stage artifacts before strict-offline use. Adapter tests must use a fixed local endpoint and block external destinations.

Use a user-started LM Studio local server at `http://127.0.0.1:1234/v1` only as optional Q06/UX reference. Adapter config refuses hostnames/IPs other than loopback in strict-offline mode; it never sends API credentials, DB credentials, raw unrestricted rows, or company data to another service. Local API does not itself establish the model's license, safe prompt behavior, or workload isolation. App terms (Aug 23 2026) allow personal/internal-business use but prohibit redistribution and derivative works; do not bundle/copy its UI or app. Every model's separate weights/license must be audited.

## Reuse findings (not claims of drop-in fit)

- Existing v6 contains governing specs, domain packs, UI mockup, SQL fixtures and validators, but no application runtime. Reuse those as test assets and requirements. Existing validation can be run using its own documented commands.
- SQLite/FTS5 is already locally available and adequate for deterministic lexical prototype. It is the measurable baseline, not a production vector substitute.
- LanceDB is the D14 vector target. Embedded in-process local operation avoids a separate service, but platform wheel/dependency/offline packaging and filtering details must be proved at the fixed version.
- SQLGlot (already named in historical architecture) can parse/inspect generated SQL; it does not grant correctness or replace strict typed plan compilation, least privilege, parameter binding and read-only DB role.
- LM Studio is a model runtime, not an Auto-RAG source/semantic/ACL engine. Use only its published local API as an adapter example; app terms disallow redistribution, model weights have separate terms.
- `Marker-Inc-Korea/AutoRAG` v2 is AutoRAG Agent, a local office-file assistant; legacy Python AutoRAG AutoML (0.3.28) optimizes RAG pipelines on QA/corpus sets. The names refer to different code paths/product modes; neither is a proven SQL-aware business connector. Agent docs show model and native tool downloads; do not call it strict-offline ready without staging every artifact and auditing command/native-tool boundary.
- Docling Pipelines is a separate repo/product from Docling core. The official README describes API/UI, remote/cloud sources and auth. Its environment/readme is not evidence of a standard-user Windows offline desktop package. Core Docling supports offline use with already-downloaded artifacts; parser must be tested on pinned corpus.
- Marker PDF parser code is Apache-2.0, while its model weights use modified Open Rail-M terms. Verify commercial threshold/current model terms before any business adoption.
- Unstructured Ingest is a local ETL/connector project distinct from the Unstructured parser. It has many optional dependencies/connectors; Unstructured library documents describe telemetry and means to disable it. Include only after egress, dependency and Windows offline tests.
- SQL Server Change Tracking is opt-in and requires database/table owner to enable. `CHANGE_TRACKING_MIN_VALID_VERSION` makes invalid/expired sync cursor a full-refresh condition. Read-only snapshot reconciliation is safer baseline for unprivileged POC.

## Measured baseline versus future neural benchmark

Run `python poc/v6_1_core_validation/run_core_harness.py`; it uses only Python standard library, ephemeral in-memory SQLite and synthetic fixtures. It checks deterministic approved-metric route, exact-key route, authorization before candidate selection, latest live read after writer changes/delete/ACL epoch, cache rejection and query plan index presence. It records local execution time for reproducibility. Timing from the harness is a narrow synthetic comparator only; it cannot validate SQL Server, LanceDB, model latency, real corpus relevance, Windows startup, multi-user load, privacy penetration, or performance on a representative workstation.

Real engine gate must replay fixed held-out QA and negative controls with exact-pin LanceDB and model(s) selected by user. Compare exact-ID, approved-metric and FTS to hybrid and reranked paths. Report answer accuracy, citation precision/recall, retrieval Recall@k/MRR/nDCG, false-join rate, ACL false allow (must be zero), delete/revoke invalidation (must be observed before next answer), p50/p95 first verified answer and total latency, throughput, memory/disk and CPU contention. Publish only named hardware, DB size/shape, principal, cache state, index version, model, warm/cold split, repeated-run count and raw per-stage trace. No synthetic microbenchmark becomes a capacity promise.

## Sources (direct, checked 13 Dec 2026)

1. LM Studio offline operation: https://lmstudio.ai/docs/app/offline
2. LM Studio local API server: https://lmstudio.ai/docs/developer/core/server
3. OpenAI-compatible endpoint list: https://beta.lmstudio.ai/docs/developer/openai-compat
4. LM Studio server CLI; bind/CORS warnings: https://lmstudio.ai/docs/cli/serve/server-start
5. LM Studio app terms, Aug 23 2026: https://lmstudio.ai/app-terms
6. LM Studio privacy policy, last updated Oct 19 2026: https://lmstudio.ai/app-privacy
7. SQLite FTS5: https://sqlite.org/fts5.html
8. LanceDB embedded: https://docs.lancedb.com/enterprise/v1-16-1/basics/lancedb-embedded
9. LanceDB hybrid search: https://docs.lancedb.com/enterprise/v1-16-1/search/hybrid-search
10. LanceDB full-text search: https://docs.lancedb.com/enterprise/v1-16-1/search/full-text-search
11. LanceDB releases: https://github.com/lancedb/lancedb/releases ; Windows wheels/version: https://pypi.org/project/lancedb/
12. Reciprocal Rank Fusion paper (Cormack, Clarke, Buettcher 2009): https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf
13. Sentence Transformers encode/query and batch docs: https://www.sbert.net/docs/package_reference/sentence_transformer/model.html ; https://www.sbert.net/examples/sentence_transformer/applications/computing-embeddings/README.html
14. BGE-M3 paper and model card: https://arxiv.org/abs/2402.03216 ; https://huggingface.co/BAAI/bge-m3
15. BGE reranker card: https://huggingface.co/BAAI/bge-reranker-v2-m3
16. SQL Server enable CT: https://learn.microsoft.com/en-us/sql/relational-databases/track-changes/enable-and-disable-change-tracking-sql-server
17. SQL Server consume CT: https://learn.microsoft.com/en-us/sql/relational-databases/track-changes/work-with-change-tracking-sql-server
18. Docling Pipelines repo/license/release/auth guide: https://github.com/docling-project/docling-pipelines ; https://github.com/docling-project/docling-pipelines/blob/main/LICENSE ; https://github.com/docling-project/docling-pipelines/releases ; https://github.com/docling-project/docling-pipelines/blob/main/docs/guides/AUTHENTICATION_AND_AUTHORIZATION_GUIDE.md
19. Core Docling offline artifact docs: https://docling-project.github.io/docling/faq/ ; https://github.com/docling-project/docling/blob/main/docs/usage/advanced_options.md
20. Marker parser code license vs model terms and release: https://github.com/datalab-to/marker/blob/master/LICENSE ; https://github.com/datalab-to/marker/blob/master/README.md ; https://github.com/datalab-to/marker/releases
21. Unstructured Ingest and core telemetry references: https://github.com/Unstructured-IO/unstructured-ingest ; https://github.com/Unstructured-IO/unstructured-ingest/blob/main/pyproject.toml ; https://github.com/Unstructured-IO/unstructured/blob/main/README.md
22. AutoRAG Agent and distinct legacy AutoML: https://github.com/Marker-Inc-Korea/AutoRAG ; https://github.com/Marker-Inc-Korea/AutoRAG/discussions ; https://pypi.org/project/AutoRAG/ ; https://github.com/AutoRAG/autoRAG
23. llama.cpp serving metrics and benchmark tool: https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md ; https://github.com/ggml-org/llama.cpp/blob/master/tools/server/bench/README.md
24. Official Docling converter format map (DOCX backend) and artifact/OCR FAQ: https://github.com/docling-project/docling/blob/main/docling/document_converter.py ; https://github.com/docling-project/docling/blob/main/docs/faq/index.md ; official PDF/OCR options https://github.com/docling-project/docling/blob/main/docs/concepts/OCR.md
25. KITAB-Bench Arabic document benchmark paper: https://aclanthology.org/2025.findings-acl.1135/ ; paper describes nine domains/36 subdomains, but rights for any data redistribution must be checked directly.
26. RAGBench paper and dataset source/license caveats: https://arxiv.org/abs/2407.11005 ; https://rag-repo.org/source/ragbench/
27. NIST TREC 2025 RAG track overview and benchmark: https://trec-rag.github.io/ ; https://trec.nist.gov/pubs/trec34/papers/Overview_rag.pdf

