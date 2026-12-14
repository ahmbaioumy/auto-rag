# Knowledge layer specification (v5.3): the proven structure, automated

Date: 12 Dec 2026. Status: **design decision by the lead architect**. The owner delegated all technical choices (12 Dec 2026).

**Precedence:** `CLAUDE.md` > `OWNER_DECISIONS.md` > this file (for everything about the knowledge layer) > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md` > other specs > history files.

This file defines **what the knowledge layer is, how it is prepared and how the model uses it**. It is the core of the product. Every choice copies a structure already used by production products. The one new thing is that we **automate the steps those products leave to people**.

Evidence: `docs/research/PROVEN_KNOWLEDGE_LAYER_PATTERNS.md`. It studied Snowflake Cortex Analyst, Databricks Genie, Microsoft Fabric/Power BI Copilot, Google Looker/Gemini, Amazon QuickSight Q and Bedrock, ThoughtSpot, dbt, Cube, Apache Ossie, WrenAI, NVIDIA Auto Ontology, Vanna, LlamaIndex, Azure AI Search and Vertex AI Search. Supporting sources: `docs/research/RESEARCH_KNOWLEDGE_BASE.md` and `docs/research/OPEN_SOURCE_LANDSCAPE.md`.

Everything here runs **100% locally** (CLAUDE.md rule 1). We copy the **structure** of cloud products; we never use or contact them.

## 0. In plain English

The goal is to make chatting with your database feel like chatting with Claude about an uploaded PDF, but with a local model. To get there, the system prepares a small "guidebook" about your data, the same kind of guidebook every major product uses. The guidebook says:

- what each table and column means;
- how tables connect;
- how each KPI is calculated;
- which numbers must never be added up;
- what values exist (so "Prestige" is found);
- example questions with their correct queries;
- your documents, cut into searchable pieces.

The big products ask people to write much of this guidebook by hand. **Ours writes it by itself, checks it against the data, and keeps it up to date every night.** When someone asks a question, the local model reads the relevant pages of the guidebook. It then asks the database for the exact number, live. It never copies your data, and it never guesses numbers.

## 0b. Step zero: the business profile and industry knowledge come first (owner decision D12)

Before the system reads a single database table, it learns the **business it is serving**.

1. **Business profile (setup screen, part of configuration under D1):**
   - the admin picks the industry from a list: the installed industry files, plus "Other";
   - the admin writes a short summary in plain words, for example: "Supermarket chain, 40 stores, we track sales, stock, waste and staff hours; main KPIs are sales per store, basket size, stock-outs".

   The profile is short, required, and stored in `knowledge.business_profile`.
2. **Load the industry file** (domain pack) if one matches. **The industry the admin picked selects `knowledge.active_domain_pack`** when a matching pack is installed (decision D23); with "Other", or when no installed pack matches, the pack stays empty and step 3 drafts the file. A setting of `none` forces no pack (tests and the comparison arm of spike mark K). For contact centers this is `domain/packs/contact_center_wfm/definitions.yaml` (target: about 80% of the field's KPIs, formulas, data fields and terms; WFM deepest). Its definitions become **candidate** knowledge before the database is read. During the build they:
   - help recognise columns (for example, "this column behaves like offered calls");
   - supply named KPI formulas;
   - supply validation rules (offered = answered + abandoned);
   - supply additivity hints;
   - supply glossary terms.
3. **"What I know about your business"** (local-model knowledge probe, `knowledge.model_knowledge_probe`):
   - the local model is asked, in a fixed structured format, what it knows about this industry and summary: main entities, typical tables, KPIs with formulas, common terms;
   - it answers twice (different prompt and seed), and only items given consistently are kept;
   - the result is shown to the admin as a readable list with a coverage note, such as "I recognise 24 common KPIs for supermarkets; I am unsure about waste accounting". Reading it is optional; nothing waits for it;
   - for an industry with no file (the supermarket case), this probe produces a **model-drafted industry file** (`status: draft`, `trust: model_knowledge`, at most `knowledge.model_draft_max_kpis` KPIs);
   - for an industry with a file, the probe only adds what the file lacks, marked the same way.
4. **Then the database build starts** (L0 onwards, §4), now guided by the industry knowledge.

**Where it sits in the plan (D23):** steps 1 to 3 are the **first build stage of gate G2** (`SPIKE_v5_AUTO_BUILD.md` §7). In the spike's no-input runs the business profile is a fixed one per database written by the key agent: contact-center sets get industry `contact_center_wfm` plus a one-line summary; every non-CC database gets industry `Other` plus a one-line summary.

**Safety rules for industry knowledge** (challenge: a local model can sound sure and still be wrong; research principle 22 says confidence on local models is weak):

| Source | May do | May never do |
| --- | --- | --- |
| Installed industry file (reviewed pack) | Name items; supply KPI formulas as candidates; supply rules; act as a corroboration signal | Override view, report or query-history SQL or the authoritative documents; make an item "verified (proof)" by itself |
| Model-drafted knowledge | Suggest names, column-to-concept matches and candidate KPI formulas | Produce a number unless the formula is **confirmed by data evidence** (an identity or ratio check holds on the data), and even then the answer is labelled "definition from model knowledge". It never counts as corroboration for proof. |

**Definition source order** (updates §2 L2, highest first):

1. view, report or query-history SQL;
2. authoritative documents;
3. the installed industry file;
4. model-drafted knowledge that is confirmed by data;
5. generic templates.

Everything below level 2 is labelled.

**Learning industries over time:** after a good build, the admin can export the generic parts (never data or company values) as a draft industry file (`auto_build.allow_pack_draft_export`). The next supermarket then starts from a reviewed file instead of model knowledge alone.

## 1. Decisions (and the products they copy)

| # | Decision | Copied from (consensus) |
| --- | --- | --- |
| K1 | The knowledge layer is a **semantic layer**: a structured file set between the model and the raw tables. Raw table names alone are never the model's only context. | Every product studied |
| K2 | **Format:** our own **versioned internal model** (Pydantic, `knowledge.format_version`). Its field names and shapes follow the consensus: Ossie core for datasets, fields, metrics and relationships, and Snowflake, Wren and Google shapes for the rest. **Ossie is an export/import format, validated on every build**, not the internal schema (see §7, challenge C1). | Ossie / Open Semantic Interchange; sidecar shapes from Snowflake, Wren and Google |
| K3 | **Seven layers**, L0–L6 (§2) | Consensus schema |
| K4 | **Live query, no data copy.** The model plans a query and the engine runs it read-only on the source, with the user's role filters. Only metadata, small value lists and samples are stored locally. | Snowflake, Genie, Fabric, Google, QuickSight, Bedrock |
| K5 | **Size-adaptive delivery.** A small layer goes whole into the prompt; a larger one uses two-step retrieval (tables first, then fields). Verified queries and large value lists are **always retrieved**, never pasted in. | Snowflake (5–10 tables, under 100k tokens), Genie (≤ 5 tables recommended), Pinterest (table-first retrieval), LlamaIndex |
| K6 | **Verified queries** (question + correct query) are the main trust device and are reused as few-shot examples | Snowflake, Genie, Fabric, Google (30–50 golden queries), Vanna |
| K7 | **Documents:** layout-aware parsing; about 512-token chunks with 10–25% overlap and the heading path; a short **context prefix per chunk**; hybrid keyword + vector search, then rerank; refresh by content hash | Azure AI Search, Vertex AI Search, Anthropic contextual retrieval, LlamaIndex |
| K8 | **Refresh never overwrites a person's edit.** Re-harvest, compare, update only what the machine owns, re-run verified queries after a schema change. | Lesson from ThoughtSpot (regeneration overwrote edits); Snowflake and Genie refresh patterns |
| K10 | **Industry knowledge first:** a business profile, the installed industry file and a local-model knowledge probe run before the database is read (§0b) | Packaged domain content: Snowflake/Genie "instructions" and Fabric "AI instructions", which humans write by hand; ours are pre-built or model-drafted and checked against data |
| K9 | **One chat for everything.** The router decides whether a question needs the database, documents, a file the user attached, or a mix, and answers in one reply with sources. | Fabric data agents (multiple sources), Bedrock knowledge bases |

## 2. The seven layers and their fields

Each field is marked by who fills it in the products studied: **A** = automatic, **A+H** = drafted automatically then approved by people, **H** = people only. The last column says **how our system fills it with no human step**. All "how" methods are defined in `AUTO_RAG_ARCHITECTURE_v5.md` §3.

### L0 Physical metadata (catalog)
| Field | Products | Ours |
| --- | --- | --- |
| Tables, views, columns, types, declared keys, row counts | A | Catalog reader (SQLAlchemy) |
| View and stored-procedure definitions | A | Read as text (read-only) |
| Query history (joins, filters, formulas used) | A | Query Store or plan cache, read-only (`auto_build.query_history_enabled`) |

### L1 Logical model
| Object / field | Products | Ours (automatic) |
| --- | --- | --- |
| Logical table: name, source | A | From L0 |
| Description | A+H | LLM draft from names, samples and neighbours. Labelled "generated" until corroborated by a document, view comment or query history. |
| Primary / unique keys | A | Uniqueness tests in SQL |
| **Grain statement** ("one row = one queue per half-hour") | A+H | Smallest unique set of time + id columns (§3.3), rendered in words; proven or labelled |
| Column: name, expression, data type | A | From L0 |
| Column role (dimension / time dimension / fact / id / sensitive) | A+H | Profile patterns + LLM type annotation; sensitivity profiling finds two classes (D26): **secrets** (password hashes, salts, national or government ids, card-like numbers) are never indexed, sent to the model or shown; **contact data** (phone, email, customer references) is never put in the value index or sent to the model as context, but may appear in query results for authorised users while masking is off (D6) |
| Time dimension: granularity | A | Spacing of values |
| Default reporting date per fact table | **H** | The time column used in query history and views; else the only or most complete time column; labelled if ambiguous |
| Hidden flag | A+H | Sensitive, technical (ids, hashes, load timestamps) and constant columns are hidden automatically |

### L2 Semantic definitions
| Object / field | Products | Ours (automatic) |
| --- | --- | --- |
| Relationship: from/to columns | A | Declared keys + research join pipeline (inclusion, filters, global graph) |
| Cardinality | A | Measured in SQL |
| Choice between several join paths | **H** | Query-history frequency, then shortest path through proven keys; ties go to the exception list, and both paths are labelled |
| Simple metric (SUM/COUNT of a measure) | A | Templates over measures with **proven additivity** only |
| **Business KPI** (formula + filters, unit, favourable direction) | **H** | In order: view / report / query-history SQL → authoritative document → pack (if any) → generic template (rates from identities, ratios). Anything below an authoritative source is **labelled**, and the alternative value is shown when it differs. |
| Default / allowed aggregation | A+H | Additivity rules (§3.4): "do not sum" unless proven |
| **Additivity / non-additive dimensions** (Snowflake shape) | **H** | Data rules: sum identities, flow identities, stock levels (close(t) = open(t+1)), stored ratios, averages. The default is non-additive. This is the product's main differentiator. |
| Named filters | A+H | Mined from query history and views |

### L3 Value layer
| Field | Products | Ours |
| --- | --- | --- |
| Sample values / is_enum (≤ about 10 values inline) | A | Profile; inline when distinct ≤ `retrieval.inline_values_max` |
| Value search index (larger lists, with role scope) | A | Value index; size limit `auto_build.value_index_max_distinct` |
| Synonyms | A+H (Snowflake warns that auto-generated synonyms often hurt) | **Only from evidence** (decision D15): code ↔ name pairs in dimension tables, document glossaries, query-history aliases, column comments and the glossary of a reviewed (installed) industry file. Model-invented synonyms are not stored, and a model-drafted industry file (§0b) contributes none. |

### L4 Proof layer (verified queries and tests)
| Field | Products | Ours (automatic) |
| --- | --- | --- |
| Verified query: name, question, sql, verified_by, verified_at, last_validated_at (Snowflake shape) | A candidates, **H approval** | Candidates come from query history and the consistency check. **Auto-verified** only when the result is reproduced by an independent path (two-path agreement across different source tables) or matches a view or report; `verified_by: system-proof`. Others stay `candidate`. An admin can mark any as `verified_by: admin`. |
| Benchmark questions | A+H | Auto-verified queries + closed-period regression cases (§3.7) |
| Trust level + evidence per item | (ours) | Verified (proof) / accepted (calibrated) / inferred / low / conflicting / unknown |

### L5 Rules and glossary
| Field | Products | Ours |
| --- | --- | --- |
| Business rules / instructions (Wren `instructions.md` style) | **H** | Extracted from the **authoritative document folder** only. Documents elsewhere only corroborate or flag conflicts (S20). |
| Glossary terms (Google glossary shape) | **H** | From documents and dimension tables (names, codes, descriptions) |
| Security scope (which tables, columns and members each role sees) | **H** | **Setup configuration** (owner decision D1: the one required human input). Users are local app users by default (D13); with the optional `sql_table` login method the users table is never read by the build. |

### L6 Documents
| Field | Products | Ours |
| --- | --- | --- |
| Chunk text, source, title, heading path, page, date, doc type, access scope | A | Parser + folder scope map (`documents.folder_scopes`) |
| Context prefix per chunk | A | Local model writes one or two sentences placing the chunk in its document (`retrieval.contextual_prefix`) |
| Links from chunks to glossary terms | A+H | Exact and normalised term matches only |

**Every "H" field in the products is filled automatically from evidence or labelled as an assumption. None is left empty or blocks chat.** This is how "plug and play" works without lowering correctness: the system shows what it assumed, and it proves what it can.

## 3. On-disk layout (per knowledge version)

```
knowledge/<company>/v<NNN>/
  semantic_model.yaml        internal model, Ossie-shaped: datasets (L1), fields, metrics, relationships (L2)
  ext/values.yaml            L3 sample values, is_enum, value-index pointers, evidence synonyms
  ext/additivity.yaml        L2 additivity per measure (Snowflake non_additive_dimensions shape) + proof
  ext/grain.yaml             L1 grain statements + proof
  ext/trust.yaml             trust level, confidence, evidence and history for every item
  verified_queries.yaml      L4 (Snowflake shape + verified_by: system-proof | admin | candidate)
  rules.md                   L5 rules extracted from authoritative documents (with source links)
  glossary.yaml              L5 terms (Google glossary shape)
  index/                     keyword (SQLite FTS5) + vector (LanceDB, pinned; ADR-003) index: cards, values, verified queries, chunks
  build_report.json          coverage, proven/accepted/labelled shares, exceptions, LLM calls used
  manifest.json              versions, hashes of every file, source fingerprints, config hash
```

- **Machine-owned vs admin-owned:** every item records `owner: system | admin`. A refresh may change only system-owned items. An admin edit is never overwritten (K8); if the data later contradicts it, a conflict is raised.
- **Export adapters**: an Ossie export, validated against the pinned Ossie schema, is produced on every build. Snowflake semantic view YAML and dbt semantic models come later, for portability. These are export files only, never connections.

## 4. Preparation pipeline (consensus order, fully automatic)

| # | Consensus stage (products) | Our automatic version |
| --- | --- | --- |
| 0 | (none: people bring domain knowledge in their heads) | **Business profile → industry file → model knowledge probe** (§0b) |
| 1 | Scope a domain (5–10 tables to start) | All readable tables, minus excluded tables and secret columns (contact columns stay for query results but are never indexed or sent to the model, D26), and the login users table (when `auth.method` is `sql_table`). Large estates are grouped automatically into **subject areas** by the join graph. Each area becomes one retrieval unit. |
| 2 | Harvest schema, keys, constraints | L0 catalog reader |
| 3 | Profile columns (profiling alone topped BIRD) | Profile pushed down to SQL; sketches; sensitivity; samples |
| 4 | Mine query history | Joins, filters, metric formulas, frequent questions |
| 5 | LLM drafts descriptions, synonyms, Q→SQL | LLM drafts descriptions and question wording only; synonyms only from evidence (L3); SQL comes from the planner |
| 6 | **Human curation** | **Replaced by** data verification (proof / calibrated), source ranking for definitions, labels on anything unproven, and an optional ranked exception list |
| 7 | Build the value index | L3 |
| 8 | Evaluate on a benchmark | Auto-verified queries + regression cases; publish gate |
| 9 | Operate with a feedback loop | Nightly refresh (K8); unanswered or refused questions are logged for the admin; ratings are an admin signal only (D7) |

## 5. At question time (how the local model uses it)

1. **Route:** does the question need the database, documents, the user's attached file, or a mix?
2. **Assemble context:**
   - If the subject area's layer fits in `retrieval.full_context_max_tokens`, include it whole (L1, L2, rules and inline values).
   - Otherwise: retrieve tables first, then fields, metrics and rules.
   - Always: retrieve the top verified queries as examples, look up mentioned values in the value index, and retrieve document chunks when the route includes documents.
3. **Plan:** the model writes the typed query (free reasoning, then the constrained format).
4. **Compile and run live:** planner → SQLGlot → read-only execution with role filters.
5. **Answer:**
   - **Numbers:** from results only, with a "How I got this" panel showing the definition, filters, freshness, labels and alternative value.
   - **Document facts:** with citations.
   - **Attached file:** answered from that file and not stored.

**Like chatting with an uploaded PDF:** a file the user attaches in chat is parsed and indexed in memory for that conversation only (L6 rules, no storage, `uploads.keep_user_uploads: false`). It is used alongside the knowledge layer, exactly like the PDF experience the owner described, but with a local model.

## 6. What this changes in the other specs

- `AUTO_RAG_ARCHITECTURE_v5.md`: §3 stages map one-to-one to §4 here; §6 chunking uses K7 values; trust and labels unchanged.
- **New config keys:** `retrieval.inline_values_max`, `retrieval.contextual_prefix`, `knowledge.format_version`, `knowledge.subject_area_max_tables`. Overlap default raised to 96 tokens (about 19% of 512).
- Proof gate **G2** adds: the layer files in §3 exist and validate against the pinned Ossie schema plus our sidecar schemas. Every "H" field in §2 is filled or labelled. No admin edit is overwritten in G3 refresh scenarios.

## 7. Challenges to the research (what we did not accept as-is)

The research report was challenged before adoption (owner instruction: always challenge the feedback).

| # | Research claim or recommendation | Challenge | Decision |
| --- | --- | --- | --- |
| C1 | Adopt Apache Ossie as the internal and exchange format | Ossie is a **draft** (0.3.0.dev0), and its earlier repository was archived. Making a draft our internal schema ties the core of the product to someone else's changes. | Internal model is ours and versioned. Ossie is an export, validated per build (K2). |
| C2 | Put the whole layer in the prompt up to about 100k tokens (Snowflake); skip retrieval under about 200k tokens (Anthropic) | Those limits are for **frontier cloud models** with large reliable context. Local 7–32B models run at 16k context by default and lose accuracy and speed on long prompts. | Threshold `retrieval.full_context_max_tokens` = 8,000 by default. The bake-off measures the best value per model. |
| C3 | Humans must approve KPI definitions, additivity and verified queries (every product) | This is the consensus because no product has solved it automatically. Research confirms there is no published automatic method. Copying the human step would break plug and play; skipping it silently would break correctness. | Automate with proof where data allows. Otherwise use source ranking (views, query history, authoritative documents) and **labels** with the alternative value. Accuracy claims rest on the held-out gates, not on vendor practice. |
| C4 | Vendor accuracy figures (Snowflake 78% vs 57%; 97.4% vs 55.3% on 38 questions) | Vendor-reported or tiny samples; the baselines lacked the semantic artifacts | Used as **direction**, never as targets. Our targets come from our own gates (M1, M10, A1-A3). |
| C5 | An LLM-written context prefix for every document chunk (failure rate 5.7% → 2.9%) | Reported with a frontier model. On a local model it costs one call per chunk, which could be thousands of calls per build. | Kept, but switchable (`retrieval.contextual_prefix`) and counted in `auto_build.llm_call_budget_per_build`. The G4 measurement decides the default. |
| C6 | "Scope 5–10 tables first" | That is advice to humans curating by hand; our build is automatic | Automatic **subject areas** from the join graph, at most `knowledge.subject_area_max_tables` each, used as retrieval units |
| C7 | Auto-generated synonyms | Snowflake warns that they hurt accuracy. We agree. | Synonyms only from evidence (§2 L3) |
| C8 | Some details came from secondary sources (NVIDIA Auto Ontology via trade press; Genie context delivery undocumented; Vanna from memory) | Not verified on primary sources | No design decision rests on these alone |
# v6 review overlay

Preserve this v5.3 specification as historical context. For current scope use `V6_REQUIREMENTS_TRACEABILITY.md`, `V6_ARCHITECTURE_AND_RESEARCH.md` and proposed ADR-004. Q26a requires a company-specific knowledge layer independent of user-supplied interchangeable models and existing source databases/files. Q26b requires live freshness proof for “latest” answers and explicit source/ACL versions; stale latest-cache results fail closed. Generated unknown-industry content remains an unverified draft. This spec documents a plan, not code in this archive.

---

