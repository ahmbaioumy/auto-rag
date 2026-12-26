# Open-source landscape for a 100% local, automatic "auto-RAG" knowledge-layer builder

Research date: 11 Dec 2026. Scope: text-to-SQL apps, semantic layers, automatic metadata/semantic-layer generation, join/FK discovery, profiling, catalogs, drift, local document RAG, evaluation, local LLMs.

Evidence tags used in every table:
- [V] verified this session directly from the source: the repo LICENSE file (raw.githubusercontent.com), the PyPI JSON record (version, upload date, licence field) or a Hugging Face model card.
- [F] taken from a fetched README / paper abstract / web page. Page content was summarised by the fetch tool; stars and "archived" status are snapshots from cached copies dated Sep-Dec 2026.
- [B] blog, leaderboard aggregator or vendor claim, not independently checked.
- [K] my background knowledge, not re-verified in this session. Treat as a to-do for confirmation.

Limits of this research: GitHub's API and huggingface.co were blocked in this sandbox, so "last commit" dates are not available for most repos. "Last release" is the PyPI upload date where a PyPI package exists. Stars are approximate snapshots.

---

## 1. Plain-English summary (for the owner)

1. Nobody has published an open-source product that does your whole job (automatic, continuous, 100% offline knowledge layer for any SQL database, plus chat). The pieces exist; the glue does not.
2. The closest project is NVIDIA Auto Ontology (Apache-2.0, 2026). It auto-drafts a business "ontology" from the schema, column profiling and query history, confirms guessed joins against the data, and answers with SQL shown. Its design is the best single reference we found.
3. Auto Ontology is not a drop-in: it needs Docker, Postgres, a web stack and a model server, does not list SQL Server as a source (only Fabric), and expects humans to certify what it drafts. Use it as a blueprint and a source of code ideas, not as the product.
4. The famous "chat with your database" tool Vanna was archived in March 2026 [F]. WrenAI is alive (18k stars) and has a good semantic-layer file format, but its auto-generation from a raw database is thin and its docs do not mention local models.
5. Automatic join discovery has good research (Auto-BI, a March 2026 paper using statistics first and the LLM only to judge candidates) but no ready library. The one mature library, Desbordante, is AGPL-3.0: do not ship it inside your app. Build the join finder yourself on SQL checks.
6. Nobody offers automatic detection of "stock level vs average vs ratio" measures (semi-additive, non-additive). Only 2015 research (86% on 100 cases) and a 2025 paper where ChatGPT mostly got it right but made mistakes. This is your differentiator and it must be rule-based plus data tests, with a human confirmation queue.
7. Enterprise benchmarks show why this matters: on BEAVER (real company warehouses) plain GPT-4o / Llama with normal RAG scored 0% end-to-end in the original paper. A knowledge layer built from the data and query history is the thing that moves it.
8. Licence traps are real in 2026: Desbordante (AGPL), DataLine (GPL-3), QueryWeaver (AGPL), SQLBot (modified GPL), Chat2DB (commercial limits), Open WebUI (branding clause), Soda Core v4 (Elastic licence), OpenMetadata's ingestion code (Collate licence), SQLCoder models (CC-BY-SA), mlx-embeddings (GPL-3).
9. Safe building blocks: SQLGlot, SQLAlchemy, pyodbc, Ibis, dbt-semantic-interfaces / MetricFlow (>= 0.209, Apache), Docling, MarkItDown, datasketch, LanceDB or sqlite-vec, bge-m3 or Qwen3-Embedding, bge-reranker-v2-m3, llama.cpp, Pydantic. All permissive.
10. One design change: export/import your semantic layer as Apache Ossie YAML (the renamed Open Semantic Interchange standard), and do structured output through llama.cpp / LM Studio / Ollama grammar-constrained decoding rather than raw MLX-LM, which one 2026 test found ignores the JSON-format setting.

---

## 2. Recommended reuse plan (pipeline stage to best candidate)

| Pipeline stage | Best candidate(s) | Verdict | Why / caveat |
|---|---|---|---|
| Discover (schema, views, keys) | SQLAlchemy `inspect()` + pyodbc (MIT / MIT-0) [V]; sqlalchemy-diff for comparing [V]; study NVIDIA Auto Ontology catalog ingest [F] | ADOPT SQLAlchemy; STUDY Auto Ontology | Auto Ontology lists no SQL Server connector (only Fabric) [F], so you own this part. pymssql is LGPL: avoid. |
| Profile columns | Own SQL profiling (distinct ratio, null ratio, min/max, top-k, sample) modelled on Auto Ontology's rules (1,000-row sample, 95% distinct = unique) [F]; ydata-profiling (MIT) or DataProfiler (Apache) only for ideas or optional pandas-side stats [V] | STUDY / light ADOPT | Heavy libs need DataFrames; pushing profiling down to SQL Server is safer on large tables. DataProfiler's data labeler could seed semantic types. |
| Join inference (no FKs) | Own implementation: name similarity + type match + cardinality + MinHash/HLL containment (datasketch, MIT [V]) then exact verification with anti-join SQL; hybrid statistics-then-LLM per arXiv 2603.04176 [F]; Auto-BI k-MCA graph selection [F] | BUILD (study papers) | Desbordante has inclusion dependencies in Python but is AGPL-3.0 [V]: AVOID inside the shipped app. Metanome is Apache-2.0 but Java research code [V licence, K maturity]. No Auto-BI code release found [F]. |
| Grain / key detection | Own: uniqueness tests on candidate key sets (SQL `COUNT(*) vs COUNT(DISTINCT ...)`); Auto Ontology does PK candidates + LLM [F] | BUILD | |
| Measure additivity | Own rules + data tests; target vocabulary from dbt `non_additive_dimension` + `window_choice` (min/max) [F] and Snowflake semi-additive metrics (Mar 2026 release note) [F]; literature: arXiv 1512.03020 (86%, ~100 cases) [F], arXiv 2502.02238 (GPT-4o mostly right, one semi- vs non-additive error) [F] | BUILD (study) | No library exists. This is a real gap and the main novelty. Always route low-confidence calls to a certification queue. |
| Metric synthesis | LLM proposes, SQL validates (Auto Ontology "SQL attributes" from query history + validation against the DB [F]; ontology-layer validates every SQL snippet [F]) | STUDY | Keep numbers deterministic: metric = typed definition, never free LLM arithmetic. |
| Semantic layer (storage / typed model) | dbt-semantic-interfaces (Apache, v0.10.5 Feb 2026) [V] + MetricFlow (Apache from v0.209) [F] as the typed model and SQL renderer, or own Pydantic model that imports/exports Apache Ossie YAML [F]; Boring Semantic Layer (MIT, Ibis-based, v0.3.19 Nov 2026) [V] as a lighter alternative | ADOPT dbt-semantic-interfaces for the schema; STUDY MetricFlow; export to Ossie | MetricFlow needs a dbt project + adapter [F]; heavy for a desktop app and dbt-sqlserver is a separate adapter [V pypi]. BSL's SQL Server support via Ibis is not confirmed [F]. WrenAI MDL is the other good format (Apache core) [F]. |
| Retrieval index (knowledge cards, value index, examples, docs) | SQLite FTS5 + sqlite-vec (MIT/Apache dual, pre-v1, expect breaking changes) [V] or LanceDB (Apache, v0.42.1 Nov 2026) [V]; WrenAI uses LanceDB hybrid retrieval locally [F]; embeddings bge-m3 (MIT) / Qwen3-Embedding-0.6B (Apache) [V]; rerank bge-reranker-v2-m3 (Apache) [V]; fastembed (Apache, ONNX) to avoid PyTorch in the installer [V pypi] | ADOPT | Pin sqlite-vec version; LanceDB is the safer "embedded" bet. |
| Typed query to planner | Own planner over the semantic layer; study Auto Ontology tool loop (`retrieve`, `run_sql`, `submit`, validate names against catalog before run) [F] and WrenAI SQL-over-MDL [F] | STUDY | |
| SQL render + safety | SQLGlot (MIT, v30.40 on 10 Dec 2026) [V]; sqlfluff (MIT) optional [V]; own AST allow-list (SELECT only, deny DML/DDL/xp_cmdshell), SQL Server read-only login; MetricFlow renderer as an alternative [F] | ADOPT SQLGlot | ontology-layer enforces one SELECT with row/time limits [F]. Keep DB-level read-only permission as the real guard. |
| Document parsing | Docling (MIT, v2.158 10 Dec 2026) [V]; MarkItDown (MIT, v0.1.10) [V]; Unstructured (Apache, v0.27.39) [V] | ADOPT Docling (heavy) or MarkItDown (light) | Docling downloads layout/OCR models on first use [K]: pre-bundle them for offline. |
| Doc RAG pipeline | Own thin pipeline on the same index; study Kotaemon (Apache) for hybrid + rerank + citations UI [F]; txtai (Apache, v9.15) or Haystack (Apache, v3.6) as optional library [V] | STUDY | RAGFlow (Apache) is a full Docker service stack [K]; Open WebUI has a branding clause; AnythingLLM contacts a CDN [F]. LightRAG (MIT) and GraphRAG (MIT) are graph-RAG with costly LLM indexing [K]: not needed for numbers. |
| Refresh / drift | Own: hash each table's reflected metadata (columns, types, keys, row-count band, `modify_date`) and diff; reuse Alembic compare (MIT) or sqlalchemy-diff for the diff step; dlt schema contracts (Apache) for ideas [V licence, K design] | BUILD | No project found that does incremental knowledge-layer refresh end to end. Auto Ontology re-runs ingestion/compilation; incremental behaviour was not documented in what I read [F]. |
| Evaluation | auto-ontology-eval (NVIDIA, measures accuracy lift with/without ontology; run on BIRD or own gold SQL) [F]; BEAVER, BIRD, Spider 2.0-Lite (has SQLite DBs) [F]; SING-SQL / OmniSQL synthesis for auto-generated Q-SQL for a new DB [F]; RAGAS (Apache v0.4.4) only for document answers [V] | ADOPT harness ideas; BUILD own golden set | RAGAS does not check numbers. Use result-set equality against gold SQL. |
| LLM runtime | llama.cpp server (MIT) with `json_schema` / GBNF constrained output [V]; LM Studio / Ollama (MIT) [V]; mlx-lm (MIT, v0.32.2) for speed on Apple Silicon [V]; Instructor (MIT), Outlines (Apache), XGrammar (Apache) [V] | ADOPT llama.cpp as the contract | One paper reports mlx_lm ignores `response_format` while llama.cpp grammar sampling enforces JSON reliably [F, single source]. |

---

## 3. Top 5 closest projects (ranked) and distance to our goal

| Rank | Project | What it covers | Distance to goal |
|---|---|---|---|
| 1 | NVIDIA Auto Ontology, github.com/NVIDIA/auto-ontology, Apache-2.0 [V] | Drafts ontology from catalog + per-table profiling + LLM FK candidates + inferred links kept only if data confirms + SQL attributes (metrics) from query history; certification workflow; tool-loop agent with SQL shown; MCP server; Ossie YAML import/export; any OpenAI-compatible endpoint incl. self-hosted; README badges claim #1 on BEAVER and BIRD-Interact [F, vendor badge]. 17.6k stars snapshot [F]. | About 50-60% of the knowledge-layer idea. Missing for us: SQL Server connector (Fabric only) [F], desktop/offline packaging (Docker + Postgres + Next.js + 4 model roles, defaults point at NVIDIA NIM) [F], additivity/grain, nightly continuous refresh with drift handling (not seen), document folders, typed-query layer. Human certification expected. |
| 2 | WrenAI (Canner), Apache-2.0 core [V] | MDL semantic layer (models, relationships, metrics, cubes as Git-friendly files), Rust/DataFusion `wren-core`, local LanceDB hybrid memory, CLI + Python SDK (wrenai 0.18.1, 8 Dec 2026) [V pypi], 22+ connectors, 18k stars [F] | About 30%. README does not state automatic MDL generation from a raw DB, value profiling is listed as upcoming, no Ollama/local-LLM mention, air-gapped is only in the commercial offering [F]. LICENSE says future AGPL modules may be added (currently none) [V]. Wren-engine repo reported archived [F]. |
| 3 | dlt + Boring Semantic Layer LLM generator (dltHub blog + demo repo), BSL MIT [V] | Takes dlt-reflected schema (PK/FK/types) and asks an LLM for a structured semantic model (facts, measures, dimensions, joins, Ibis expressions) saved as `semantic_model.json` that BSL loads; "drafts 80%", human review required [F] | About 25%. Good proof that "schema to semantic model via structured output" works; relies on declared FKs and a cloud GPT in the demo [F]. |
| 4 | ontology-layer (rickragv), MIT [V] | Profiles every table, LLM drafts terms/calculations/join rules, validates each column reference and SQL against the DB, review UI, Ollama + local embeddings, read-only SELECT [F] | About 30% as a small POC. SQLite only, no auth, per-table descriptions miss cross-table rules; honest self-test: generated+certified-without-review 2/4 vs hand-written 6/6 vs baseline 0/6 on a tiny set (qwen3.5:9b) [F]. Good evidence that unreviewed auto-generation is not enough. |
| 5 | Dataherald (Apache-2.0) [V] and DB-GPT (MIT) [V] (tie) | Dataherald: NL-to-SQL engine with DB "scanner", golden SQL, admin console; 3.6k stars; PyPI last release 2024-05-20, so effectively stale [V pypi]. DB-GPT: 20k stars, local models (vLLM/llama.cpp), text2sql fine-tune hub, v0.8.2 on PyPI 26 Aug 2026 [V pypi, F] | Dataherald about 25% (good design reference for scanner + golden examples, not maintained). DB-GPT about 20% (large general framework, not a semantic-layer builder). |

Also looked at and ranked below the top 5: Vanna 2.0 (MIT, archived 29 Mar 2026 [F]), DataLine (GPL-3, "looking for maintainers" [F]), QueryWeaver (AGPL-3 graph-based, FalkorDB [V licence]), SQLBot (DataEase, modified GPL-3 [V]), Chat2DB (modified Apache with commercial limits [V]), Semantica (MIT, "graph-native semantic layer", not evaluated in depth [F]), SLayer (MotleyAI, MIT, new Python semantic layer with auto-ingestion docs but little detail [V licence, F]).

---

## 4. Licence red flags (verified from the LICENSE / PyPI where marked [V])

| Item | Issue | Action |
|---|---|---|
| Desbordante (desbordante-core; PyPI `desbordante` 2.5.0, 30 Sep 2026) | AGPL-3.0-only [V]. Has exact + approximate + conditional inclusion dependencies with Python bindings [F]. | AVOID bundling. Reimplement IND with SQL + datasketch. May be used as an offline research oracle on your own machine to validate your finder. |
| DataLine | GPL-3 [V] | AVOID code reuse. |
| QueryWeaver (FalkorDB) | AGPL-3 [V] | AVOID. |
| SQLBot (DataEase) | "Modified GPLv3" with logo/copyright conditions [V] | AVOID. |
| Chat2DB (5.3.0+) | Modified Apache 2.0: internal use allowed; external product/service, embedded, OEM, white-label, redistribution of object form to external parties require commercial authorisation [V] | AVOID. |
| Open WebUI | BSD-style plus clause forbidding removal/alteration of "Open WebUI" branding unless <= 50 users / permission / enterprise licence [V] | AVOID as embedded UI or code source. |
| Soda Core (v4) | Repo LICENSE is Elastic License 2.0 (no hosted-service use; license-key clause) and PyPI lists "Proprietary" (v4.34.0, 8 Dec 2026) [V] | AVOID. Use Great Expectations (Apache, v1.25) or own checks. |
| OpenMetadata ingestion | Repo root README says Apache-2.0, but `ingestion/LICENSE` and the PyPI package `openmetadata-ingestion` carry the Collate Community License (bars use for a competing hosted service) [V] | Do not depend on the ingestion package without legal review. |
| MetricFlow | Apache-2.0 from 0.209.0; earlier versions AGPL (0-0.140) and BSL (0.150-0.208.2) [F] | Pin `dbt-metricflow>=0.209`; current 0.16.0 on PyPI is Apache per PyPI metadata [V]. (Version numbering on PyPI differs from the README's; confirm with `pip show` and the shipped LICENSE.) |
| WrenAI | Multi-licence repo (core/sdk Apache-2.0, docs CC BY 4.0); says AGPL-3.0 modules may be introduced in future [V] | Pin to a version; re-check on upgrade. |
| MindsDB | Repo LICENSE shows MIT but PyPI v26.1.0 declares Elastic License 2.0 [V]: conflicting | AVOID until clarified. |
| mlx-embeddings | GPL-3 on PyPI [V] | AVOID; use sentence-transformers / fastembed / llama.cpp embeddings. |
| pymssql | LGPL on PyPI [V] | Use pyodbc (MIT-0) [V]. Note Microsoft's ODBC driver has its own EULA [K]. |
| SQLCoder / sqlcoder-7b-2 | CC-BY-SA-4.0 weights [V HF card] (llama-3-sqlcoder is under Llama terms [K]) | AVOID in a shipped product; OmniSQL / XiYan / Arctic are Apache-2.0 [V]. |
| ydata-sdk / deepchecks | ydata-sdk is a proprietary production licence; deepchecks is AGPL-3+ [V] | Not the same as ydata-profiling (MIT) [V]. |
| Metabase, Lightdash | Metabase AGPL + commercial; Lightdash has an `ee` directory under a separate licence [V] | Not suited for embedding. |
| PySide6 / Qt | LGPL-3.0 OR GPL [V] | Fine if dynamically linked and replaceable; keep notices. |
| OmniSQL, SING-SQL code repos | No LICENSE file found at standard paths [V]; OmniSQL models themselves are Apache-2.0 per HF card [V] | Use the models, not the repo code. |
| Stale / abandoned | Vanna archived 29 Mar 2026 [F]; Dataherald PyPI last 2024-05 [V]; whylogs last 2024-12 [V]; Amundsen databuilder last 2024-08 [V]; PyPI `datahub` is an abandoned name (use `acryl-datahub`) [V] | Do not depend on them. |

---

## 5. Things that change our design

1. Adopt Apache Ossie (formerly Open Semantic Interchange, Apache-2.0, incubating) as the import/export format [F]. It defines models, expression subset, wide-table and relational query interfaces, an ontology layer, a Python SDK, compliance tests and converters for dbt etc.; NVIDIA already ships an Ossie converter [F]. Keep our richer internal model (additivity, grain, provenance) and put extras into Ossie's extension registry [F].
2. Statistics first, LLM second, data confirms last. Every successful recent system (Auto Ontology, arXiv 2603.04176, SING-SQL) uses SQL-computed candidates, an LLM to propose/adjudicate, and a data check before keeping a link. Never let the LLM be the only evidence for a join or a measure type.
3. Plan for human certification as a queue, not a blocker. Both NVIDIA and ontology-layer say generated ontologies need review; ontology-layer's own test shows unreviewed output scoring 2 of 4 [F]. For "100% automatic", ship with confidence scores and use the layer automatically while flagging low-confidence items, and measure with an automatic golden set.
4. Query history is a gold mine if available. Auto Ontology derives SQL attributes from query history [F]; arXiv 2610.33946 (graph from SQL logs + LLM metadata + Personalized PageRank) reports 95.7% execution validity vs 60.8% embedding RAG on BEAVER [F, single paper, Amazon results not reproducible]. SQL Server Query Store / plan cache are the sources to mine [K, not researched].
5. Schema linking tricks are not the lever on small local models. An on-prem BIRD study found self-correction (execute, repair on error) was the only consistently helpful technique (+1.2 to 4.4 points); lexical/embedding schema linking and self-consistency gave no significant gain [F]. Keep an execute-and-repair loop and a value index; do not over-invest in complex linking.
6. BEAVER shows plain RAG is not enough for enterprise schemas: original paper reports 0.0 end-to-end for GPT-4o, Llama3.1-70B and 8B, and table retrieval and column mapping far below Spider/BIRD [F]. This validates the knowledge-layer approach and tells us to build our own gold set per customer DB.
7. Structured output must be enforced by the runtime. Use llama.cpp `json_schema`/GBNF (response_format on `/chat/completions`) [V]. One paper found mlx_lm ignores `response_format` and needed explicit JSON prompting, and that llama.cpp grammar sampling can hang on very long prompts with some dense models [F, single source]: keep prompts short and add a watchdog/timeouts.
8. Retrieval store: prefer LanceDB or a pinned sqlite-vec. sqlite-vec says pre-v1 with breaking changes expected [V]. WrenAI chose LanceDB; NVIDIA chose pgvector [F].
9. Packaging for offline: avoid Open WebUI, AnythingLLM (phones home to a CDN for model/context files [F]) and anything that downloads weights at first run; pre-bundle Docling models, embedding and reranker GGUF/ONNX files.
10. Additivity is greenfield. Build a deterministic detector: column-name and type cues, repeated-per-entity-per-period pattern, SUM-over-time vs last-over-time plausibility tests, ratio/avg name cues, identity tests (a = b + c), plus LLM suggestion and certification. Target vocabulary: additive / semi-additive (with `non_additive_dimension`, `window_choice`) / non-additive, matching dbt and Snowflake [F].

---

## 6. Detailed tables by topic

### 6.1 Text-to-SQL / chat-with-database apps

| Name | URL | Licence | Last release / activity | Stars | Offline / local model | Pipeline part | Maturity | Verdict |
|---|---|---|---|---|---|---|---|---|
| Vanna 2.0 | github.com/vanna-ai/vanna | MIT [V] | PyPI 2.0.2, 2 Feb 2026 [V]; repo archived 29 Mar 2026 [F] | 23.8k [F] | Ollama listed [F] | RAG over DDL, docs, Q-SQL pairs; user-aware agent | Was mature; now frozen | STUDY (training-data pattern), do not depend |
| WrenAI | github.com/Canner/WrenAI | Apache-2.0 core, CC BY 4.0 docs, AGPL placeholder [V] | PyPI wrenai 0.18.1, 8 Dec 2026 [V] | 18.0k [F] | Local LanceDB; no Ollama mention [F] | MDL semantic layer, SQL-over-MDL, memory index | Active, pivoted to agent/CLI/SDK [F] | STUDY MDL; maybe adopt `wren-core` later |
| wren-engine | github.com/Canner/wren-engine | Apache-2.0 [V] | PyPI 0.6.0, 14 May 2026 [V]; repo reported archived [F] | n/a | n/a | MDL engine | Superseded | AVOID as a dependency |
| NVIDIA Auto Ontology | github.com/NVIDIA/auto-ontology | Apache-2.0 [V] | Active 2026 (copyright 2026) [V]; no release date seen | 17.6k [F] | OpenAI-compatible endpoints incl. self-hosted [F] | Auto-ontology, join inference, metrics, agent, MCP, eval | New, heavy stack | STUDY design; reuse ideas/code under Apache |
| Dataherald | github.com/Dataherald/dataherald | Apache-2.0 [V] | PyPI 0.20.0 2024-05-20 [V] | 3.6k [F] | Not checked | DB scanner, golden SQL, enterprise API | Stale | STUDY |
| DB-GPT | github.com/eosphoros-ai/DB-GPT | MIT [V] | PyPI dbgpt 0.8.2, 26 Aug 2026 [V] | 20.3k [F] | vLLM / llama.cpp local models [F] | Full framework, text2sql fine-tune hub | Large, active | STUDY (too broad) |
| Chat2DB | github.com/chat2db/Chat2DB | Modified Apache (commercial limits) [V] | n/a | n/a | n/a | DB client with AI | Active | AVOID |
| SQLChat | github.com/sqlchat/sqlchat | MIT [V] | n/a | n/a | n/a | Chat UI to SQL | Light | STUDY UI only |
| DataLine | github.com/RamiAwar/dataline | GPL-3 [V] | n/a, seeking maintainers [F] | 1.6k [F] | Ollama not mentioned [F] | Local desktop-like chat with DBs incl. SQL Server | Hobby-grade | AVOID (GPL) |
| LlamaIndex SQL | github.com/run-llama/llama_index | MIT [V] | llama-index 0.14.26, 13 Nov 2026 [V] | n/a | Ollama integration `llama-index-llms-ollama` 0.12.0 [V] | NLSQL engines, DB readers | Mature, API churn | STUDY only; own pipeline preferred |
| LangChain SQL agent | github.com/langchain-ai/langchain | MIT [V] | langchain 1.6.0, 10 Dec 2026 [V] | n/a | Via integrations | SQL toolkit | Mature | AVOID as core (heavy, agent-style) |
| SQLBot | github.com/dataease/SQLBot | Modified GPL-3 [V] | n/a | n/a | n/a | Chat-BI | Active | AVOID |
| QueryWeaver | github.com/FalkorDB/QueryWeaver | AGPL-3 [V] | n/a | n/a | n/a | Graph-schema text2sql | Active | AVOID |
| PremSQL | github.com/Prem-AI/PremSQL | no LICENSE file found [V] | n/a | n/a | Local-model focus [K] | Local text2sql | Unknown | STUDY only after licence check |
| MindsDB | github.com/mindsdb/mindsdb | Conflicting: repo MIT vs PyPI ELv2 [V] | PyPI 26.1.0, 23 Apr 2026 [V] | n/a | n/a | AI data platform | Mature | AVOID |
| Defog SQLCoder / sql-eval | github.com/defog-ai/sqlcoder, sql-eval | Apache-2.0 code [V]; weights CC-BY-SA-4.0 [V HF] | sqlcoder PyPI Feb 2024 [V] | n/a | Local | Models + eval harness | Aging | AVOID models; STUDY sql-eval |
| OmniSQL | github.com/RUCKBReasoning/OmniSQL | Models Apache-2.0 (7B/14B/32B) [V HF]; repo has no LICENSE file [V] | Paper Mar 2025 [F] | n/a | Local | Text2SQL model + SynSQL-2.5M data pipeline (16k+ DBs) [F] | Research-grade, strong | ADOPT model option; STUDY synthesis |
| XiYan-SQL / XiYanSQL-QwenCoder | github.com/XGenerationLab/XiYan-SQL | Apache-2.0 repo [V] and model (3B/7B/14B/32B) [V HF] | n/a | n/a | Local | Multi-generator ensemble, M-Schema; 32B BIRD-dev 67.14 with M-Schema [F] | Research-grade | STUDY M-Schema; model option |
| Arctic-Text2SQL-R1-7B | HF Snowflake/Arctic-Text2SQL-R1-7B | Apache-2.0 [V HF] | n/a | n/a | Local | RL-trained: 68.9 BIRD-dev, 68.5 BIRD-test, 88.8 Spider-test [F] | Strong small model | ADOPT as optional SQL generator for typed-query fallbacks |
| CHESS | github.com/ShayanTalaei/CHESS | Apache-2.0 [V] | n/a | n/a | Mostly API LLMs | Schema selection + candidate generation + test-based selection | Research | STUDY |
| DIN-SQL | github.com/MohammadrezaPourreza/Few-shot-NL2SQL-with-prompting | MIT [V] | 2023 | n/a | API-LLM prompts | Decomposed prompting | Dated | STUDY only |

### 6.2 Semantic layers and metric stores usable from Python

| Name | URL | Licence | Last release | Local? | Can it be generated automatically? | Verdict |
|---|---|---|---|---|---|---|
| dbt-semantic-interfaces | github.com/dbt-labs/dbt-semantic-interfaces | Apache-2.0 [V] | 0.10.5, 10 Feb 2026 [V] | Pure Python | Yes: YAML/Pydantic spec we can emit | ADOPT as the typed schema (supports semi-additive via `non_additive_dimension`) [F] |
| MetricFlow (`dbt-metricflow`) | github.com/dbt-labs/metricflow | Apache-2.0 from 0.209; earlier AGPL/BSL [F] | PyPI 0.16.0, 16 Nov 2026 [V] | Needs dbt project + adapter [F] | Emit semantic-model YAML | STUDY renderer; heavy for desktop |
| Boring Semantic Layer | github.com/boringdata/boring-semantic-layer | MIT [V] | 0.3.19, 11 Nov 2026 [V]; 487 stars [F] | Ibis; DuckDB, Postgres etc. | Yes: dlt + LLM generator demo writes `semantic_model.json` [F] | STUDY; candidate runtime |
| Ibis | github.com/ibis-project/ibis | Apache-2.0 [V] | 12.0.0, 7 Feb 2026 [V] | Yes | n/a | ADOPT if we want a dataframe-style expression layer; SQLGlot-based internally [K] |
| xorq | github.com/xorq-labs/xorq | Apache-2.0 [V] | n/a | Yes | n/a | STUDY |
| Cube | github.com/cube-js/cube | Apache-2.0 default, some MIT [V] | cube-python client 0.5.1 [V] | Node server + Cube Store [K] | Schema files can be generated | AVOID (heavy server) |
| Malloy | github.com/malloydata/malloy | MIT [V] | n/a | Yes | Models are hand-written | STUDY language ideas only |
| Wren MDL | see 6.1 | Apache-2.0 [V] | active | Yes | Possible (JSON/Git files) | STUDY / export target |
| Apache Ossie (formerly OSI) | github.com/open-semantic-interchange/OSI (README: apache/ossie) | Apache-2.0 [V] | Spec active 2026 [F] | Spec + Python SDK | We generate it | ADOPT as interchange format |
| SLayer | github.com/motleyai/slayer | MIT [V] | Early (docs mention auto-ingestion, details not retrievable) [F] | Yes | Possibly | STUDY, watch |
| Snowflake semantic-model-generator | github.com/Snowflake-Labs/semantic-model-generator | Apache-2.0 [V] | n/a | Targets Snowflake Cortex (cloud) [K] | Yes, YAML from tables | STUDY prompts/structure only |

### 6.3 Automatic semantic-layer and metadata generation, join discovery, profiling

Papers and methods

| Item | Source | What it gives | Evidence |
|---|---|---|---|
| Automatic Metadata Extraction for Text-to-SQL (arXiv 2505.19988, Shkapenyuk, Srivastava, Johnson, Ghane, May 2025) | arxiv.org/abs/2505.19988 | Profiling + query-log analysis + SQL-to-text LLM generation; profiling-only with GPT-4o held #1 on BIRD at the time | [F]; no code link found |
| Scalable Join Inference for Large Context Graphs (arXiv 2603.04176, Mar 2026) | arxiv.org/abs/2603.04176 | Stats pruning then LLM for PK candidates and inclusion dependencies; query history refines joins; 78-100% precision on well-structured schemas, harder on poorly normalised | [F]; code not stated |
| Auto-BI (VLDB 2023, arXiv 2306.12515) | arxiv.org/abs/2306.12515 | Local join prediction + global k-Min-Cost-Arborescence to build star/snowflake; F1 > 0.9; sub-second on ~100 tables | [F]; no code found |
| Towards Agentic Schema Refinement (arXiv 2412.07786) | arxiv.org/abs/2412.07786 | Multi-agent LLM builds readable views over messy schemas | [F]; no code mentioned |
| Schema-Free Text-to-SQL from query logs (arXiv 2610.33946) | arxiv.org/pdf/2610.33946 | Query-log join graph + LLM metadata + PageRank; BEAVER 95.7% execution validity vs 60.8% RAG | [F] |
| Learning measures of semi-additive behaviour (arXiv 1512.03020) | arxiv.org/abs/1512.03020 | Case-based reasoning on concept, association type, coefficient of variation; 86% on ~100 IBM cases; manual labels | [F] |
| ChatGPT refining draft multidimensional schemata (arXiv 2502.02238) | arxiv.org/abs/2502.02238 | GPT-4o handles additivity with few errors, e.g. labelled NumberOfSeats semi-additive instead of non-additive; errors 9 to 4 per case after prompt work | [F] |
| SING-SQL (arXiv 2509.25672) | arxiv.org/abs/2509.25672 | Fully automatic synthetic Q-SQL for one target DB (sub-schema partition, LLM judge, repair, coverage pass); needs FKs restored manually | [F]; repo has no LICENSE file [V] |
| OmniSQL / SynSQL-2.5M (arXiv 2503.02240) | arxiv.org/pdf/2503.02240 | Large-scale Q-SQL synthesis and trained models | [F] |

Libraries

| Name | URL | Licence | Last release | Role | Verdict |
|---|---|---|---|---|---|
| Desbordante | github.com/Desbordante/desbordante-core; PyPI `desbordante` | AGPL-3.0-only [V] | 2.5.0, 30 Sep 2026 [V] | INDs (exact, approximate, conditional), FDs, UCCs; Python bindings (C++ core) [F] | AVOID in product (AGPL). Offline oracle for testing only. |
| Metanome algorithms | github.com/HPI-Information-Systems/metanome-algorithms | Apache-2.0 [V] | Research code (Java) [K] | SPIDER/BINDER/HoPF-style IND algorithms; HPI's 13-algorithm IND evaluation [F] | STUDY algorithms; do not embed Java. |
| pyfd | PyPI `pyfd` | MIT [V] | 0.2.0, 25 Jun 2019 [V] | Functional dependencies | AVOID (dead). |
| datasketch | PyPI `datasketch` | MIT [V] | 2.0.0, 5 Jul 2026 [V] | MinHash/LSH/HLL for containment estimates | ADOPT |
| rapidfuzz | PyPI | MIT [V] | 3.14.7, 1 Dec 2026 [V] | Name similarity | ADOPT |
| Sherlock / Sato / DoDuo | github.com/megagonlabs/sato, doduo (Apache-2.0) [V]; sherlock repo licence not found at standard path [V] | research code, 2019-2022 [K] | Column semantic type (VizNet-trained) | STUDY; modern approach is LLM annotation with constrained output |
| ydata-profiling | PyPI | MIT [V] | 4.18.4, 22 Apr 2026 [V] | Pandas profiling reports | Optional |
| DataProfiler (Capital One) | github.com/capitalone/DataProfiler | Apache-2.0 [V] | 0.14.0, 10 Sep 2026 [V] | Profiling + neural data labeler (PII/types) | STUDY / optional |
| Great Expectations | PyPI | Apache-2.0 [V] | 1.25.0, 12 Nov 2026 [V] | Expectations/validation | Optional |
| pandera | PyPI | MIT [V] | 0.36.0, 10 Nov 2026 [V] | DataFrame schema validation | Optional |
| whylogs | PyPI | Apache-2.0 [V] | 1.6.4, 3 Dec 2024 [V] | Streaming profiles | AVOID (stale) |
| Soda Core | github.com/sodadata/soda-core | Elastic License 2.0 / PyPI "Proprietary" [V] | 4.34.0, 8 Dec 2026 [V] | DQ checks | AVOID |
| dbt-osmosis | PyPI | Apache-2.0 [V] | 1.6.0, 18 Nov 2026 [V] | Propagates/generates YAML docs for dbt | STUDY |
| datacontract-cli | github.com/datacontract/datacontract-cli | MIT [V] | active 2026 [V] | Data contract import from DB schema | STUDY |

### 6.4 Data catalogs (automatic discovery and lineage)

| Name | Licence | Last release | Weight | Reusable? | Verdict |
|---|---|---|---|---|---|
| DataHub (`acryl-datahub`) | Apache-2.0 [V] | 1.9.0.4, 8 Dec 2026 [V] | Needs Kafka/Elasticsearch/MySQL stack for the full server [K]; the ingestion library alone is pip-installable [V] | Source connectors (including mssql) and SQL lineage parser (built on SQLGlot [K]) | STUDY connectors; not embeddable as server |
| OpenMetadata | Root Apache-2.0 [V README] but `ingestion/` = Collate Community License [V] | 2.1.1.0, 24 Nov 2026 [V] | Server + Elasticsearch + MySQL/Postgres [K] | Profiler and connector ideas | AVOID code dependency (licence); STUDY design |
| Amundsen | Apache-2.0 [V] | databuilder 7.5.1, Aug 2024 [V] | Neo4j/ES stack [K] | Stale | AVOID |
| Marquez / OpenLineage | Apache-2.0 [V] | openlineage-python 1.56.0, 10 Dec 2026 [V] | Runtime lineage event server | Not relevant for static schema discovery | AVOID (maybe emit OpenLineage later) |

### 6.5 Schema drift and incremental refresh

I found no open-source project that keeps an LLM knowledge layer incrementally in sync with a changing database. The web search returned generic SQL Server schema-drift guides and Microsoft DACPAC articles [B], and patents. Reusable pieces:

| Piece | Licence | Use |
|---|---|---|
| SQLAlchemy `inspect()` reflection [V] | MIT | Snapshot of tables/columns/keys |
| Alembic autogenerate compare [V] | MIT | Diff stored vs live metadata |
| sqlalchemy-diff [V] | Apache-2.0 (classifier), v1.2.0 18 Nov 2026 | Diff two DB schemas |
| dlt schema contracts (`dlt`, Apache, 1.33.0 2 Dec 2026) [V] | Apache-2.0 | Pattern for evolve/freeze/discard on schema change |
| SQL Server `sys.objects.modify_date`, DDL triggers, Query Store [K] | n/a | Cheap change signal and query-history source (not researched in this task) |
| Auto Ontology re-ingest + "semantic scheduler" that replays tagging rules [F] | Apache-2.0 | Study how it recompiles; incremental behaviour not documented in what I read |

Pattern to adopt: fingerprint per table (columns + types + keys + approximate row-count band + value-distribution sketch) and per-card dependency lists; on drift, recompute only affected cards, joins, metrics, then re-run regression questions; keep old versions for rollback. This is design advice [K], not an existing library.

### 6.6 Local document RAG stacks and retrieval components

| Name | Licence | Last release / stars | Offline | Verdict |
|---|---|---|---|---|
| RAGFlow | Apache-2.0 [V] | ragflow-sdk 1.1.0, 7 Dec 2026 [V] (SDK needs Python 3.13+) | Docker multi-service [K] | AVOID embedding; STUDY chunking templates |
| Kotaemon | Apache-2.0 [V] | 25.9k stars [F] | Ollama / llama-cpp-python local [F] | STUDY (hybrid + rerank + citations) |
| AnythingLLM | MIT [V] | 67.5k stars [F] | Runs locally but contacts cdn.anythingllm.com and GitHub for some files unless avoided [F] | AVOID for strict-offline |
| PrivateGPT | Apache-2.0 [V] | 57.6k stars [F] | Uses an external OpenAI-compatible server [F] | STUDY |
| Open WebUI | Custom BSD-style + branding clause [V] | n/a | Local | AVOID |
| LightRAG | MIT [V] | lightrag-hku 1.5.8, 23 Nov 2026 [V] | Local possible | Not needed |
| GraphRAG (Microsoft) | MIT [V] | 3.3.0, 8 Oct 2026 [V] | Local models poor/expensive for indexing [K] | Not needed |
| Haystack | Apache-2.0 [V] | 3.6.0, 10 Dec 2026 [V] | Yes | Optional library |
| txtai | Apache-2.0 [V] | 9.15.0, 23 Nov 2026 [V] | Yes | Optional library |
| Docling | MIT [V] | 2.158.0, 10 Dec 2026 [V] | Models need pre-download [K] | ADOPT (PDF/DOCX/XLSX layout parsing) |
| MarkItDown | MIT [V] | 0.1.10, 3 Dec 2026 [V] | Yes | ADOPT light path |
| Unstructured | Apache-2.0 [V] | 0.27.39, 2 Dec 2026 [V] | Yes (OSS lib) | Alternative |
| sqlite-vec | MIT or Apache-2.0 (two licence files) [V] | 0.1.9, 31 Mar 2026 [V]; "pre-v1, expect breaking changes" [V] | Yes | ADOPT pinned |
| LanceDB | Apache-2.0 [V] | 0.42.1, 30 Nov 2026 [V] | Embedded | ADOPT |
| Chroma | Apache-2.0 [V] | 1.5.9, 5 May 2026 [V] | Embedded | Alternative |
| Qdrant (local mode) | Apache-2.0 [V] | qdrant-client 1.20.1, 11 Dec 2026 [V] | Embedded or server | Alternative |
| bge-m3 | MIT [V HF] | dense + sparse + multi-vector, 8192 tokens, 1024-d [F] | Yes | ADOPT |
| Qwen3-Embedding-0.6B | Apache-2.0 [V HF] | 32k context, 32-1024 dims, MTEB Eng v2 70.70 [F] | Yes | ADOPT option |
| nomic-embed-text-v2-moe | Apache-2.0 [V HF] | 475M params, max 512 tokens, ~100 languages [F] | Yes | Short cards only |
| bge-reranker-v2-m3 | Apache-2.0 [V HF] | 0.6B [F] | Yes | ADOPT |
| FlagEmbedding | MIT [V] | PyPI 1.4.2, 24 Aug 2026 [V] | Yes | Helper library |

### 6.7 Evaluation

| Item | Facts | Use |
|---|---|---|
| BEAVER (enterprise) | Real private warehouses and query logs; GPT-4o, Llama3.1-70B/8B scored 0.0 end-to-end; table-retrieval and column-mapping far below Spider/BIRD; exact column-mapping max 6.0% [F]. Dataset on HF (beaverbench/beaver-table) [F]; leaderboard page lists no entries in the cached copy [F]. | Primary stress test of knowledge-layer value |
| Spider 2.0 | 632 enterprise workflow tasks, DBs often > 1,000 columns; Lite has 135 SQLite examples; Snow top 96.70, Lite top 76.23, DBT top 65.6 on leaderboard page (undated, agent systems) [F]; repo MIT [V] | Secondary; SQLite subset runs locally |
| BIRD | Dev/test with evidence; open on-prem model results: Qwen2.5-Coder-32B 54.89% zero-shot, 56.19% with execution-guided self-correction; schema linking no gain [F]; Arctic-Text2SQL-R1-7B 68.9 dev [F]; leaderboard aggregator top entries (CHESS+GPT-5 73.0 BIRD / 35.2 Spider2) [B] | Sanity benchmark |
| auto-ontology-eval (NVIDIA) | Measures accuracy lift with/without ontology; BIRD or your own gold SQL [F] | Adopt the method |
| SING-SQL / OmniSQL synthesis | Automatic Q-SQL for a new DB; LLM judge + repair [F] | Per-customer golden set |
| RAGAS | Apache-2.0 [V], v0.4.4 14 Nov 2026 | Doc-RAG faithfulness only; does not verify numbers |
| How others get "no wrong numbers" | Common practice found: execution-result comparison against gold SQL, answers returned with SQL and steps, validation of names against the catalog before execution, execute-and-repair, and abstain when no term covers the question (`check_answerable`) [F]. I found no benchmark that measures numeric hallucination in the final natural-language answer; the standard is to render numbers from result rows by code, which is already our rule. | Adopt: result-set equality + answer-number-from-rows assertion + abstention tests |

### 6.8 Local LLMs and constrained decoding (Mac mini)

| Model / tool | Licence | Facts | Verdict |
|---|---|---|---|
| gpt-oss-20b | Apache-2.0 [V HF] | 21B total, 3.6B active (MoE), runs in 16 GB with MXFP4, native structured outputs / function calling [F] | Strong default candidate for JSON planning on 24-32 GB Macs (check your RAM) |
| Qwen3-Coder-30B-A3B-Instruct | Apache-2.0 [V HF] | 30.5B total, 3.3B active (MoE), 262k native context [F] | Candidate for SQL/typed-query generation; MoE makes it fast on unified memory |
| OmniSQL-7B/14B/32B | Apache-2.0 [V HF] | Trained on SynSQL-2.5M; beats GPT-4o / DeepSeek-V3 on many sets per card [F] | Candidate raw-SQL fallback |
| XiYanSQL-QwenCoder (3B-32B) | Apache-2.0 [V HF] | 32B: 67.14 BIRD-dev with M-Schema [F] | Candidate |
| Arctic-Text2SQL-R1-7B | Apache-2.0 [V HF] | 68.9 BIRD-dev [F] | Best small SQL specialist found |
| Leaderboard-aggregator numbers (DeepSeek V3.2 64.9, Qwen 3.5 Coder 63.8 BIRD) | n/a | [B] aggregator site, not primary | Do not rely |
| llama.cpp server | MIT [V] | `json_schema` and `grammar` request fields; `response_format` on `/chat/completions` [V]; schema not shown to the model, so describe it in the prompt [V] | ADOPT runtime contract |
| mlx-lm | MIT [V] | 0.32.2, 16 Oct 2026 [V]; reported to ignore `response_format` [F, single paper] | Use for speed only if constrained decoding is verified in our tests |
| LM Studio, Ollama | Ollama MIT [V] (python 0.6.5, 3 Dec 2026); LM Studio closed app [K] | Ollama has structured outputs [K] | Support via OpenAI-compatible API |
| Outlines / XGrammar / Instructor | Apache-2.0 / Apache-2.0 / MIT [V] | outlines 1.3.3, xgrammar 0.2.9 (9 Nov 2026), instructor 1.18.0 [V] | Use Pydantic + Instructor as client-side validation/retry; XGrammar/Outlines only if the runtime supports them |
| Embedding runtime | fastembed (Apache) [V], onnxruntime (MIT) [V] | | Avoids PyTorch in installer |

Mac mini note: memory configuration of the target machine was not provided; the above sizes are model facts, not fit guarantees.

---

## 7. Sources

Repo licence files (raw.githubusercontent.com/<owner>/<repo>/<branch>/LICENSE), all read this session:
- vanna-ai/vanna, Canner/WrenAI (LICENSE overview + LICENSE-APACHE-2.0 / CC-BY-4.0 / AGPL-3.0 files), Canner/wren-engine, Dataherald/dataherald, eosphoros-ai/DB-GPT, chat2db/Chat2DB, sqlchat/sqlchat, RamiAwar/dataline, dataease/SQLBot, FalkorDB/QueryWeaver, mindsdb/mindsdb, run-llama/llama_index, langchain-ai/langchain, defog-ai/sqlcoder, defog-ai/sql-eval, XGenerationLab/XiYan-SQL, ShayanTalaei/CHESS, MohammadrezaPourreza/Few-shot-NL2SQL-with-prompting
- dbt-labs/metricflow, dbt-labs/dbt-semantic-interfaces, cube-js/cube, boringdata/boring-semantic-layer, ibis-project/ibis, malloydata/malloy, xorq-labs/xorq, motleyai/slayer, open-semantic-interchange/OSI (Apache Ossie), Snowflake-Labs/semantic-model-generator
- desbordante/desbordante-core (COPYING = AGPL-3.0), HPI-Information-Systems/metanome-algorithms, megagonlabs/sato, megagonlabs/doduo, ydataai/ydata-profiling, capitalone/DataProfiler, great-expectations/great_expectations, sodadata/soda-core (Elastic License 2.0), unionai-oss/pandera, whylabs/whylogs
- datahub-project/datahub, open-metadata/OpenMetadata (root and ingestion/LICENSE), amundsen-io/amundsen, MarquezProject/marquez, OpenLineage/OpenLineage
- infiniflow/ragflow, Cinnamon/kotaemon, Mintplex-Labs/anything-llm, zylon-ai/private-gpt, open-webui/open-webui, HKUDS/LightRAG, microsoft/graphrag, deepset-ai/haystack, neuml/txtai, docling-project/docling, Unstructured-IO/unstructured, microsoft/markitdown, asg017/sqlite-vec (LICENSE-MIT, LICENSE-APACHE), lancedb/lancedb, chroma-core/chroma, qdrant/qdrant
- ggml-org/llama.cpp, ml-explore/mlx-lm, dottxt-ai/outlines, mlc-ai/xgrammar, 567-labs/instructor, ollama/ollama, explodinggradients/ragas, xlang-ai/Spider2, tobymao/sqlglot, sqlalchemy/sqlalchemy, FlagOpen/FlagEmbedding, NVIDIA/auto-ontology, rickragv/ontology-layer, semantica-agi/semantica, datacontract/datacontract-cli, lightdash/lightdash, metabase/metabase

READMEs and docs read:
- https://raw.githubusercontent.com/NVIDIA/auto-ontology/main/README.md and /docs/architecture.md
- https://raw.githubusercontent.com/rickragv/ontology-layer/main/README.md
- https://raw.githubusercontent.com/Canner/WrenAI/HEAD/README.md
- https://raw.githubusercontent.com/open-semantic-interchange/OSI/main/README.md (Apache Ossie)
- https://raw.githubusercontent.com/vanna-ai/vanna/main/README.md; https://github.com/vanna-ai/vanna (archived notice)
- https://raw.githubusercontent.com/desbordante/desbordante-core/main/README.md
- https://raw.githubusercontent.com/dbt-labs/metricflow/main/README.md; https://docs.getdbt.com/docs/build/measures
- https://raw.githubusercontent.com/boringdata/boring-semantic-layer/main/README.md; https://dlthub.com/blog/building-semantic-models-with-llms-and-dlt
- https://raw.githubusercontent.com/ggml-org/llama.cpp/HEAD/grammars/README.md
- https://semanticlayer.readthedocs.io/en/latest/dbt/slayer_vs_dbt/
- GitHub repo pages for star counts: Dataherald, WrenAI, DataLine, DB-GPT, Kotaemon, AnythingLLM, PrivateGPT, Auto Ontology, boring-semantic-layer

PyPI JSON records (https://pypi.org/pypi/<name>/json): vanna, wrenai, wren-engine, ibis-framework, dbt-metricflow, dbt-semantic-interfaces, boring-semantic-layer, sqlglot, sqlalchemy, desbordante, pyfd, ydata-profiling, dataprofiler, great-expectations, soda-core, pandera, whylogs, acryl-datahub, openmetadata-ingestion, amundsen-databuilder, openlineage-python, ragflow-sdk, lightrag-hku, graphrag, haystack-ai, txtai, docling, unstructured, markitdown, sqlite-vec, lancedb, chromadb, qdrant-client, llama-index, langchain, dataherald, dbgpt, sentence-transformers, FlagEmbedding, outlines, xgrammar, instructor, llama-cpp-python, mlx-lm, mlx-embeddings, ollama, ragas, sqlfluff, datasketch, mindsdb, sqlmesh, dlt, pymssql, pyodbc, pyside6, fastembed, alembic, sqlalchemy-diff.

Hugging Face model cards (via fetch): seeklhy/OmniSQL-7B, XGenerationLab/XiYanSQL-QwenCoder-32B-2504, Snowflake/Arctic-Text2SQL-R1-7B, Qwen/Qwen3-Coder-30B-A3B-Instruct, openai/gpt-oss-20b, BAAI/bge-m3, BAAI/bge-reranker-v2-m3, Qwen/Qwen3-Embedding-0.6B, nomic-ai/nomic-embed-text-v2-moe, defog/sqlcoder-7b-2.

Papers and benchmarks:
- https://arxiv.org/abs/2505.19988 (Automatic Metadata Extraction for Text-to-SQL)
- https://arxiv.org/abs/2603.04176 (Scalable Join Inference for Large Context Graphs)
- https://arxiv.org/abs/2306.12515 (Auto-BI)
- https://arxiv.org/abs/2412.07786 (Agentic Schema Refinement)
- https://arxiv.org/pdf/2610.33946 (Schema-Free Text-to-SQL from query logs)
- https://arxiv.org/pdf/1512.03020 (Learning measures of semi-additive behaviour)
- https://arxiv.org/pdf/2502.02238 (ChatGPT for multidimensional schemata)
- https://arxiv.org/abs/2409.02038 (BEAVER)
- https://arxiv.org/pdf/2606.29733 (on-prem open LLMs on BIRD)
- https://arxiv.org/html/2509.25672v1 (SING-SQL)
- https://arxiv.org/pdf/2503.02240 (OmniSQL)
- https://arxiv.org/html/2604.18566v2 (local LLM structured-output comparison, mlx_lm vs llama.cpp)
- https://spider2-sql.github.io/ ; https://beaverbench.github.io/ ; https://bird-bench.github.io
- [B] https://awesomeagents.ai/leaderboards/text-to-sql-leaderboard/ ; https://bestllmfor.com/best/coding-sql-generation/ (unverified aggregators; only used where marked)

Other: https://docs.snowflake.com/release-notes/2026/other/2026-03-05-semantic-views-semi-additive-metrics (found via search, not opened) ; Microsoft Learn / dev.to schema-drift articles (search results only, not read).

---

## 8. Open items to verify next

1. Last-commit dates and exact stars (GitHub API was blocked): re-check Auto Ontology, WrenAI, ontology-layer before committing to any dependency.
2. Read Auto Ontology `docs/architecture.md` "re-ingest" and `semantic_scheduler.py` to see whether refresh is incremental; read its `docs/connections.md` to see how hard adding a SQL Server connector is.
3. Confirm that `dbt-semantic-interfaces` can be used standalone (without a dbt project) for our typed model, and that `dbt-metricflow` renders T-SQL.
4. Confirm Ossie handles additivity metadata; otherwise use its extension registry.
5. Confirm the mlx_lm `response_format` finding with our own test; test llama.cpp GBNF latency on the target model.
6. Legal read of Microsoft ODBC Driver redistribution terms and Qt LGPL packaging.
7. Docling offline model bundling test.
