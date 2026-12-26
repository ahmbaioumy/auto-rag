# AUTO_RAG v4: independent architectural review

**Reviewed package:** the v3.2 build kit (called v4 in the brief), 116 files.
**Date:** 2026-12-11.
**Rules followed:** no project file was modified. Nothing was implemented.

**Evidence labels used below:**
- **[Fact-run]**: I executed it during this review.
- **[Fact-file]**: read directly in a named file.
- **[Assumption]**: not verified.
- **[Recommendation]**: my proposal.

---

## 0. What actually exists

| Category | Content | Basis |
| --- | --- | --- |
| **Implemented** | 5 Python scripts: POC data generator, golden-answer builder, variant generator, retail generator, mock intranet. No engine code. No `engine/` or `tests/` folder | [Fact-run] `find . -name "*.py"` |
| **Tested** | The 26 reference SQL queries run on the SQLite copy; the golden answers match them; the mock intranet serves its login, report and CSV export; all YAML parses; the T-SQL parses under a SQL Server parser. **None of the product has been tested, because none of it exists** | [Fact-run] this review and earlier sessions |
| **Specified** | About 31,600 words across the PRD, 12 design documents and the backlog; 70 tickets; 117 settings; 21 skills | [Fact-run] word and line counts |
| **Proposed, unvalidated** | Every component C1-C23, every evaluation category E1-E16, every security test S1-S18 | [Fact-file] |
| **Untested assumptions** | That a local model can map an unfamiliar schema; that small models produce valid structured plans; that SQL Server runs acceptably on the Mac mini; that diagnoses hold on real data | [Fact-file] `FINAL_REVIEW_v3.1.1.md` §4 |

**The most important fact in this review:** after three review rounds, the riskiest assumption of the product has never been tested. Can a local model plus profiling understand an unfamiliar database well enough to answer questions correctly? The process produced specifications faster than evidence. I share responsibility for this: I accepted each round's additions instead of insisting on a working spike first.

---

## 1. Findings

| # | Finding | Evidence | Severity | Impact in a real deployment | Recommendation | Priority |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **Business meaning depends on a hand-written domain pack.** Mappings target pack standard fields. With no pack, nothing can be mapped, the metric catalog stays empty, and the planner can return no numbers | `ARCHITECTURE.md` C5 ("mappings to pack standard fields"); `DOMAIN_PACK_CONTRACT.md` §4. The design has no "no-pack" path [Fact-run grep] | **Critical** (against the vision) | Connecting an HR or finance database gives a system that can list tables but answer no quantitative question. This contradicts "connect a database → chat" | Make packs **optional accelerators**. Add a generic semantic mode: auto-proposed entities, measures, dimensions and generic metric templates (count, sum, average, ratio, distinct count, share, trend, period comparison) built from profiling, with trust levels. Packs then add vocabulary, KPIs and plugins on top | P0 |
| 2 | **No model provider abstraction and no capability detection.** One bundled runtime plus a config "model slot"; constrained JSON is assumed | `ADR-001` (llama.cpp, "OpenAI-compatible local endpoint"); "capability" appears nowhere [Fact-run grep] | **High** | Vision items 1-2 are unmet. Runtimes differ in structured-output support, and support also varies by model, so an unknown model will fail unpredictably | Provider adapters plus a **capability registry** filled by probe tests at connect time, and an **execution-strategy ladder** (section 3B) | P0 |
| 3 | **SQL Server only.** One driver; T-SQL assets; no dialect abstraction | `ADR-001`; config `sources.sql_driver: [pymssql, pyodbc]`; no other dialect mentioned [Fact-run grep] | **High** | Vision item 3 (different SQL databases) is unmet. SQL generation would hard-code one dialect | SQLAlchemy for connections and introspection; **SQLGlot** for parsing, validating and generating SQL across dialects. POC stays on SQL Server | P0 |
| 4 | **No path for ad-hoc questions.** Only catalog metrics produce numbers; model-written SQL is off and nothing replaces it | `config.schema.yaml` `sql.allow_model_written_sql: false`; `SEMANTIC_QUERY_PLANNER.md` R1 (metric must resolve to a home fact) | **High** | "How many agents were hired in 2023?" has no catalog metric, so it is refused. The product feels rigid | A **typed query intermediate representation (IR)**: the model emits JSON (measures, dimensions, filters, time window, grain, sort, limit). The planner validates it against the semantic model, and SQLGlot renders it. Flexible like text-to-SQL, but checked like a semantic layer | P0 |
| 5 | **The formal model lacks state (effective-dated) facts, hierarchies, fiscal calendars and currency** | Zero matches for effective-dated, parent-child or recursive, fiscal, exchange rate [Fact-run grep]; planner §1 knows only event and snapshot facts | **High** (for genericity) | HR: "headcount at the end of 2000" needs an as-of count over from/to rows. Finance: balances, a chart-of-accounts tree, fiscal periods, debit/credit signs and currencies. Neither works | Add to the core model: interval-valid facts and as-of evaluation; parent-child and ragged hierarchies with roll-up; custom calendars (fiscal, 4-4-5); unit and currency conversion with dated rates; sign conventions per measure | P1 |
| 6 | **Large schemas not handled.** No schema retrieval or schema linking | No match for large schema or schema linking [Fact-run grep] | **High** | Real databases have hundreds to thousands of tables. Prompts cannot hold them; the router and IR builder will pick the wrong tables | A **schema-linking step**: hybrid lexical and vector search over table, column and glossary descriptions plus sample values. It shortlists the candidate semantic objects before the model builds the IR | P1 |
| 7 | **The network guard is not a real boundary.** It wraps Python sockets, but the SQL driver connects from C code | `PHASE_0_EXECUTION_PLAN.md` P0-04 ("wraps socket connect"); `ADR-001` (pymssql bundles FreeTDS). See note 1 | **High** (false security assumption) | "100% local" rests on a guard the C-based database driver, llama.cpp and Chromium do not pass through. Only traffic capture or an OS firewall gives assurance | State it as defence in depth for Python code only. Proof comes from traffic capture tests (already UAT-23). Production needs an OS firewall rule set by IT. Restrict database host names in the connector layer itself | P0 (documentation), P1 (controls) |
| 8 | **Read-only enforcement relies on a permission check.** The plan is to check the account's rights | `sqlserver-readonly` skill (`HAS_PERMS_BY_NAME`); S2 | **High** | Side effects can still occur through stored procedures, `SELECT ... INTO`, `OPENROWSET`, linked servers and heavy queries on production OLTP databases | Parse every statement with SQLGlot and allow only a single SELECT with no INTO, EXEC or external-data functions. Read-only login at the database. Statement timeout plus row limit. Recommend a reporting replica in production | P0 |
| 9 | **Two sources of truth for numbers.** The PRD says numbers are always live from SQL; the architecture also builds staged tables and summaries | `PRD.md` "Numbers are never memorised"; `ARCHITECTURE.md` C1 ("staged tables, summaries") [Fact-file] | Medium | Summary and live query can disagree, and users will see two numbers for one question | One rule: numbers are computed from the source through the planner. Summaries are caches keyed by knowledge version and data watermark, and are never a separate truth | P1 |
| 10 | **No conversation context.** Follow-up questions are not designed | Zero matches for follow-up or multi-turn [Fact-run grep] | Medium | "And for the Arabic queue?" fails. Chat with data is mostly follow-ups | A conversation state holding the last IR, filters and period; follow-ups edit the IR. Small, but essential | P0 |
| 11 | **Test data too clean to find real weaknesses** | [Fact-run] 0 broken identities, 0 NULLs, 0 missing intervals, 0 duplicates, one time unit, 7 queues, no dimension history, **only 11 distinct Arabic note texts** | **High** (evaluation validity) | Passing the golden tests proves little about real data. The Arabic retrieval test (E5) would be trivial | Add a "dirty" variant: NULLs, late intervals, duplicate rows, milliseconds mixed with seconds, an agent changing team, free-text Arabic with dialect and spelling variation. Above all, test on **unseen public databases** (section 5) | P0 |
| 12 | **The variant database only renames.** Same structure, grain and units | `make_variant.py` (name map only) [Fact-file] | Medium | It tests lexical mapping, not structural understanding | Add structural variants: a long (metric-per-row) table instead of a wide one; daily instead of half-hourly data; AHT in milliseconds; threshold stored per row | P1 |
| 13 | **The retail pack is a toy written by the same author with a pre-built pack.** 3 tables, a pack, a data map and golden answers all written together | `poc/retail_minimal/`, `contract_test_minimal/` [Fact-file] | Medium | E15 proves that loading a second pack works, not that the system copes with the unfamiliar | Keep it as a regression test. Real genericity proof = an unseen public database with **no pack** and golden questions written by someone else (section 5) | P1 |
| 14 | **The roadmap delivers value late.** Before the first question is answered there are 9 tickets in Phase 0 (including Ed25519 keys and AST purity checks), 6 in Phase 1 (plugin isolation, bake-off) and 11 in Phase 2 | `backlog.md`, `PHASE_0_EXECUTION_PLAN.md` [Fact-file] | **High** (delivery risk) | Months of foundation work before learning whether the core idea works | A thin end-to-end **spike first** (section 4). Defer signatures, plugin isolation, Web Reader, Shapley diagnostics, profile exchange and the desktop UI | P0 |
| 15 | **Shared client token** for every desktop app | `config.schema.yaml` `network.client_token` ("Shared key") [Fact-file] | Medium (production) | Anyone with the app folder can call the engine API directly. Users cannot be told apart | Per-user sessions after login; the token only identifies the install. Already listed for production; make it explicit before multi-user | P2 |
| 16 | **Heavy investment in contact-center diagnosis before the generic core exists** | `DIAGNOSTIC_VALIDATION.md`, `plugins/SPEC.md` (Shapley, Erlang, curves) [Fact-file] | Medium | Effort goes into the first pack's showcase instead of the platform the vision describes | Keep the maths (it is correct and verified), but build it after the generic question path works | P1 |
| 17 | **Model files: weight formats** | `THREAT_MODEL.md` S11 (checksum only) [Fact-file] | Low | Pickle-based weight files can execute code when loaded | Accept only GGUF and safetensors; never pickle (`.bin`/`.pt`) | P1 |
| 18 | **R14 coverage default of 100% is too strict for real data** | `config.schema.yaml` `planner.min_coverage_pct: 100` [Fact-file] | Low | Late intervals would cause frequent refusals | Default to *label* incomplete totals, and refuse only below a lower floor | P2 |

**Note 1:** I did not test which code path pymssql uses for network access. The finding follows from FreeTDS being a C library linked into the driver, so its connections do not go through Python's `socket` module. Verify this in Phase 0 by running the guard plus a traffic capture.

---

## 2. Part 3A: generic core vs domain packs

1. **Is the architecture right?** The layering (core, packs, connectors, company profile) is right. Making packs the **only** source of business meaning is wrong for the stated vision (finding 1).
2. **Is the core genuinely generic?** In the code it would be, thanks to the purity rules. In **capability** it is not, because without a pack it cannot answer.
3. **Do packs add needless complexity?** As accelerators, no. As prerequisites, yes: 868 lines of hand-written YAML for one domain [Fact-run] does not scale to "any module".
4. **Can a new module connect without engine changes?** Code-wise yes; knowledge-wise only after someone writes a pack.
5. **How much must be written by hand?** Today: the pack (KPIs, standard fields, rules) plus approvals of mappings. Target: approvals only, with packs optional.
6. **Can it discover business concepts automatically?** Partly. Profiling can infer keys, time columns, measures vs dimensions, grain, units (by magnitude) and candidate links (by value inclusion). Model labelling with sample values can propose meanings. Expect most proposals to need only a click and a minority to need correction. This is an assumption until the spike measures it.
7. **Does retail prove meaningful genericity?** No (finding 13).
8. **What happens with an unfamiliar database and no pack?** Today the semantic layer has nothing to map to, so the system cannot give numbers. With the redesign: generic mode proposes the semantic model, the admin approves the important parts, and questions work.

**Unfamiliar HR database** (employees, departments, titles and salaries with from/to dates):
- needs interval-valid facts ("headcount as of" a date);
- needs as-of joins and salary history;
- needs distinct counts;
- has no "interval" grain.

v4 handles none of the first point (finding 5). R16 covers changing **dimensions**, not state **facts**.

**Unfamiliar finance database** (journal lines, chart of accounts, periods):
- needs parent-child account roll-ups;
- needs debit/credit sign rules and balances (running sums from an opening balance);
- needs fiscal periods and currencies.

None of these is modelled (finding 5).

**Where contact-center assumptions could leak into the core:**
- The diagnostic framework's notion of plan vs actual "drivers". It is fairly generic, but it was designed around workload.
- Evaluation suites E7, E8 and E16 are all contact-center questions.
- The half-hour interval as the main analytic grain, in every planner example and test.

The v3.2 fixes (renamed `conversation` group, empty scope defaults) addressed the config-level leaks.

---

## 3. Part 3B: LLM abstraction

**Facts checked for this review:**
- Ollama enforces a JSON schema passed in its `format` field.
- LM Studio accepts a JSON schema through `response_format` on its OpenAI-compatible endpoint.
- Small-model chat success does not establish schema support, which varies by model.
- Practitioners report that even with Ollama's format set, models can leak preamble text or invent fields, so parse-and-repair remains necessary.

(Sources are cited in the chat reply.)

**Verdict:** a single OpenAI-compatible interface is a good transport, but not a sufficient abstraction. A unified provider layer is necessary, because runtimes differ in:
- endpoints for embeddings, model listing and context length;
- the parameter that enforces structured output;
- tool-calling support;
- metadata.

**Capability registry: probes at connect time** [Recommendation]

| Capability | Probe |
| --- | --- |
| Context window | Runtime metadata (model info or GGUF header); confirm with a long-prompt test |
| Structured JSON | Request a small schema through the runtime's native mechanism; validate 5 outputs |
| Tool calling | Send one tool definition; check for a well-formed tool call |
| Embeddings | Call the embeddings endpoint; record dimension and speed |
| Multilingual (Arabic) | 10-item Arabic intent-classification mini-test, scored |
| Reasoning | 10 IR-building tasks from the golden set, scored |
| Speed | Tokens per second, time to first token |

**Execution-strategy ladder:** the system adapts to the model.
1. Native schema-constrained output.
2. Tool calling.
3. Prompted JSON + validator + one repair attempt.
4. **Model-free fallback:** a glossary and rules intent parser for common question shapes.

Because numbers and plans are deterministic, **small models can still work**: the model only has to fill a short IR or classify intent. This is the strongest point of the existing design and should be kept.

**Runtimes:**

| Runtime | Verdict |
| --- | --- |
| llama.cpp | Good bundled default |
| Ollama, LM Studio | Supported through adapters |
| vLLM | Overkill for a Mac mini; supported later through the same adapter for a GPU server |

---

## 4. Part 3C: SQL intelligence

**Is the planner necessary?** Yes. It is the difference between a demo and a product that can be trusted with numbers.

**Is it overengineered?** The rules are not: R1-R19 are standard semantic-layer concerns. Building the whole thing **from scratch** is the over-engineering risk.

**Is it incomplete?** Yes: findings 4, 5 and 6, plus null semantics, top-N with ties, share-of-total definitions, period-over-period definitions, query cost estimation, and sampling for profiling large tables.

**Is it too dependent on manual definitions?** Yes, through the pack-only semantic layer (finding 1).

**Rule-by-rule challenge (summary):**

| Rules | Verdict |
| --- | --- |
| R1-R6 (home fact, no fact-to-fact joins, many-to-one paths, grain, additivity, ratio of sums) | Keep; core value |
| R7 (sample vs complete) | Keep |
| R8 (trust gate) | Keep for official KPIs; add an **exploratory mode** where inferred semantics may answer, labelled, with the plan certificate showing the assumptions |
| R9 (ambiguity → ask admin) | Change: ask the **user** first (which meaning?), and let the admin make it permanent |
| R10-R13 | Keep |
| R14 | Relax the default (finding 18) |
| R15-R19 | Keep |
| **Add** | Interval-valid facts and as-of; hierarchies; custom calendars; unit and currency conversion; null semantics; query cost guard (row estimates before execution) |

**Better design** [Recommendation]: question → schema linking → **typed query IR** (model, with capability ladder) → planner validation (R1-R19+) → SQLGlot render to the target dialect → AST safety check (single SELECT allow-list) → read-only execution with limits → evidence and plan certificate.

**Do not build the semantic modelling format from scratch.** MetricFlow (the engine behind the dbt Semantic Layer) is Apache 2.0 from version 0.209.0 and compiles metric definitions into multi-dialect SQL. Its semantic model (entities, dimensions, measures, metrics, join rules) is a proven shape. Run a spike to test it as the planner's back end; at minimum, adopt its concepts for the IR and model files. Whether it supports SQL Server must be checked in the spike [Assumption].

---

## 5. Part 3D: RAG architecture

**Does structured data need vector RAG?** No, not for numbers. v4 already got this right ("numbers come from data").

**Should SQL and document retrieval be separate engines?** Yes, with a thin orchestrator (the existing router, C11) that chooses:

| Question type | Engine |
| --- | --- |
| Numbers, rankings, trends | SQL path only |
| Definitions, policies, procedures, targets in documents | Document retrieval |
| "Why" questions, numbers + explanation | Both: numbers from SQL, context from documents, events and notes |
| Questions about the data itself ("what tables hold attendance?") | Metadata retrieval |

**Should schema metadata use embeddings?** Yes, for large schemas (finding 6): hybrid lexical plus vector search over descriptions, glossary and sample values.

**Storage:**
- Keep SQLite as the knowledge registry (source of truth).
- LanceDB is acceptable, but a measurable simplification is SQLite FTS5 (lexical) plus a small embedded vector extension. That means one file to version, back up and roll back.
- Decide in the spike by measuring Arabic recall and speed. Keep LanceDB if vector counts grow past what the simpler option handles [Assumption about scale limits].

**Interaction notes at 10,000-100,000 per day:**
- Embedding every note on a Mac mini is a capacity risk [Assumption: not measured].
- Prefer on-demand embedding for the queried window, plus nightly topic summaries per queue and day.

**Lifecycle:** right in concept. For the MVP, version **metadata** (the semantic model) only; do not copy data.

---

## 6. Part 4: implementation plan

| Question | Verdict |
| --- | --- |
| Phase order | Correct intent (core before UI) but wrong granularity: the first evidence arrives in Phase 3 |
| Dependencies | Mostly right; Phase 0 includes items nobody depends on yet (Ed25519 keys, profile signing, AST purity of code that does not exist) |
| Designed before validated | Plugin isolation, profile exchange, Shapley diagnostics, Web Reader, lifecycle impact analysis |
| Too complex for an MVP | Yes |
| Critical components missing | Provider adapters and capability registry; generic (no-pack) semantic mode; query IR; schema linking; conversation state; multi-dialect SQL |
| Unnecessary for the MVP | Web Reader, plugin worker isolation, signatures, profile export, desktop admin console, morning briefing, model routing |
| Likely to produce a working app? | Eventually, but with high risk of a long build on unvalidated assumptions |

**Minimum architecture to prove the product** [Recommendation]: provider adapter + capability probes → SQL connector (SQLAlchemy) → discovery + profiling → semantic model proposal (model-assisted, with trust levels) → approval file → schema linking (simple at first) → query IR → planner (R1-R8 first) → SQLGlot + safety → answer + plan certificate → evaluation harness. No UI beyond a command line; documents later.

---

## 7. Part 5: testing strategy

1. **Are the golden questions sufficient?** No. There are 36 (+5 retail), written by the same author who generated the data, phrased cleanly, single-turn, with no paraphrases.
2. **Is synthetic data hiding weaknesses?** Yes (finding 11).
3. **Does the variant test automatic understanding?** Only lexical mapping (finding 12).
4. **Does retail validate an unfamiliar domain?** No (finding 13).
5. **Unseen databases:** use public sample databases loaded offline once, with **no pack**, and golden questions written by a separate agent that did not see the design. Good candidates [Recommendation]:
   - an HR sample with from/to dates (tests state facts);
   - a finance or data-warehouse sample with an account hierarchy (tests hierarchies and signs);
   - a simple sales sample (tests basic generic mode).
6. **Across local models:** one fixed suite run on a model matrix (small, medium, large; two runtimes), temperature 0, three runs each. Report pass rates per capability tier and the strategy-ladder level used.
7. **Numerically correct but semantically wrong answers:**
   - **Compare the IR, not only the number.** Each golden question stores its expected IR (metric, filters, period, grain).
   - **Near-miss pairs:** answered vs offered; calendar week vs rolling 7 days; weighted vs unweighted.
   - **Paraphrase invariance:** five phrasings must give the same IR.
   - **Metamorphic tests:** change the data by a known amount and the answer must change by that amount.
   - The answer must state its interpretation.

**Stronger evaluation gates** [Recommendation]: keep E1-E16 for regression, and add:
- U1 unseen-schema mapping accuracy;
- U2 IR exact-match rate;
- U3 paraphrase invariance;
- U4 near-miss discrimination;
- U5 cross-model matrix;
- U6 dirty-data robustness.

Golden answers stay untouched.

---

## 8. Part 6: security and production readiness

| Issue | Application level | Needs OS or database level |
| --- | --- | --- |
| SQL side effects (finding 8) | SQLGlot single-SELECT allow-list; timeouts; row limits | Read-only login; reporting replica; database-side query governor |
| "100% local" (finding 7) | Python guard; connector host allow-list | OS firewall; traffic capture as proof |
| Multi-user permissions | Per-user sessions; role scopes in IR filters | Database row-level security if users' own database rights must apply (today one shared read-only account sees everything) |
| Plugin isolation | Restricted worker (already specified) | Separate OS account for third-party packs |
| Prompt injection | Retrieved text is data; the model cannot add steps; the number-leak check. **Gap:** non-numeric claims in the answer are not checked | — |
| Secrets | Key store | Service account (per-user stores are reachable by any process of that user) |
| Supply chain | Checksums; safetensors/GGUF only (finding 17); pinned wheels | Signed model register (later) |

**False assumptions to correct:**
- the network guard as a boundary (finding 7);
- a permission check as read-only enforcement (finding 8).

---

## 9. Part 7: technology stack

| Component | Verdict | Reason |
| --- | --- | --- |
| Python 3.12 | Keep | Ecosystem; owner familiarity |
| FastAPI | Keep | Needed once there is more than one client; small cost |
| llama.cpp | Keep as **one** provider | Bundled, offline, Metal support; add adapters (finding 2) |
| SQLite | Keep | Registry, versions, chats |
| LanceDB | Optional | Possibly replaceable by SQLite FTS5 plus an embedded vector extension: one store, simpler backups. Decide by measurement |
| BGE-M3 | Keep, measure | Strong multilingual choice; large (slow on CPU). Allow runtime-provided embeddings via the capability registry |
| SQL drivers | **Change**: SQLAlchemy as the abstraction, pymssql/pyodbc underneath; add **SQLGlot** | Multi-dialect (finding 3), AST safety (finding 8) |
| PySide6 | Keep, defer | The UI is not needed to prove the core |
| APScheduler | Keep, low importance | Simple; not on the critical path |
| **Add: MetricFlow (spike)** | Evaluate | Apache 2.0 semantic-layer engine with multi-dialect SQL; avoids reinventing join and fan-out logic |

---

## 10. Part 9: recommended architecture

```mermaid
flowchart LR
  subgraph Providers
    PM[Provider manager\nllama.cpp / Ollama / LM Studio / other]
    CR[(Capability registry)]
  end
  subgraph Data
    DBC[Connector framework\nSQLAlchemy]
    DISC[Schema discovery + profiling]
  end
  subgraph Knowledge["Knowledge registry (SQLite)"]
    SEM[Semantic model\nentities, measures, metrics,\nrelationships, trust]
    GL[Glossary]
    DOCIDX[Document + notes index]
  end
  subgraph Ask
    CONV[Conversation state]
    LINK[Schema linking]
    IR[Query IR builder\nstrategy ladder]
    PLAN[Semantic planner\nR1-R19+]
    SQLX[SQLGlot render + AST safety\nread-only execution]
    DOCR[Document retrieval]
    ANS[Evidence + answer]
  end
  EVAL[Evaluation harness]
  PACK[Domain packs\noptional accelerators + plugins]
  PM --> CR
  DBC --> DISC --> SEM
  PACK -.-> SEM
  PACK -.-> GL
  CONV --> LINK --> IR --> PLAN --> SQLX --> ANS
  SEM --> LINK
  GL --> LINK
  DOCIDX --> DOCR --> ANS
  CR --> IR
  PM --> IR
  PM --> ANS
  EVAL -.-> PLAN
  EVAL -.-> IR
```

| Component | Status | Responsibility | Interface |
| --- | --- | --- | --- |
| Provider manager + capability registry | **Essential** | Talk to any local runtime; probe and store capabilities; choose the strategy | `complete(prompt, schema?)`, `embed(texts)`, `capabilities()` |
| Connector framework | **Essential** | Connect, introspect, execute read-only, by dialect | `introspect()`, `execute(ast)` |
| Schema discovery + profiling | **Essential** | Tables, keys, grain, time columns, units, value inclusion, sampling on large tables | `profile(source) -> Snapshot` |
| Semantic model (knowledge registry) | **Essential** | Entities, measures (additivity, units), metrics, relationships (cardinality), trust, approvals | Model files + `resolve(term)` |
| Business glossary | **Essential (small)** | Company and pack terms; Arabic synonyms | Part of the registry |
| Schema linking | Essential once there are more than about 50 tables | Shortlist candidate objects for a question | `link(question) -> candidates` |
| Query IR builder | **Essential** | Question → typed IR with the capability ladder | `build(question, context) -> IR` |
| Semantic planner | **Essential** | Validate the IR; drill-across; plan certificate | `plan(IR) -> Plan or Refusal` |
| SQL render, validation and execution | **Essential** | SQLGlot render, AST allow-list, limits | `run(plan) -> rows` |
| Conversation state | **Essential (small)** | Follow-ups edit the last IR | `update(IR, utterance)` |
| Evidence + answer | **Essential** | Number-leak check, interpretation statement, certificate | `compose(rows, plan)` |
| Evaluation harness | **Essential** | Golden, unseen, cross-model, paraphrase, metamorphic tests | CLI |
| Document intelligence + vector retrieval | Optional (phase 2 of MVP) | SOPs, notes | `search(q, scope)` |
| Hybrid orchestrator | Thin; grows with the document path | Route SQL, documents or both | Part of the IR builder |
| Knowledge lifecycle | Minimal first (schema-change detection), full later | Versions, impact analysis | — |
| Domain packs and plugins | Optional accelerators | KPIs, vocabulary, specialist maths | Pack contract (kept) |
| Web Reader, desktop admin console, plugin isolation, signatures | **Postpone** | — | — |

**Data and security boundaries:**
- Source databases are read through one read-only path (AST allow-list, then execution).
- The model never sees credentials or rows beyond what the answer needs.
- The knowledge registry holds metadata only.
- **Failure:** every step returns a typed refusal with a reason. Approvals and versions allow rollback of the semantic model.

---

## 11. Part 10: verdict

1. **Is v4 architecturally sound?** Sound in its protections (planner rules, trust, read-only, evidence, evaluation). **Not sound against the vision**: no provider layer, packs as prerequisites, single dialect, no ad-hoc path.
2. **Aligned with the original vision?** Partly. It drifted toward a contact-center analytics product with generic packaging.
3. **Unnecessarily specialised around contact centers?** In capability and effort, yes. In code rules, no.
4. **Is the semantic planner the right approach?** Yes, but driven by a typed query IR and backed by proven semantic-layer concepts, not hand-built and pack-only.
5. **Is the RAG design appropriate?** The SQL-for-numbers principle is right. Schema linking and the document path need design; storage can be simpler.
6. **Is the LLM abstraction sufficient?** No (finding 2).
7. **Is automatic database understanding achievable with this architecture?** Not as specified. It becomes achievable with generic mode + profiling + model proposals + approvals; to be measured by the spike.
8. **Biggest five mistakes:** (1) packs as the only source of meaning; (2) no provider and capability layer; (3) no ad-hoc question path; (4) specifications before a single end-to-end spike; (5) test data and genericity tests too clean and self-authored to reveal weaknesses.
9. **Retain:** numbers from data, never the model; planner rules R1-R19; trust levels; plan certificates; read-only principle; golden data and planted problems; evaluation discipline; pack contract (as accelerator); diagnostic maths (later); 100% local; config-first.
10. **Redesign:** the semantic layer (generic mode + optional packs); question path (schema linking → IR → planner → SQLGlot); model layer (adapters, capabilities, ladder); connector (SQLAlchemy); test strategy (unseen, dirty, cross-model, IR-level); roadmap (spike first).
11. **Remove (defer) from the first build:** Web Reader; plugin isolation; profile signing and exchange; Shapley counterfactuals; morning briefing; model routing; desktop admin console.
12. **Implement first:** a 3-4 week vertical spike: provider + capabilities → connect CC_POC and one unseen public database → profile → proposed semantic model → approval file → IR → planner (core rules) → SQLGlot → answers with certificates → evaluation on 50 questions across 2 models.
13. **From scratch I would build:** the same principles, but semantic-model-first (MetricFlow-shaped), IR-driven, multi-dialect from day one, capability-adaptive, with contact center as a pack added **after** generic mode works.

**Scores (1-10):**

| Area | Score | Why |
| --- | --- | --- |
| Architectural quality | 6 | Strong principles and protections; wrong centre of gravity |
| Genericity | 4 | Generic in code rules, not in capability |
| Automatic database understanding | 3 | Depends on packs and approvals; core risk untested |
| LLM independence | 4 | One runtime plus a slot; no capability handling |
| SQL intelligence | 7 | Planner rules are excellent; missing IR, state facts, hierarchies, dialects |
| RAG architecture | 5 | Right principle; schema linking and storage undecided |
| Security | 6 | Thorough on paper; two false assumptions |
| Evaluation quality | 6 | Disciplined, but data too clean and self-authored |
| Production readiness | 1 | No implementation |

---

## 12. Part 11: action plans

| | Plan A: minimal correction | Plan B: architectural improvement | Plan C: rebuild |
| --- | --- | --- | --- |
| What | Keep v4; add provider adapters, SQLGlot safety, dirty data; follow the 9 phases | Keep principles, protections, data and evaluation; redesign the semantic layer, question path and model layer; spike first; re-plan phases from spike results | Discard the specs; start from a generic semantic-layer product and an LLM agent |
| Cost | Low now, high later | Medium | High (throws away good work) |
| Complexity | High (everything v4 has) | Medium (fewer components first) | Medium |
| Technical risk | **High**: core assumptions still untested until Phase 3; pack-only semantics remain | **Low-medium**: the riskiest assumptions are tested in weeks | Medium-high: loses the analytical protections and test assets |
| Time to MVP | Long (9 phases before a full answer path) | **Short** (spike in about 3-4 weeks, then MVP) [Assumption] | Medium |
| Maintainability | Medium | **High** | Unknown |

**Recommendation: Plan B.** Nothing in v4 is fundamentally wrong enough to rebuild. Its protections and test assets are its best part. What is wrong is the centre of gravity (packs, single runtime, single dialect, no IR) and the order of work (specifications before evidence).

**Next step, after your approval:** I write a short Plan B spike specification (scope, the 50-question suite including one unseen database, success criteria, what is deliberately left out). No application code before you approve that.
