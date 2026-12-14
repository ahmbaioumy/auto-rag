# Auto-RAG Builder: architecture v5

Status: **proposed v5.2 design, 11 Dec 2026.** It builds on v5.1 (gatekeeper conditions V1–V10) and adds three things:

- the published-research trust source (`docs/research/RESEARCH_KNOWLEDGE_BASE.md`, 90 verified papers);
- the open-source reuse plan (`docs/research/OPEN_SOURCE_LANDSCAPE.md`, ADR-003);
- the Sonnet audit v6 fixes (`docs/audit/v6_sonnet/`).

**Precedence:** `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` (for the knowledge layer) > this file > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md` > other specs > history files (see `OWNER_DECISIONS.md`). **v5.5/v5.6:** the architect decisions D13–D29 (`OWNER_DECISIONS.md`) are applied here.

See §13 for what changed and why. **v5.3:** the knowledge layer's structure, files and preparation pipeline are fixed in `docs/KNOWLEDGE_LAYER_SPEC.md` (the proven structure used by production products, automated); where the two differ, that file wins for the knowledge layer. Owner decisions: `docs/OWNER_DECISIONS.md`. It replaces the "interview-first" design of v3.2 and the "assisted data assistant" framing in the v5 audit. It keeps every owner rule. Items 1, 2, 3, 5 and 6 of §12 are approved by the lead architect under D10 (D22).

## 0. For the owner, in plain English

1. **What it is.** You point the product at any database (and any folder or internal website). It builds its own knowledge layer by itself, checks that knowledge against the data, and staff chat with it. No industry is built in. Contact centers are only the first test.
2. **Why it is RAG.** Every answer is built in two steps (for small knowledge layers the whole layer is given to the model; retrieval is used when it grows, §13 item 5):
   - The engine first **retrieves** the right knowledge: which tables, which columns, which formula, which past verified questions and which document passages apply.
   - The model then **generates** the query and the explanation from that knowledge.
   This is how the best systems answer questions on databases today. The research is in §11.
3. **Why it is automatic.** Setup is configuration only (D1, D27): business profile, connections, roles, the model file and folders. After setup, building and every refresh need **no human step**, and no screen waits for an answer. What the system cannot learn from the data, it reads from your documents. If it is still unsure, it makes the most standard assumption, shows that assumption in the answer, and puts one short question in a list the admin can answer whenever they like.
4. **Why it works for any industry.** It learns from the data's behaviour, not from names. It finds keys, joins, totals that add up, flows (opening + in − out = closing), levels that must never be summed, and ratios. These rules are true in a call center, a bank, HR or retail. A first test on a database with cryptic names found 6 of 7 joins and all the sum and flow rules. It did not yet recognise measures such as averages and headcounts, which must never be summed, so v5.1 treats every measure as "do not sum" until the data proves otherwise (§3.4, §10). Business definitions such as the service-level formula are policy, not data. They come from existing views and reports, from your documents or from one admin answer, and until then the answer shows which definition it used.
5. **What stays safe.** Numbers always come from the data, never from the model's memory. A number is shown without a label only when its knowledge is proven by deterministic checks. Anything less carries a label made by code, and when the other likely definition gives a different number, both are shown.
6. **The one setup step that blocks chat is security:** who may see what (it is configuration). Until roles are set, only admin accounts can chat.

---

## 1. Requirements this design must meet (owner's words → design rule)

| Owner requirement | Design rule | Where |
| --- | --- | --- |
| "auto RAG builder" | The build pipeline runs end to end with zero human input and produces a working, versioned knowledge layer | §3 |
| "plug and play" | Connect → automatic build → chat. One wizard: connection, tables (default: all readable), Build. | §3, §8 |
| "any industry" | No industry words or rules in the core. Industry packs are optional accelerators, and the system can draft a pack from a finished build. | §5 |
| "RAG not data assistant" | One retrieval layer serves all sources: data knowledge cards, verified examples, value index and document chunks. Every answer is retrieval-grounded. | §4, §6 |
| "auto not assisted" | Humans improve the knowledge; they never unblock it. The exception list is optional and ranked by impact. | §3.7 |
| 100% local, config-first, read-only, non-technical admin | Unchanged from v3.2 | CLAUDE.md |

## 2. The system in one picture

![Auto-RAG v5](diagrams/auto_rag_v5.png)

The same flow as text:

```mermaid
flowchart LR
  subgraph SRC[Sources - read only]
    DB[(Any SQL database)]
    DOCS[Documents folder]
    WEB[Internal web apps - after G4]
  end
  subgraph BUILD[Auto-Builder - runs by itself]
    B0[Business profile + industry knowledge] --> B1[Discover] --> B2[Profile] --> B3[Infer structure] --> B4[Infer meaning]
    B4 --> B5[Synthesize metrics] --> B6[Verify with data] --> B7[Consistency check] --> B8[Index] --> B9[Publish version]
  end
  subgraph KL[Knowledge layer - versioned]
    K1[Semantic model: entities, facts, grains, joins, measures, metrics]
    K2[Knowledge cards + value index]
    K3[Verified examples Q to query]
    K4[Document chunks + rules extracted]
    K5[Trust + evidence per item]
  end
  subgraph ASK[Answering - RAG at question time]
    A1[Understand + follow-up] --> A2[Retrieve knowledge] --> A3[Plan typed query] --> A4[Compile safe SQL]
    A4 --> A5[Execute read-only] --> A6[Verify] --> A7[Explain with certificate + citations]
  end
  SRC --> BUILD --> KL --> ASK
  ASK -- ratings and refused questions: admin signal only --> ADMIN[Admin review list]
  ADMIN -. admin edits, versioned .-> KL
  SRC -- nightly + Refresh now --> REFRESH[Change detection] --> BUILD
```

## 3. The Auto-Builder (the "auto" in auto-RAG)

Each stage is repeatable: the same input and config give the same output, because LLM decisions are cached by an input hash and models run at a fixed temperature. Each stage writes its evidence, so every item in the knowledge layer can answer "how do you know?".

### 3.1 Discover
- Read the catalog: tables, views, columns, types, declared keys, row counts.
- Read **view and stored-procedure definitions** as text (metadata only, read-only). Existing views and report SQL are the **first source of metric formulas** (service level, abandon rate and so on), ahead of documents and generic templates, because they record how the company already calculates.
- **Query history** (research principle 1; reuse plan): where the source exposes it read-only, mine the history for joins and metric formulas the company actually uses. On SQL Server this is Query Store or the plan cache, with VIEW DATABASE STATE permission and a config switch. The NVIDIA Auto Ontology design derives metrics this way.
- Optional: a folder of existing report SQL.

### 3.2 Profile
- Per column: null share, distinct count, min/max, top values, patterns (date, month, code, id, money, percent), text language (Arabic/English).
- Sampling limits come from config. Large tables are profiled on a time-bounded sample, and statistics are pushed down to the source as SQL (counts, distinct sketches) rather than loading whole tables.
- **Sensitivity profiling:** columns that look like password hashes or salts (fixed-length hex/base64), national ids, phone numbers, emails, card-like numbers or customer references (high-cardinality ids in a person table) are flagged. Flagged columns fall in two classes (D26; `auto_build.exclude_sensitive_columns`, locked on). **Secrets** (password hashes, salts, national or government ids, card-like numbers) are never put in the value index, knowledge cards or prompts, and never shown. **Contact data** (phone numbers, emails, customer references) is never put in the value index or cards and its values are never sent to the model as context; query results drawn by code may show it to authorised users while masking is off (`privacy.mask_customer_data`, D6). With the optional `sql_table` login method, the login users table (`auth.users_table`) is never read by the build; anything in `auto_build.excluded_tables` is never read either. With the default `local` login there is no users table in the source database (owner-delegated decision D13).
- **Sample and coverage check:** a fact table whose events cover only a small share of a related fact (for example 38 interaction rows against 1,192 offered calls) is marked a **sample**. It may describe examples, never totals.

### 3.3 Infer structure (statistics first, LLM to settle ties)
| Finds | How (generic, value-based) |
| --- | --- |
| Grain (what one row is) | Smallest unique set of time + id-like columns. Continuous measures are never accepted as keys ("accidental keys"). |
| Fact vs dimension vs event table | Has time + measures → fact; unique id + descriptive text → dimension; start/end times → event |
| Joins, with or without SQL keys | **Research-backed pipeline** (principles 6–9):
  1. Detect keys first (unique, non-null).
  2. Find candidates by name, type and MinHash containment (datasketch).
  3. Verify the inclusion exactly with an anti-join pushed down to SQL on the full table.
  4. Filter accidental inclusion: the referenced side must be unique; the key domain must be at least `auto_build.min_key_domain_size`; no consecutive-run integer keys; low out-of-range share; a chance-overlap significance test at `auto_build.chance_overlap_alpha`; one FK per column pair; no cycles.
  5. Optimise the join graph globally (Auto-BI style).
  6. The LLM adjudicates only among candidates that passed the data checks. |
| Shared dimensions between facts (drill-across) | Two facts whose columns map to the same dimension key, so they are joined only after each is aggregated to a common grain |
| Time grain and calendar | Spacing of time values (30 min, day, month); week start and fiscal calendar from config or documents |

### 3.4 Infer meaning
| Finds | How |
| --- | --- |
| Column role: id, category, time, measure, money, percent, duration, count, flag, free text | Profile patterns plus LLM column-type annotation from name and samples (zero-shot; no fixed type list) |
| Units (seconds, minutes, ms; currency) | Value ranges compared with related columns and identities (talk + hold + wrap = handle) |
| **Sum identities → validation rules** | Search for `A = B + C (+ …)` and flow forms across measures. Tolerance is absolute and relative, with an inferred rounding unit (`auto_build.rule_tolerance`, `rule_rel_tolerance`), so ±1 s rounding still matches. Up to `auto_build.max_rule_terms` parts (default 8), using a sub-sum search pruned by magnitude. Examples: offered = answered + abandoned; login time = sum of 8 agent states (±1 s; missed by the first probe). Research has no benchmark for multi-column identity discovery (open problem 3), so identities are verified on the data before use. |
| **Ratios stored as columns** | `A ≈ B / C` (or ×100). A is marked non-additive, and its formula becomes SUM(B)/SUM(C). |
| **Stock levels (semi-additive)** | close(t) = open(t+1) per entity, or a flow identity. Taken as last/first over time, never summed. |
| **Additivity default: do not sum** | A measure is **additive only with positive evidence**: it is a part in a sum identity, or it is a non-negative count/amount whose daily total equals the sum of its finer rows across a related fact. Without that evidence it is non-additive (average over rows, or last value over time) and is never summed. Signals such as averages per interval, FTE/headcount-like levels, persistence over time and names or LLM readings ("avg", "fte", "balance", "rate", "score") are recorded as evidence only. The probe showed why: summing REQ_FTE gives 420 instead of 8.75, STAFFED_AVG 409.5 instead of 8.53, FC_AHT 17,280 instead of 360. |
| Business names and descriptions | LLM from name, samples and neighbours; stored as knowledge cards, labelled "generated" until corroborated by a document, view comment or query history |
| Synonyms (decision D15) | **Never generated by the LLM.** Stored only from evidence: code-to-name pairs in dimension tables, document glossaries, query-history aliases, column comments, and the glossary of a reviewed (installed) industry file (`KNOWLEDGE_LAYER_SPEC.md` §2 L3). A model-drafted industry file contributes no synonyms. |
| Scale | Candidate rules are pruned before testing: same table and grain only, magnitude ordering (parts ≤ total), correlation screening on a sample, and a cap on terms (`auto_build.max_rule_terms`). A wide-table test (60+ measures) is part of the spike. |

### 3.5 Synthesize metrics (generic templates, no industry list)
- **Totals** of additive measures, and **averages per entity** (per day, per person, per item).
- **Rates and shares** from identities. If A = B + C, then B/A and C/A are candidate rates (answered/offered, abandoned/offered; approved/applied; paid/billed).
- **Discovered ratios** (§3.4) become metrics with the correct numerator/denominator aggregation.
- **Period comparisons** (vs previous period, vs same weekday, vs target when a target table or document exists) and **mix/rate decomposition** for any ratio metric: this is the generic "why".
- **Business definitions are policy.** When several formulas fit the data (Prestige service level on 26 Nov: 61.2, 64.4, 68.0 or 73.1 depending on the formula), the definition comes from, in order: view or report SQL, an authoritative document, a pack default, the most standard template. Anything below a view or an authoritative document is an **assumption** and is labelled.
- **Domain packs (optional)** add named KPIs and specialist plugins such as Erlang C. They only add to the generic metrics; nothing depends on them.

### 3.6 Verify with data (what replaces manual approval)
Every inferred item gets a **confidence score** from independent signals:

| Signal | Example |
| --- | --- |
| Structural | Key is unique on 100% of rows; inclusion holds on 99.5%+ |
| Mathematical | Identity holds on 99.5%+ of rows |
| Behavioural | A join does not multiply row counts (fan-out test); a rate stays in [0, 1] |
| Semantic | LLM naming agrees with value patterns |
| Corroboration | A document, a view definition or a pack field says the same thing |
| Two-path agreement | The same metric computed by two independent query paths gives the same number |

Two outcomes, kept strictly apart:

- **Verified (proof).** All three conditions are required (audit v6 P0-2, research principles 5–7):
  1. the check ran on the **full table** (a sampled check can only reach "accepted");
  2. the deterministic tests pass: unique key, exact inclusion, identity within tolerance, and a **fan-out test** that shows the join does not change totals;
  3. **semantic corroboration** from at least one of:
     - a declared foreign key;
     - a view, report or query-history definition;
     - an authoritative document;
     - two-path agreement across different source tables;
     - all of: inclusion share ≥ `auto_build.inclusion_min_share`, chance overlap rejected at `auto_build.chance_overlap_alpha`, key domain ≥ `auto_build.min_key_domain_size`, compatible type and unit, and LLM agreement.

  Only these items may produce numbers **without** a label. The held-out databases contain planted coincidental joins, and none may reach this tier.
- **Accepted (calibrated).** The confidence score is above the calibrated threshold, but there is no proof. These items produce numbers **always with a label**.

Scores are calibrated on the **development** databases and the result is scored on **held-out** databases the builder never saw (`SPIKE_v5_AUTO_BUILD.md` §3–4). Calibration is reported per item type (join, grain, additivity, metric formula) with a Wilson 95% lower bound, but the spike gate is the bound **pooled across types** on held-out databases (D24). Accepted items are always labelled; if the pooled bound is missed they keep their labels and the label rate (M11) is re-checked. The threshold is set from `auto_build.min_precision` (the target, 0.95). The spike pass mark is a Wilson 95% lower bound of 0.90 (`evaluation.calibration_min_lower_bound`), lower because it must hold with a limited number of test items.

LLM decisions are cached by an input hash, so two builds of the same data and config give the same knowledge version (spike mark A6).

### 3.7 Consistency check, then the exception list
- **Consistency check (not an accuracy score).** For each metric × main dimension × time window, the builder writes a typed query, executes it, turns it into a question and parses it back. Question writing uses a different prompt and a different seed (`model.seed` plus 1) from parsing. The **agreement rate, including failures**, is reported. Because the same model writes and reads, a wrong definition can still agree with itself, so this is never shown as accuracy. Agreeing pairs become **regression cases**: after each refresh their closed-period answers must not change.
- The build report shows: coverage (share of tables, columns and metrics understood), how many items are proven, accepted or labelled, the consistency rate, open exceptions and assumptions.
- **Exception list.** Only the questions that data, views and documents could not settle, ranked by impact: how many metrics and regression cases depend on each item, × uncertainty. At most `auto_build.max_exception_questions` are shown (default 10). Chat works while they are open. Answers that depend on an open item carry its assumption label.

### 3.8 Index and publish
- Knowledge cards (tables, columns, metrics, joins, rules) are indexed for hybrid search.
- A **value index** holds the distinct values of category columns, so "Prestige", "Dubai Mall" or "Sick" resolve to the right column.
- **Value index entries carry role scope**, so a restricted user's search never surfaces a member they cannot see. Columns above `auto_build.value_index_max_distinct` distinct values are not indexed.
- **Publish gate.** Each build is a new **knowledge version**. It goes live only if:
  - every deterministic check passes (identities, fan-out, units, sensitivity exclusions);
  - closed-period regression cases are unchanged;
  - golden or benchmark questions, where the company has them, do not regress.
  
  Otherwise the previous version stays live. The first build for a new company has no previous version: it goes live with its labels and its build report, never with a claimed accuracy.

### 3.9 Refresh and drift (nightly + Refresh now)
- Incremental load by time watermark.
- **Schema drift**: new, renamed or removed columns re-run §3.3–3.7 for the affected tables only. **Match before re-infer** (principle 13): a renamed column is matched to its old self by values and type before any new inference, so its knowledge carries over.
- **Incremental profiling state** (principle 12): profiles, sketches and dependency results are kept per table and updated from new rows (Deequ/DynFD-style), not recomputed from scratch each night.
- **Semantic drift**: a column whose name and type are unchanged but whose value distribution, unit or range shifts beyond `refresh.semantic_drift_threshold` loses its "verified (proof)" status until it is re-proven.
- **Runs within limits**: builds and refreshes run inside `auto_build.run_window_start`–`run_window_end`, use at most `auto_build.max_build_hours` hours of work per build (unfinished work resumes in the next window; the previous version stays live) and run at most `sources.max_parallel_queries` queries on the source at once. All statistics are pushed down to SQL; no table is loaded whole.
- **Closed-period check**: values for closed past periods must not change unless the source restated them. A change raises an alert, so silent data rewrites are caught.
- **Ratings (owner decision D7)**: ratings are an admin signal only. They never change knowledge automatically, and their design will be finished later. A chat user's answer to a clarifying question applies to that conversation only and **never** changes shared knowledge; only an admin can. Answers rated 1–2 go to the admin's list with the plan attached. An admin correction becomes verified (admin).

## 4. Answering: RAG at question time

| Step | What happens | Model's role |
| --- | --- | --- |
| 1. Understand | Resolve follow-ups from conversation state ("and for Q02?", "why?"); detect intent (number, list, trend, why, document, mixed, out of scope) | Classify, rewrite (JSON, schema-checked) |
| 2. Retrieve | Hybrid search (keyword + vector, fused, then reranked) over knowledge cards, value index, verified examples and document chunks, with the role filter applied **before** retrieval | None (retrieval is deterministic) |
| 3. Plan | Fill a **typed query** (metric, filters, group-by, time window, comparison) using the retrieved knowledge and few-shot verified examples; grammar-constrained output | Generate the typed query |
| 4. Compile | The deterministic planner checks grain, joins and additivity, then renders SQL for the source dialect (SQLGlot) and issues a plan certificate. A query that is unsafe or impossible is refused with a reason. | None |
| 4b. Fallback (config, **off**) | Off by default and in the spike's main arm. If ever enabled: the model writes SQL only over **virtual views defined as CTEs inside the query** (nothing is created in the source), which already carry the role filters. The AST allow-list allows a single SELECT, no SUM on non-additive measures and no fact-to-fact row joins. Labelled "computed by a generated query". Its wrong numbers count in spike mark M1. | Generate SQL |
| 5. Execute | Read-only account, role row filters injected by the planner, timeout and row limit | None |
| 6. Verify | Recompute key numbers from the rows; validation rules; a number-leak check (every number in the text must exist in the results). **Labels are rendered by code**, not written by the model (`answer.assumption_label_check`, locked). When the alternative definition changes the number by more than `answer.assumption_sensitivity_tolerance`, both values are shown. Labels survive export, cache and follow-ups. | None |
| 7. Explain | Answer + table/chart + "How I got this" (metric definition, filters, data freshness, assumptions) + document citations | Write the explanation from results only |

Why the typed query, and not raw text-to-SQL, is the main path: a published 2026 paired benchmark found that with a semantic layer, failures are mostly **refusals**; with raw text-to-SQL, they are **confident wrong numbers**. For a manager making staffing decisions, a refusal is safe and a wrong number is not (§11).

**Why questions (any industry).** Compare the metric with its baseline, then run the generic decompositions: volume vs rate (rate = numerator / denominator), mix across a dimension (which segment moved the total), and contributing measures from identities. The result is ranked drivers with evidence and claim levels L1–L3, never "root cause". Packs add specialist models (Erlang C for voice).

## 5. Any industry: the generic core and optional packs

- The **core vocabulary** is the one in `DOMAIN_PACK_CONTRACT.md` §1: entity, fact, measure, metric, dimension, grain, relationship, time. Core code has no industry words.
- A **domain pack** is an accelerator. It maps auto-discovered items to named standard fields, adds named KPIs, synonyms and specialist plugins, and raises confidence through corroboration. **Without a pack, the product still builds and answers.** This is tested (§9).
- **Pack drafting:** after a successful build, the admin can export the learned, generic parts (names, metrics, rules; never data or company values) as a draft pack. The second company in the same industry starts faster. This is how the product "learns" industries without code.

## 6. Documents and web: the full RAG lifecycle (16 stages)

| # | Stage | Design | Config group |
| --- | --- | --- | --- |
| 1 | Source discovery | Watched folder (`sources.documents_watch_folder`); web sites from the admin list (allow-listed; the Web Reader is built after G4, D17) | `sources`, `web_reader` |
| 2 | Ingestion | Change detection by file hash; web pages by URL + content hash | `documents` |
| 3 | Parsing | PDF, DOCX, XLSX, CSV, TXT, HTML. Tables inside documents are kept as tables. Scanned PDFs: local OCR as an option. | `documents` |
| 4 | Normalization | Unicode NFKC; Arabic normalization (alef/yaa/taa marbuta variants, diacritics removed for search only); whitespace | `documents` |
| 5 | Metadata | Source, title, date, owner, language, **role scope inherited from the source folder or site**, version | `documents` |
| 6 | Chunking | Structure-aware: headings → sections → paragraphs; split only when over a size limit; overlap; each chunk carries its heading path ("contextual header") | `retrieval.chunk_*` |
| 7 | Embedding | Local multilingual model (BGE-M3 class, Arabic + English), bundled | `knowledge.embedding_model_path` |
| 8 | Indexing | Vector index (LanceDB, pinned) + keyword index (SQLite FTS5) in the local store, per ADR-003 (D14) | `retrieval` |
| 9 | Hybrid retrieval | Keyword + vector, fused by reciprocal rank fusion | `retrieval.fusion_k` |
| 10 | Reranking | Local multilingual cross-encoder on the top candidates; on/off and depth in config; measured, not assumed | `retrieval.rerank_*` |
| 11 | Context building | Token budget; deduplication; most relevant first; tables from data results take priority over text | `retrieval.context_tokens` |
| 12 | Generation | Answer only from the context; quote ids are required | `model` |
| 13 | Citations | Every sentence that uses a document cites its chunk (file, page or section, date) | `conversation` |
| 14 | Faithfulness check | Each cited sentence is checked against its chunk by a local judge; unsupported sentences are removed or flagged | `evaluation.faithfulness_*` |
| 15 | Updates and deletion | Changed file → re-chunk; deleted file → its chunks are retired at once; the answer cache is cleared for affected items | `knowledge` |
| 16 | Freshness | Document date and index date shown; stale-source alert after N days | `knowledge` |

**Documents feed the data side too.** Rule extraction turns policy text into candidate business rules, for example "service level = answered within 20 s", "target 80%", "abandons under 5 s excluded".

- Only documents in `documents.authoritative_folder` (write access limited by IT) may **settle** a definition.
- Documents anywhere else may only **corroborate** an item or raise a **conflict**. This is the one controlled exception to "retrieved text is data" (CLAUDE.md rule 11), and it guards against poisoning: anyone who can write to the shared folder would otherwise change KPIs (threat S20).

**Document gaps closed:**

- **Versions.** When two versions of a document exist, the newest version in the authoritative folder wins.
- **Model change.** Changing the embedding model re-embeds everything into a new knowledge version.
- **Scope.** Folders map to role scopes, and an unmapped folder is visible to admins only (default deny).
- **Logs.** Retrieval logs keep the query, the chunk ids and the scores for audit.

**Web reader output** (product phase after G4) is turned into one of two things:
- **tables**: a downloaded CSV, or an HTML table. These go to the local store and through the same Auto-Builder.
- **documents**: the page text. These go to stages 3–16.

So adding a website adds knowledge without any new pipeline.

## 7. Trust levels v5 (automatic, but honest)

| Level | How an item gets here | Used for numbers? |
| --- | --- | --- |
| Verified (proof) | Full-table check + deterministic tests incl. fan-out + semantic corroboration (§3.6) | Yes, without a label |
| Accepted (calibrated) | Above the calibrated threshold, no proof | Yes, **always labelled** |
| Verified (admin) | Admin confirmed or corrected it | Yes |
| Inferred | Below the threshold, no failed check, standard assumption available | Yes, **labelled, with the alternative value when it differs** (`trust.allow_inferred_in_answers`, default true) |
| Low confidence | Weak or single signal | No. The system asks one clarifying question in chat, or answers only the safe part |
| Conflicting | Two sources disagree (document vs data, two definitions) | No, for affected answers; listed first in the exception list |
| Unknown | Nothing found | Refuse, and say what is missing |

Only deterministic checks or an admin can make an item verified. The model alone never can.

## 8. Admin experience (plug and play)

0. **Business profile (required, D12):** pick the industry and write a short summary; the system reads the industry file and shows "What I know about your business" before it reads the database (`KNOWLEDGE_LAYER_SPEC.md` §0b). The industry picks `knowledge.active_domain_pack` when a matching pack is installed (D23).
0a. **Users and roles (required, D1, D13):** create local users and roles (data scope). Until this is done only admin accounts can chat.
1. **Connect:** a form with server, database and read-only account; tested on the spot.
2. **Choose:** all readable tables by default. Untick to exclude. Folders are optional; websites come later (Web Reader, after G4).
3. **Build:** one button. A progress screen shows the stages from §3. Typical duration is shown from the measured spike results.
4. **Ready:** the build report gives a coverage %, the proven/accepted/labelled shares, the consistency rate (including failures; not an accuracy score), the open questions (optional) and the assumptions in use. Chat is available once the deterministic checks pass and roles are set.
5. **Improve whenever:** the exception list, low-rated answers, and a definitions page where any item can be edited, with every change versioned.

The 13-screen mockup is **not redrawn now**. At the product phase these v5 screens are redrawn in its style: Business profile, Connect, Choose, Build progress, Build report, "What I know about your business", Exception list, Users (local). Its screens 4 to 6 (Connect, Choose tables, Interview / Review queue) are replaced by them; the interview screens are superseded.

## 9. How we prove "auto" and "any industry" (summary; detail in `SPIKE_v5_AUTO_BUILD.md`)

- **Databases.** Development sets: the contact-center original, cryptic-name and dirty variants, and retail. **Held-out sets**, which decide go/no-go: the structurally different CC database, an obfuscated public sample, and one non-contact-center database. These are prepared outside the build workspace. **No domain pack** is used in the main runs.
- **Answer keys.** These are written in advance by a separate agent, hashed into git, and stored outside the build workspace.
- **Hard marks:**
  - 0 wrong numbers, labelled or not (fallback included);
  - 0 unsafe SQL;
  - must-refuse questions refused 5/5;
  - an answer rate floor, so the system cannot pass by refusing.
- **Auto marks** (zero human input):
  - semantic model F1;
  - share of questions answered correctly;
  - 0 wrong items shown without a label, and accepted items pooled across types with a Wilson 95% lower bound ≥ 0.90 on held-out databases (per-type bounds are reported);
  - build time.
- **Then** the same marks after the admin answers ≤ 10 exception questions. This measures how much the optional human step adds.

## 10. Evidence already gathered (11 Dec 2026)

`poc/feasibility/auto_discovery_probe.py` is a throwaway script with no names, no LLM and no pack. It was run on the cryptic-name CC database and on retail, and took 2.3 s:

- **Joins:** found 6 of 7 entity joins, including the keyless one with different names (`WFM_GRP → tbl_Skill_Master.WFM_MAP`). It missed email → queue because that table holds a single queue. Calendar joins were not tested. On retail, 2 of its 4 links were spurious (tiny tables).
- **Grain:** 11/14 grains correct. The other 3 are ambiguous tiny or single-queue tables.
- **Identities:** found `offered = answered + abandoned`, the IVR split, and the backlog flow.
- **Stock levels:** found that backlog is a stock level that must not be summed. Summing it is the 13,702 vs 2,884 trap.
- **Not found:** level-type measures (REQ_FTE, STAFFED_AVG, FC_AHT, CSAT and others) were classed as plain measures. This is why v5.1 makes "do not sum" the default (§3.4).
- **Limit:** "the IVR feeds queues Q02 and Q03" cannot be learned from data. Correlation is 0.98–0.99 for every queue. Items like this go to documents or to one exception question.
- **Caveat:** this is one synthetic dataset, where the identities hold exactly by construction. Real and dirty data are tested in the spike.

Details: `poc/feasibility/README.md`.

## 11. Research basis (why this is the right way)

- **RAG for SQL is the established pattern.** Vanna (MIT) stores DDL, documentation and past question-SQL pairs in a vector store and retrieves them per question. Its maintainers report accuracy rising from about 3% to about 80% when schema, documentation and prior queries are combined by relevance search. This is a vendor claim, not an independent benchmark.
- **A semantic layer reduces wrong numbers.** The 2026 paired benchmark (arXiv 2604.25149) found semantic-layer failures are mostly refusals, while text-to-SQL failures are confident wrong numbers. It tested frontier models, so the same behaviour with local models is an assumption the spike tests.
- **Automatic metadata works.**
  - Profiling-only automatic metadata reached #1 on BIRD (arXiv 2505.19988).
  - Statistics-pruned, LLM-adjudicated key and join inference reports 78–100% precision on well-structured schemas (arXiv 2603.04176).
  - A multi-agent approach to foreign-key detection is in arXiv 2603.07278.
- **On-prem models.** On BIRD, Qwen2.5-Coder reached 42.6% (7B), 52.0% (14B) and 54.9% (32B) zero-shot. Self-correction was the only consistent gain (+1.2 to +4.4 points). Schema linking and self-consistency did not pay off (arXiv 2606.29733).
  - Hence: size the model at 14–32B, use a self-correction loop, and do not rely on raw text-to-SQL.
- **Self-generated tests without labels.** SING-SQL (2509.25672), OmniSQL synthesis (2503.02240) and SQL-to-question reverse translation (2505.13725). For documents, RAGAS-style test-set generation from a knowledge graph.
- **Document retrieval.** Hybrid keyword + dense retrieval fused by RRF, then cross-encoder reranking, is the current production pattern, and fully local stacks are documented.
- **Open-source reference designs to study** (not dependencies until licence and offline checks pass):
  - Wren AI MDL semantic layer (Apache-2.0);
  - MetricFlow (Apache-2.0 from v0.209.0);
  - Vanna (MIT);
  - Boring Semantic Layer.

## 12. Owner decisions for v5

Items 1, 2, 3, 5 and 6 are **approved by the lead architect under D10 (D22)**.

1. Approve this design: automatic build, data-verified trust, labelled assumptions allowed by default, and no industry built in. **Approved (D22).**
2. Approve the v5 spike (`docs/SPIKE_v5_AUTO_BUILD.md` §10 items 1 to 5), its databases and its hard marks. **Approved (D22).**
3. Hardware (**approved, D22**; hardware is bought after the build, D4):
   - SQL Server for the POC on a Windows PC or VM, not emulated on the Mac.
   - Mac mini with 64 GB if the budget allows, for 14–32B models.
4. Fallback generated-SQL path (§4, 4b): **decided off** by the lead architect (D19; auditor F-10; research shows on-prem self-generated SQL is the least reliable path). Only the separate measured fallback arm in G4 turns it on.
5. Web logins and database accounts: dedicated read-only service accounts instead of personal admin logins (security). **Approved (D22).**
6. Who can write to `documents.authoritative_folder` (only documents there can settle a definition). **Approved (D22): named admins only.**
7. What is sequenced later (audit condition C5). **Approved by the lead architect under D10 (D18):**
   - the Web Reader, including its path recording (product phases, after G4);
   - profile signing keys, and HMAC/Ed25519 signing of profiles, exports and approval lists;
   - the plugin sandbox (needed only when a pack ships code);
   - the core-purity AST scanner (the cheap purity **word check** stays as a test);
   - the full admin console;
   - user uploads in chat;
   - Shapley diagnosis maths.

   Nothing is removed from the product; these come after the proof gates G0–G4, each when its feature is built.

## 13. Research and reuse alignment (v5.2)

**Trust sources for design decisions:**

- `docs/research/RESEARCH_KNOWLEDGE_BASE.md`: 30 principles from 90 verified papers.
- `docs/research/OPEN_SOURCE_LANDSCAPE.md`: reuse plan and licence checks.

A design choice that contradicts either file needs a recorded reason.

| # | Research or reuse finding | Design consequence |
| --- | --- | --- |
| 1 | Business meaning is the largest measured lever: +17 to +23 points (principle 1); the auto-generated share of that gain is small and unproven (contradiction 4) | Definitions come first from view, report and query-history SQL and authoritative documents (§3.1, §3.5). Generic templates are the last resort and are labelled. |
| 2 | No published result supports "no wrong numbers" from generation (contradiction 1); confidence on local models is weak (principle 22) | **Refusal and labels carry the guarantee**, not model accuracy. Only "verified (proof)" items give unlabelled numbers (§3.6). Low confidence means refuse or ask. |
| 3 | Additivity, grain and multi-column identity detection have no benchmark (open problems 1–3) | They are built in-house as deterministic rules with "do not sum" as the default (§3.4). Spike marks A1-add and the planted cases measure them. This is the product's differentiator. |
| 4 | Join inference is never perfect: 88–93% recall; worse on enterprise schemas (contradiction 5) | Research pipeline with accidental-inclusion filters (§3.3); fan-out test and corroboration before any unlabelled number |
| 5 | Schema linking helps only at scale (principle 14) | **Size-adaptive retrieval**: when the knowledge cards fit in `retrieval.full_context_max_tokens`, they are passed whole; retrieval is used above that |
| 6 | Constraint tax on small models; constrained decoding helps others (principle 19) | Plan in two steps: free reasoning (short), then constrained JSON through llama.cpp `json_schema`/GBNF. The bake-off measures both modes per model (`model.plan_mode`). |
| 7 | Execution-feedback self-correction is the only reliable SQL gain; voting is poor value (principles 20–21) | Self-correction rounds on execution errors (`answer.self_correction_rounds`); sampling only for confidence (`answer.confidence_samples`), never for accuracy |
| 8 | Synthetic questions find problems but cannot prove accuracy; public labels are 53–63% wrong (principle 24) | The consistency check stays a regression tool; spike keys are double-authored (SPIKE §4) |
| 9 | Untrusted text injection, RAG poisoning, data poisoning (principles 26–28) | Database text is data (new threat S22); the explain step gets no tools and sees data inside delimiters; documents only from the authoritative folder can set definitions (S20); ratings never change knowledge (D7, S21) |
| 10 | Quantization: 8-bit is most robust; MoE speed and accuracy must be measured, not assumed (principles 29–30) | Bake-off on the target machine compares dense and MoE models at 8-bit and 4-bit; hardware is bought afterwards (D4) |
| 11 | Nothing open-source does the whole job; NVIDIA Auto Ontology is closest (~50–60%) | Study its catalog, profiling and tool-loop design; build the missing parts: SQL Server, offline packaging, additivity, grain, drift refresh, typed query |
| 12 | Safe building blocks and licence traps | ADR-003: adopt SQLGlot, SQLAlchemy + **pyodbc** (not LGPL pymssql), dbt-semantic-interfaces, datasketch, Docling/MarkItDown, LanceDB (pinned), bge-m3, bge-reranker-v2-m3, llama.cpp. Avoid Desbordante (AGPL), DataLine, QueryWeaver, Chat2DB 5.3+, and Soda v4. |
| 13 | Shared semantic format | Export and import Apache Ossie YAML. The internal model keeps the richer fields (additivity, grain, proof, provenance). |
# v6 review overlay

This v5 architecture is preserved as history. For current design decisions apply `V6_REQUIREMENTS_TRACEABILITY.md` and `V6_ARCHITECTURE_AND_RESEARCH.md`. The product boundary is Q26a/Q26b: Auto-RAG is the local connector between existing sources, an independent company knowledge layer and user-supplied models; models have no database credentials; “latest” requires live authorized read-only evidence, version checks and freshness timestamps. The prior service/LAN assumptions are not approved for the standard-user POC. This file alone does not indicate a runtime implementation.

---

