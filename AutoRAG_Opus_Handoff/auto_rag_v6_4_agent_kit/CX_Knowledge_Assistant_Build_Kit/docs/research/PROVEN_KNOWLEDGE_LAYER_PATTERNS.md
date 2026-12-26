# Proven knowledge-layer patterns for LLM over enterprise databases and documents

Research date: 12 Dec 2026. Method: official docs and engineering blogs fetched in this session; evidence tags used throughout:
- [D] official product documentation page read in this session
- [E] vendor/company engineering blog read in this session
- [P] paper abstract or paper text read in this session
- [S] only seen in a search result listing, or stated from general knowledge, NOT verified (treat as a lead)

---------------------------------------------------------------------
## 1. Plain-English summary (10 lines)

1. Every serious product puts a curated "semantic layer" between the AI and the raw tables; none of them let the model guess from raw table names alone.
2. That layer is a small text file (usually YAML) or a set of settings that says, per table and column: what it means in business words, what type it is, and what values it holds.
3. It also stores the business definitions of KPIs (formula, filters), the approved ways to join tables, and which numbers must not be added up across time.
4. Everybody also keeps a list of "question + correct SQL" examples; this is the single most reused trust device.
5. Short free-text rules ("fiscal year starts in April", "use table X for headcount") are allowed but every vendor says: keep them few.
6. The AI does not copy your data: the product asks the AI to write a query, then runs it live on your database with the user's permissions. Only small "value lists" are cached so spelling like "iced tea" maps to the stored value.
7. Machines can draft most of it (descriptions, keys, joins, sample values, example queries from query history); humans still have to approve the meaning of KPIs, the rules, and the example answers.
8. Measured results agree: adding a hand-written semantic document lifted accuracy about 17-23 points in one 2026 study; on a hard real-enterprise benchmark (BEAVER) even the best agents got about 11%, so the layer matters more than the model.
9. For documents (PDF/Word) the proven recipe is: parse with layout, cut into ~500-token pieces, attach metadata, index for both keywords and meaning, re-index only what changed.
10. Our plan: copy the shared structure, use the open Ossie/OSI spec as the base file format, extend it with the missing fields, auto-draft everything we can, and force a human check only on the few things all products leave to people.

---------------------------------------------------------------------
## 2. Comparison table

Legend: "-" = not documented on pages I read (not necessarily absent). Tags in brackets.

| Product | Storage format | Per-object fields (main) | Sample values | Synonyms | Verified / example queries | Relationships / joins | Aggregation / additivity | Time handling | Delivered to LLM | Live vs copy | Refresh | Automation | Licence / availability |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Snowflake Cortex Analyst** (semantic view; legacy YAML on stage) [D] | Schema object in Snowflake (semantic view) or YAML; YAML spec is public | table: name, description, base_table, primary_key, unique_keys, synonyms, tags. dimension/fact: name, description, expr, data_type, synonyms, sample_values, is_enum, access_modifier. metric: expr, non_additive_dimensions, using_relationships | `sample_values` + `is_enum`; or `cortex_search_service` for >~10 distinct values | Yes, per object; docs advise add manually, auto ones often hurt | `verified_queries`: name, question, sql, verified_by, verified_at, use_as_onboarding_question | `relationships`: left/right table, column pairs, asof/range; cardinality inferred from keys | `non_additive_dimensions`; metrics defined once; derived metrics | `time_dimensions`; asof/range joins | Pipeline of agents: classify, extract features, enrich (retrieve similar verified queries + literal search), several LLMs write SQL, compiler-error loop, synthesizer [E]. Docs say keep a view under ~100k tokens to avoid pruning, so pruning exists [D] | Live: SQL runs in your warehouse under RBAC | Edit YAML/view; suggestions from query history and usage proposed to humans | Autopilot drafts from tables, query history, example SQL, Tableau/Power BI/Looker models; suggestions need human accept | Proprietary service; YAML spec is documentation only |
| **Databricks Genie (agent space)** + **metric views** [D] | Genie config stored in workspace; metric views are YAML objects in Unity Catalog | Knowledge store: table/column descriptions, column synonyms, hidden columns, join relationships, SQL expressions (measures, filters, dimensions). Separate: example SQL, text instructions, benchmarks. Metric view YAML: version, source, joins, filter, fields, measures, window, materialization; per-field comment/display name/format/synonyms | "Format assistance" (representative values) and "entity matching" (up to 1,024 values per column, 127 chars, 120 columns), automatic | Yes (column synonyms) | Example SQL (counts toward 100 instruction cap) | Join relationships; PK/FK become joins automatically | Measures in metric views/SQL expressions | Window measures (trailing, YTD etc.) in metric views | Not documented how context reaches the model; docs push small spaces (<=5 tables recommended, 50 hard) | Live on warehouse, UC permissions; entity-matching values stored in workspace bucket | "Refresh prompt matching" button; knowledge mining suggests expressions/joins from author feedback | Medium: UC metadata, key-based joins, prompt matching automatic; rest manual | Proprietary; metric view spec is Databricks-defined |
| **Microsoft Fabric data agent / Power BI Copilot** [D] | Settings on the agent; for semantic models: Prep-for-AI saved in the model (LSDL) | Agent: schema selection, schema object descriptions (preview), data source instructions, example queries (up to 100 per source, 5 sources). Model: AI data schema (subset), AI instructions, verified answers (visual + 5-7 trigger questions, <=3 filters) | Tool reads min/max of numeric columns and indexes instance values (needs Q&A setting) | Model synonyms via linguistic schema; read as metadata | Example queries (SQL/DAX/KQL pairs); verified answers | Documented as text instructions (join keys, grain) for SQL sources; model relationships for semantic models | Explicit DAX measures required; implicit measures unpredictable | Date/fiscal logic goes in instructions | NL2SQL / NL2DAX / NL2KQL tools; semantic-model tool relies only on model metadata + Prep for AI | Live, user credentials, read-only | Edit; no scheduled rebuild documented | Manual authoring, AI suggestions limited | Proprietary |
| **Google: BigQuery agents / Conversational Analytics API / Looker** [D] | Agent context as YAML-ish string + objects via API; LookML in Looker | tableReferences: schema description, synonyms, tags; fields: name, description, synonyms, tags; example_queries (question + SQL, parameterized); user_functions; system_instruction with tables, relationships, glossaries, additional_descriptions. Looker: glossary (term, description, synonyms), golden queries (questions + Looker query), 30-50 recommended | Mentioned in intro, not a documented field | Yes (fields, glossary) | Example queries / golden queries | Declared in system_instruction `relationships`; Knowledge Catalog suggests joins from constraints, query logs, Gemini inference | Via LookML measures (Looker) | LookML dimension groups [S] | Structured context is folded into system instructions at agent creation | Live | Catalog metadata editable; re-publish | BigQuery data insights auto-generate table/column descriptions, relationships, sample queries; stewards review before publish | Proprietary; API GA/preview mix |
| **Amazon QuickSight/Quick topics + semantic datasets; Bedrock structured KB** [D] | Topic object (API JSON); newer "dataset enrichment" fields on the dataset; Bedrock generationContext JSON | TopicColumn: friendly name, description (500 chars), synonyms, cell-value synonyms, data role, semantic type, default/allowed/not-allowed aggregation, NonAdditive, time granularity, include/hide, never-aggregate-in-filter. Dataset enrichment: description, additional notes (synonyms), custom instructions. Bedrock: tables/columns description + INCLUDE/EXCLUDE, curatedQueries | Cell-value synonyms and indexed values | Yes (field, value) | Verified questions (Quick); curatedQueries (Bedrock) | Topic-level relationships across datasets | Strongest explicit aggregation rules of all products | TimeGranularity per column | Not documented | Quick: SPICE import or direct query; Bedrock: queries Redshift/Glue in place [D partly] | Edit; activity tab guides fixes | AI-suggested questions; rest manual | Proprietary |
| **ThoughtSpot Spotter** [D partial] | Model object (TML) in ThoughtSpot | Column description + AI Context (<=400 chars, per column), data model instructions, Spotter instructions, memory (reference questions, business terms) | Indexing of values for matching | Synonyms (not read in detail [S]) | Reference questions (legacy memory) | Model joins | Column aggregation property [S] | - | Context: instructions, model semantics, memory, external sources | Live (cloud DW) | AI Context regenerated on demand; overwrites manual edits | Auto-generates AI Context at model creation (<1,000 columns, from 26.9) | Proprietary |
| **Tableau Pulse** [D] | Metric definition on a published data source | measure, aggregation, time dimension, minimum granularity, definition filters, insight dimensions (first 20 used), favourable direction, number format, description | - | - | - | - | Aggregation chosen per metric | Time dimension + minimum granularity | - | Live/extract of the data source | - | Manual | Proprietary |
| **dbt Semantic Layer / MetricFlow** [D] | YAML in dbt project (v1.12+ also accepts Ossie documents) | semantic model block: entities (primary/foreign/unique/natural), dimensions (categorical/time + granularity), simple metrics (agg, expr, label, description), agg_time_dimension, config.meta | - | Not in spec | - | Entities = join keys; joins derived | agg per metric | agg_time_dimension, granularity | Via API/MCP: LLM asks for metrics/dimensions, MetricFlow writes SQL | Live | Git/CI | Manual (some AI tooling) | MetricFlow Apache-2.0 [S]; Semantic Layer API is dbt Cloud paid [S] |
| **Cube** [D partial] | YAML/JS data model | description (cubes, views, measures, dimensions, segments); `meta.ai_context` on views/measures/dimensions (<=2,000 chars, AI-only); views are the AI surface | - | - (not on page) | - | joins in model | measures | time dimensions, granularities | Agent reads view metadata + ai_context | Live + pre-aggregations (cached) | Pre-agg refresh keys | Manual | Core open source, platform commercial [S] |
| **AtScale SML** [D partial] | YAML (open source repo semanticdatalayer/SML) | metrics, dimensions, calculations, hierarchies, semi-additive measures, many-to-many | - | - | - | yes | semi-additive supported | yes | via MCP/AI-Link [S] | Live virtualized + aggregates | - | Manual | SML open source; licence text not confirmed |
| **Apache Ossie (ex-OSI)** [D, read spec.md directly] | YAML/JSON, one model per document, version 0.3.0.dev0 (draft) | model: version, name, description, ai_context, datasets, relationships, metrics. dataset: name, source, primary_key, unique_keys, description, ai_context, fields, metrics. field: name, expression(sql + nonportable_dialects), dimension.is_time, label, display_name, description, datatype, ai_context, extended_metadata. metric: name, expression, display_name, description, datatype, ai_context. relationship: name, from/to, from_columns/to_columns, cardinality (ManyToOne/OneToMany/OneToOne), ai_context | NO dedicated field | In `ai_context.synonyms` | NO dedicated field (ai_context.examples = sample questions only) | Yes + cardinality | `extended_metadata.default_aggregation` (sum/avg/.../none); NO non-additive rule | `is_time`, `default_time_granularity` | Not prescribed (interchange spec) | n/a | n/a | n/a | Apache-2.0; incubating at ASF since 10 Jul 2026 [D] |
| **WrenAI** [D partial] | MDL (git-friendly) + `instructions.md`, `queries.yml` files; LanceDB memory index | models, columns, relationships, views, metrics (MDL); business meaning in instructions.md; proven examples in queries.yml | - | - | queries.yml | MDL relationships | metrics | cumulative metrics [S] | Schema-aware hybrid retrieval + recalled past queries | Live, dry-plan validation, row limits | files in git | Mixed | Core Apache-2.0; RLS, UI commercial [D] (older WrenAI was AGPL [S]) |
| **NVIDIA Auto Ontology** [D via news article] | Postgres + pgvector catalogue/ontology/embeddings; format not stated | Discover (ontology from metadata) > Ground > Validate (certified definitions, lineage) > Expose (MCP/CLI/API) > Learn (certified corrections) | - | not mentioned | few-shot exemplars used in eval arm | relationships | metrics | - | MCP | Live | Learn loop | Starting ontology generated; experts certify | Apache-2.0 |
| **Vanna** [S] | Vector store | Training data types (from general knowledge, fetch failed): DDL, documentation, question-SQL pairs | - | - | question-SQL pairs | - | - | - | Retrieval of nearest DDL/docs/examples into prompt | Live | Retrain | Manual feed | MIT [D] |
| **Dataherald** [D partial] | Engine service + vector DB | Details not verified | - | - | golden SQL [S] | - | - | - | - | Live | - | - | Apache-2.0 [D] |
| **DB-GPT** [D partial] | Platform with knowledge bases | Not described on page | - | - | - | - | - | - | - | Live | - | - | MIT [D] |
| **LlamaIndex SQL retrievers** [D] | ObjectIndex over table schemas + per-table row vector index | per table: LLM-written name + short summary + schema text | Top-2 similar rows per retrieved table shown to LLM | - | - | - | - | - | Retrieve top-3 tables, add schema + example rows to prompt | Live | Rebuild index | LLM summaries automatic | MIT [S] |
| **DataHub Agent Context Kit** [D] | Metadata graph, served by MCP | descriptions, tags, glossary terms, ownership, domains, lineage, sample SQL queries, usage stats, quality signals | - | glossary terms | sample queries | lineage | - | - | Tools: search, get_entities, get_lineage, list_schema_fields, get_dataset_queries | Live (metadata only) | Continuous ingestion | Ingestion automatic; curation manual | Open source core [S] |
| **Google Knowledge Catalog (Dataplex)** [D] | Catalog aspects; LookupContext API returns YAML/JSON with context_budget | AI-generated column descriptions, table summaries, recommended joins, suggested example queries; curated glossary, trust aspects, golden queries | - | glossary synonyms | verified "golden" queries | recommended joins | - | - | MCP / LookupContext within a token budget | Live | Crawlers | Auto-generated + steward review | Proprietary |

---------------------------------------------------------------------
## 3. The consensus architecture

### 3.1 Layered structure (what almost all proven systems share)

L0 Physical metadata: tables, columns, types, keys, constraints (read from the database).
L1 Logical model: business names and descriptions, keys, grain, relationships with cardinality.
L2 Semantic definitions: dimensions, time dimensions, facts, metrics (aggregate expression, filters, additivity), reusable filters.
L3 Value layer: sample values, enums, searchable value index for high-cardinality columns, value synonyms.
L4 Proof layer: verified question to SQL pairs, benchmark questions.
L5 Rules layer: short instructions, glossary terms, routing hints between sources.
L6 Document layer: chunks with metadata, linked to tables/metrics by glossary terms.

### 3.2 Recommended schema (field list) and who uses each field

A = fill automatically; A+H = auto draft, human approve; H = human only (every product leaves it to people).

| Object | Field | Used by | Fill |
|---|---|---|---|
| Logical table | name, source (physical table or SQL), description | Snowflake, Ossie, dbt, QuickSight, Bedrock, Google, Genie, LlamaIndex | name/source A; description A+H (LLM draft from schema + profile + query log; BigQuery data insights and Autopilot do this) |
| Logical table | primary_key, unique_keys | Snowflake, Ossie, dbt entities | A (constraints; or distinct-count inference as Autopilot does) |
| Logical table | grain statement ("one row per order line") | Fabric guidance, Pinterest-style docs | A+H (infer from key, human confirms) |
| Logical table | synonyms, tags, owner, domain | Snowflake, Google, DataHub | tags/owner A (catalogue); synonyms H or A+H |
| Column / dimension | name, expr, data_type, description | all | name/type A; description A+H |
| Column / dimension | sample_values + is_enum | Snowflake, Genie (format assistance), LlamaIndex rows | A (profile; low-cardinality list; mark is_enum when distinct count small) |
| Column / dimension | value search index (high-cardinality) | Snowflake Cortex Search, Genie entity matching, QuickSight cell-value index, Pinterest low-cardinality values | A |
| Column / dimension | synonyms | Snowflake, Genie, Google, QuickSight, Ossie ai_context | A+H (docs warn auto synonyms can hurt; start from glossary and query-log phrases, human prunes) |
| Column / dimension | hidden / include flag, access modifier | Snowflake, Genie, QuickSight, Ossie hidden | A+H (default hide technical columns; human confirms) |
| Time dimension | name, expr, granularity default, is_time | Snowflake, dbt, Ossie, QuickSight, Tableau | A (types) + H for the default reporting time column of each fact |
| Fact (row-level number) | expr, data_type, access (private/public) | Snowflake | A (numeric columns) |
| Measure / metric | name, expr (aggregate), description | all semantic layers | expr from simple SUM/COUNT A; business KPIs H (or imported from BI models: Autopilot reads Tableau/Power BI/Looker) |
| Measure / metric | default aggregation, allowed/not-allowed aggregation | QuickSight, Ossie, Genie measures | A+H (numeric default SUM; ids/rates flagged) |
| Measure / metric | additivity: non-additive dimensions (semi-additive) | Snowflake, QuickSight NonAdditive, AtScale | H (nobody infers this reliably; we can flag candidates such as balance/headcount snapshots) |
| Metric | filters embedded, unit/format, favourable direction | Tableau Pulse, Ossie extended_metadata, Genie | H |
| Filter (named condition) | name, expr, synonyms | Snowflake, Genie, QuickSight | A+H (mine frequent WHERE clauses from query history, as Snowflake suggestions do) |
| Relationship | from/to, columns | Snowflake, Ossie, Genie, Google, Wren | A (FK constraints, name/type match, query-log joins; the 2505.19988 paper found ~25% of joins used were undocumented) |
| Relationship | cardinality, join path choice when several | Ossie, Snowflake (using_relationships) | A (from key uniqueness) + H for ambiguous paths |
| Verified query | question, sql, verified_by, verified_at | Snowflake, Genie, Fabric (up to 100 per source), Google golden queries, QuickSight, Bedrock curated, Wren queries.yml | candidates A (query history, LLM-written questions via SQL-to-text); approval H (the "verified" status is always human) |
| Instruction / business rule | text, scope (global/table/metric) | Snowflake custom_instructions, Genie text, Fabric, Google system_instruction, Quick custom instructions, Cube ai_context | H (all docs say few, focused) |
| Glossary term | term, description, mapped fields, synonyms | Google, DataHub, Knowledge Catalog | H or imported from an existing glossary |
| Benchmark question | question, expected SQL/result | Genie benchmarks, Snowflake evaluations, Uber | A+H (promote verified queries) |
| Document chunk | text, source_id, title, heading path, page, section, doc type, date, ACL, language | Vertex, Azure, RAGFlow, Haystack, LlamaIndex | A (parse and chunk); ACL from source; "contextual prefix" A |
| Document chunk | linked_terms (glossary/metric names) | DataHub document search, Knowledge Catalog | A+H |

### 3.3 What every product leaves to humans (confirmed across sources)
1. Definition of business KPIs and their filters (unless imported from an existing BI model).
2. Additivity / semi-additive rules.
3. Approval of verified queries (the "trusted" stamp).
4. Free-text rules and source routing ("authoritative table", fiscal calendar).
5. Final check of AI-generated descriptions and synonyms (BigQuery, Snowflake, Genie, ThoughtSpot all document a review step; ThoughtSpot warns regeneration overwrites manual edits).
6. Security scope: which tables/columns are in scope.

---------------------------------------------------------------------
## 4. Consensus answers

### 4.1 Preparation pipeline (stages)
1. Scope: pick one business domain; 5-10 tables first (Snowflake docs), 5 or fewer per Genie space (Databricks), up to 5 sources in a Fabric agent.
2. Harvest: read schema, keys, constraints, comments from the database/catalog.
3. Profile: per column distinct counts, null rate, top-k values, min/max, patterns (paper 2505.19988 shows profiling alone reached first place on BIRD with GPT-4o, and beat the benchmark's own hand metadata).
4. Mine query history/logs: join paths, frequent filters, frequent metric expressions, table co-usage (Snowflake Autopilot/suggestions, Google Knowledge Catalog, Pinterest, 2608.22830, 2505.19988).
5. Draft with an LLM: table/column descriptions, grain, candidate synonyms, candidate verified questions (Autopilot, BigQuery data insights, Genie "AI-generated descriptions").
6. Human curation: approve descriptions, define KPIs/additivity, write rules, approve verified queries.
7. Build value index: sample values for small domains, searchable index for large ones.
8. Evaluate: benchmark question set; scoreboard (Snowflake: start with ~10 questions, weekly review; Genie benchmarks; Uber golden-SQL evaluation).
9. Operate: log unanswered/negative questions, feed them back as suggestions (QuickSight user activity tab, Snowflake usage-based suggestions, NVIDIA "Learn").

### 4.2 Live query vs local copy
All structured products generate SQL (or DAX/KQL) and run it live against the source using the asking user's permissions; none copies the tables into a vector store. Only metadata and small value lists are cached (Genie stores entity-matching values in the workspace bucket; Cortex Search indexes column values as a separate service; Pinterest indexes table/query summaries). Cube and AtScale additionally keep aggregates for speed. Engines are read-only (Fabric explicitly), with row limits and query validation (Wren, Snowflake compiler loop).

### 4.3 Full context vs retrieval at question time
- Small models: put the whole semantic model in the prompt. Evidence: the 4 KB markdown semantic document study (2604.25149) was simply included; Genie/Snowflake guidance caps tables at about 5-10 for this reason; Anthropic suggests skipping RAG entirely for knowledge under about 200k tokens (documents) [E].
- Medium: prune. Snowflake documents a ~100k-token ceiling per semantic view before pruning and recommends splitting by use case (50+ views are used in production but fewer is better); Uber uses workspaces plus a column-prune agent; Genie caps at 50 objects (hard) and 200 knowledge snippets.
- Large: two-step retrieval. Retrieve tables first (vector index of LLM-written table summaries + past query summaries, then LLM re-rank; Pinterest reports table-search hit rate rising from about 40% to about 90% as documentation weight rises, and first-shot acceptance rising from about 20% to over 40%), then retrieve columns/values/examples for the chosen tables (LlamaIndex top-3 tables then top-2 rows; Snowflake retrieves similar verified queries + literal search).
- Always retrieve, never inline: verified queries (nearest examples), value lookups for high-cardinality columns.
- Practical thresholds seen: sample values for columns with up to about 10 distinct values, search service above that (Snowflake); entity matching 1,024 values per column (Genie); 30-50 golden queries (Google); up to 100 examples per source (Fabric); per-column AI context 400 characters (ThoughtSpot) and 2,000 characters (Cube); column description 500 characters (QuickSight).

### 4.4 Refresh approach
- Structure (schema, keys): re-harvest on schedule or on change event; diff against the model and surface a review item rather than overwrite (ThoughtSpot regeneration overwrites manual edits, which is the pitfall to avoid).
- Values: manual or scheduled re-index ("Refresh prompt matching" in Genie; Cortex Search service refresh).
- Verified queries: re-run on a schedule against the current schema; flag broken ones (Fabric docs: check each example still matches the schema; Snowflake evaluations).
- Suggestions loop: periodically mine query history and usage for new frequent filters/metrics/questions, human accepts (Snowflake caps at 10 per batch).
- Documents: hash per document; unchanged skip, changed re-chunk and upsert (LlamaIndex docstore dedup by doc_id + hash [D]); Vertex/Azure indexers do change tracking [S for details].

### 4.5 Evidence on what matters most
- Descriptions are "the most important factor" (Snowflake best practices [D]).
- Semantic document: +17 to +23 accuracy points across three frontier models, model choice mattered less (2604.25149 [P]).
- Prose content in a YAML data contract dominates; scaffolding without content adds little; precomputed views are a ceiling to use only where the agent fails (2609.22259 [P], abstract only).
- Profiling metadata beat benchmark-supplied metadata: 61.2 vs 59.6 no hints (2505.19988 [P]); fused was best (63.2).
- Historical-query-derived artifacts gave 12-25% AST similarity gains vs 3-12% from retrieval tuning on a retailer's production queries; mixed on BEAVER (2608.22830 [P]).
- BEAVER: best agentic framework ~10.8%; with oracle subtask hints 30.1% (2409.02038 [P]); enterprise accuracy is far below public benchmarks.
- Governed compile-from-semantic-model approach: 97.4% vs 55.3% on an insurance benchmark, 38 questions only (2608.16663 [P], small sample, author notes baseline lacks the semantic artifacts).
- Snowflake internal: Cortex Analyst with a semantic model 78% vs 57% vanilla on BIRD-based tests; vendor-reported (E).

### 4.6 Document side (consensus)
1. Parse with layout awareness (headings, tables, lists) rather than plain text (Vertex layout parser; RAGFlow templates per document type; Azure Content Understanding).
2. Chunk about 500 tokens with 10-25% overlap (Azure start point 512 tokens/25%; Vertex default 500 tokens, range 100-500; Haystack split by sentence/word with overlap); keep ancestor headings (Vertex `includeAncestorHeadings`).
3. Add a short LLM-written context to each chunk before indexing (Anthropic contextual retrieval: failure rate 5.7% to 2.9%, to 1.9% with reranking [E]).
4. Metadata per chunk: source, title, section path, page, date, doc type, access control.
5. Hybrid index: keyword (BM25) + vector, fused, then rerank (Anthropic: ~150 candidates reranked to top 20; RAGFlow: full-text + vector, similarity threshold 0.2, vector weight 0.3 [D]).
6. Incremental refresh by content hash.
7. Return neighbouring chunks (Vertex up to 5 before/after).

---------------------------------------------------------------------
## 5. Recommended reuse: format to adopt

**Primary recommendation: use the Apache Ossie (Open Semantic Interchange) core spec as our internal/exchange format, with a thin sidecar extension for the fields it lacks.**

Reasons:
1. Licence Apache-2.0, vendor-neutral, now an Apache Incubator project (accepted 10 Jul 2026) with Snowflake, dbt and others participating; dbt v1.12 documentation already lists Ossie documents as an alternative way to define semantic models [D].
2. Structure matches the consensus: datasets, fields, metrics, relationships with cardinality, ai_context (instructions, synonyms, examples), default aggregation, default time granularity, hidden, group labels, multi-dialect SQL expressions.
3. It is JSON/YAML with a JSON schema (`osi-schema.json`), so validators and converters are easy.

Honest caveats (verified in spec.md):
- Version 0.3.0.dev0 is a draft, "schema may change"; the Apache page itself says incubation does not imply stability. Pin a version.
- It has no dedicated sample_values, is_enum, verified queries, non-additive/semi-additive rule, grain statement, glossary, or document objects.
- The earlier GitHub repo (open-semantic-interchange/OSI / apache/ossie-temp) is archived; the current repo is apache/ossie.

So our file = Ossie document (unchanged core) + sidecar files:
- `values.yaml` or `nonportable_extensions` entries: sample_values, is_enum, value-index pointer.
- `additivity` in extensions: non_additive_dimensions per metric (copy Snowflake's shape: dimension, sort_direction, null_order).
- `verified_queries.yaml`: name, question, sql, verified_by, verified_at, source (history/LLM/human), last_validated_at (copy Snowflake fields).
- `rules.md` / instructions with scope (copy Wren instructions.md + Snowflake module_custom_instructions idea).
- `glossary.yaml` (term, description, synonyms, mapped fields) copying Google's authored-context shape.
- Document chunk store separate (see 3.2).
Export adapters: to Snowflake semantic view YAML (richest target spec, fully documented), Genie/metric-view YAML, dbt, Bedrock generationContext, Google agent context. Snowflake YAML is the best reference for field completeness but is a vendor spec (no open licence stated on the docs page I read), so use it as the model to copy, not as the dependency.

Alternatives considered:
- Snowflake semantic view YAML: most complete today (sample_values, verified queries, non-additive, filters) but proprietary and Snowflake-centric.
- dbt/MetricFlow: strong metrics and time-spine semantics but no sample values, synonyms or verified queries; v1.12 changed the spec (measures replaced by simple metrics).
- Wren MDL (Apache-2.0 core in current README): good git-friendly files (instructions.md, queries.yml) and a query engine, but a product-shaped format, not an interchange standard.
- AtScale SML: open YAML, strong on semi-additive and hierarchies, licence not confirmed.
- Cube: good for runtime semantic layer, weak on AI-specific fields (ai_context 2,000 chars only).

---------------------------------------------------------------------
## 6. Sources

Verified from official docs [D]:
- Snowflake semantic view YAML spec: https://docs.snowflake.com/en/user-guide/views-semantic/semantic-view-yaml-spec
- Snowflake Cortex Analyst overview: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst
- Snowflake Semantic View Autopilot: https://docs.snowflake.com/en/user-guide/views-semantic/autopilot
- Snowflake suggestions (verified query suggestions): https://docs.snowflake.com/en/user-guide/views-semantic/verified-query-suggestions
- Snowflake modeling best practices: https://docs.snowflake.com/en/user-guide/views-semantic/best-practices-modeling
- Snowflake Cortex Search integration for literals: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/cortex-analyst-search-integration
- Databricks Genie best practices: https://docs.databricks.com/aws/en/genie/best-practices
- Databricks Genie knowledge store: https://docs.databricks.com/aws/genie/knowledge-store
- Databricks Genie sample values/prompt matching: https://docs.databricks.com/aws/genie/sample-values
- Databricks metric views: https://docs.databricks.com/aws/en/metric-views/ and https://docs.databricks.com/aws/en/metric-views/data-modeling/syntax
- Fabric data agent best practices: https://learn.microsoft.com/fabric/data-science/data-agent-configuration-best-practices
- Fabric data agent concept/limits: https://learn.microsoft.com/fabric/data-science/concept-data-agent
- Fabric data agent semantic model/Prep for AI: https://learn.microsoft.com/fabric/data-science/data-agent-semantic-model
- Power BI prep data for AI: https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai
- Google Conversational Analytics authored context (Looker): https://docs.cloud.google.com/gemini/docs/conversational-analytics-api/data-agent-authored-context-looker
- Google authored context (BigQuery): https://docs.cloud.google.com/gemini/docs/conversational-analytics-api/data-agent-authored-context-bq
- BigQuery data insights: https://docs.cloud.google.com/bigquery/docs/data-insights
- Google Knowledge Catalog AI overview: https://docs.cloud.google.com/dataplex/docs/ai-overview
- AWS QuickSight TopicColumn API: https://docs.aws.amazon.com/quicksight/latest/APIReference/API_TopicColumn.html
- AWS Bedrock structured KB creation: https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-structured-create.html
- AWS Bedrock GenerateQuery: https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-generate-query.html
- ThoughtSpot AI Context: https://docs.thoughtspot.com/cloud/latest/spotter-ai-context
- Tableau Pulse metrics: https://help.tableau.com/current/online/en-us/pulse_create_metrics.htm
- dbt semantic models: https://docs.getdbt.com/docs/build/semantic-models
- Cube AI context: https://docs.cube.dev/docs/data-modeling/ai-context
- Apache Ossie site: https://ossie.apache.org/ ; spec read from https://github.com/apache/ossie (core-spec/spec.md)
- DataHub Agent Context Kit: https://docs.datahub.com/docs/dev-guides/agent-context/agent-context
- Vertex AI Search parse/chunk: https://docs.cloud.google.com/generative-ai-app-builder/docs/parse-chunk-documents
- Azure AI Search chunking: https://learn.microsoft.com/azure/search/vector-search-how-to-chunk-documents
- LlamaIndex ingestion pipeline: https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/
- LlamaIndex advanced text-to-SQL workflow: https://developers.llamaindex.ai/python/examples/workflow/advanced_text_to_sql/
- Haystack DocumentSplitter: https://docs.haystack.deepset.ai/docs/documentsplitter
- RAGFlow knowledge base config: https://ragflow.io/docs/dev/configure_knowledge_base
- Wren AI README: https://raw.githubusercontent.com/Canner/WrenAI/main/README.md
- AtScale SML glossary: https://www.atscale.com/glossary/semantic-modeling-language/
- Vanna repo (licence only): https://github.com/vanna-ai/vanna ; Dataherald: https://github.com/Dataherald/dataherald ; DB-GPT: https://github.com/eosphoros-ai/DB-GPT

Engineering blogs [E]:
- Snowflake Cortex Analyst behind the scenes: https://snowflake.com/en/engineering-blog/snowflake-cortex-analyst-behind-the-scenes
- Snowflake agentic semantic model improvement: https://www.snowflake.com/en/blog/engineering/agentic-semantic-model-text-to-sql/
- Databricks Genie best practices blog: https://databricks.com/blog/data-dialogue-best-practices-guide-building-high-performing-genie-spaces
- Pinterest text-to-SQL: https://medium.com/pinterest-engineering/how-we-built-text-to-sql-at-pinterest-30bad30dabff
- Uber QueryGPT: https://www.uber.com/blog/query-gpt
- Anthropic contextual retrieval: https://www.anthropic.com/news/contextual-retrieval
- AWS BI blog on topic curation: https://aws.amazon.com/blogs/business-intelligence/curate-topics-in-amazon-q-in-quicksight-to-derive-maximum-value-and-improve-user-experience
- AWS ML blog on semantic datasets: https://aws.amazon.com/blogs/machine-learning/enrich-your-datasets-with-business-context-migrating-from-legacy-topics-to-semantic-datasets-in-amazon-quick/
- NVIDIA Auto Ontology (trade-press summary, not NVIDIA page): https://www.marktechpost.com/2026/11/01/nvidia-auto-ontology-open-source-semantic-layer-ai-agents/ (repo claimed: github.com/NVIDIA/auto-ontology)

Papers [P] (abstract or text read; numbers are as the authors report):
- Automatic Metadata Extraction for Text-to-SQL, arXiv 2505.19988: https://arxiv.org/abs/2505.19988
- Semantic Layers for Reliable LLM-Powered Data Analytics, arXiv 2604.25149: https://arxiv.org/abs/2604.25149
- BEAVER enterprise benchmark, arXiv 2409.02038: https://arxiv.org/abs/2409.02038
- Which Part of the Context Layer Does the Work, arXiv 2609.22259 (abstract only): https://arxiv.org/abs/2609.22259
- Beyond the Harness, arXiv 2608.22830: https://arxiv.org/abs/2608.22830
- Bounded Semantic Planning, arXiv 2608.16663: https://arxiv.org/abs/2608.16663
- Spider 2.0, arXiv 2411.07763: listing only [S]; not analysed.

Not verified / gaps (do not rely on): LookML synonym/description fields; ThoughtSpot synonyms and reference-question details; Tableau Semantics; Vanna training data types (stated from general knowledge); Dataherald and DB-GPT knowledge formats; OpenMetadata; Cube/dbt licences; Azure/Vertex incremental refresh specifics; how Genie delivers context to the LLM (not documented); QuickSight semantic type value list; legacy WrenAI AGPL status.
