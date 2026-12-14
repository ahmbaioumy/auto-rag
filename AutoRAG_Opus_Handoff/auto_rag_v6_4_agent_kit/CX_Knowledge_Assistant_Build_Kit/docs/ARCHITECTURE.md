# Architecture (v3.2)

> **Precedence:** this file ranks below `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md`. Components that contradict those documents are marked **superseded** inline below (kit v5.5).
>
> **v5 note (2026-12-11):** the automatic design in `AUTO_RAG_ARCHITECTURE_v5.md` takes precedence where the two differ. The interview engine is replaced by the Auto-Builder; the SQL builder by typed query + planner + SQLGlot; retrieval is one layer for data knowledge and documents. The component list below stays valid for security, lifecycle, plugins and the desktop app.

One local deployable: an **engine** process (FastAPI) on the engine machine, a **model runtime** process (llama.cpp) and short-lived **plugin worker** processes it supervises, and **desktop apps** (PySide6) on user PCs. No microservices. Inside the engine, components are Python modules with explicit interfaces (typed dataclasses / Pydantic models), so each can be tested alone.

Diagrams: `diagrams/generic_core.png`, `diagrams/architecture.png`, `diagrams/engine_internals.png`, `diagrams/app_layout.png`.

## Layers

| Layer | Rule |
| --- | --- |
| **Core** | Generic. Knows sources, entities, attributes, relationships, metrics, dimensions, rules, documents, evidence, permissions, retrieval, analytical operations, evaluation, lifecycle. Contains no domain words (enforced by the core-purity word check; the AST scanner is deferred beyond G4, D18). |
| **Pack** | Industry knowledge: definitions (YAML) and plugins (Python, pure functions, tested). Loaded through the pack contract. |
| **Connector** | How to read one source type. Same interface for all connectors. |
| **Config** | Every setting and the company profile (the automatically built data map with admin edits, choices, roles). Edited through screens. |

## Components

| # | Component | Layer | Responsibility | Inputs → outputs | Interface | Main failure scenarios | Security boundary | Test strategy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C1 | Ingestion engine | Core | **Partly superseded by `KNOWLEDGE_LAYER_SPEC.md` K4 (live query, no data copy):** structured data is queried live, with no staging copy; ingestion applies to documents and web output, and watermarks drive refresh change detection (`AUTO_RAG_ARCHITECTURE_v5.md` §3.9). Original: pull data from connectors into staging and summaries; track watermarks | Connector rows, schema snapshot → staged tables, summaries | `ingest(source, tables, mode)` | Source down, partial load, duplicates | Read-only credentials only | Incremental vs full load equality on both POC databases |
| C2 | Source connectors | Connector | Read a source type (SQL Server, documents, web) | Connection config → rows, files, pages + metadata | `Connector.test()`, `.list_objects()`, `.read()` | Auth failure, timeout, layout change | Allow-list check before any connection; secrets from store | Contract tests per connector; mock intranet for web |
| C3 | Schema discovery | Core | List objects, columns, types, counts, ranges, fill rates | Connector metadata → schema snapshot | `scan(source) -> Snapshot` | Huge tables (sampling), permissions | No data leaves the engine | Snapshot of CC_POC and CC_POC_VARIANT vs expected |
| C4 | Entity and relationship discovery | Core | **Superseded by `AUTO_RAG_ARCHITECTURE_v5.md` §3.3 (research join pipeline, accidental-inclusion filters) and §3.6 (verification; proposals reach "verified (proof)" only with full-table checks, fan-out test and corroboration; otherwise accepted and labelled).** Original: infer grain, time columns, candidate keys and links without SQL keys (value overlap, name similarity) | Snapshot + samples → candidate entities/links with confidence | `propose_links(snapshot) -> [Candidate]` | False links on coincidental values | Proposals are never trusted automatically (v5: they are trusted only per §3.6 and §7 trust levels) | Join/grain F1 against the spike answer keys (A1, E3), scored by the harness only |
| C5 | Semantic layer | Core | **Superseded by `KNOWLEDGE_LAYER_SPEC.md` §2 (layers L0-L6) and §3 (files) and `AUTO_RAG_ARCHITECTURE_v5.md` §7 (trust levels): built automatically, no approvals required; machine-owned and admin-owned items (`owner: system | admin`); accepted and inferred items give labelled numbers.** Original: store entities, mappings to pack standard fields, metric catalog, glossary, each with trust level and evidence | Approvals, pack definitions → versioned catalog (v5: build evidence, definitions in source order, optional admin edits → versioned knowledge layer) | `resolve(term)`, `metric(id) -> MetricSpec` | Conflicting definitions; unmapped fields | Only verified (proof) or verified (admin) items give unlabelled numbers; labelled otherwise (CLAUDE.md rule 6) | Meaning F1 (E2, A1); trust-level rules |
| C6 | Domain packs | Pack | Definitions + plugins for one industry | Pack folder → validated pack object | Pack contract (`DOMAIN_PACK_CONTRACT.md`) | Invalid manifest, plugin error, version mismatch | Plugins run only through C22 (out of process, hash-pinned, approved) | Contract validation; plugin reference vectors; minimal pack loads |
| C7 | Document processing | Core | Parse PDF/Word/Excel/text, Arabic normalisation, chunking with source and page | Files → chunks + metadata + hash | `parse(file) -> [Chunk]` | Scanned PDFs (no OCR in POC), corrupt files | Document text is data, never instructions | Parser fixtures in Arabic and English |
| C8 | Embedding and vector retrieval | Core | Embed chunks (BGE-M3), hybrid keyword + vector search, role filter | Chunks, query, scope → ranked chunks with citations | `search(query, scope, k)` | Poor Arabic recall, index drift | Scope filter applied inside the query | Retrieval recall@k on labelled set (E4; E5 Arabic deferred, D5) |
| C9 | Structured analytical engine | Core | Run analytical operations (aggregate, compare to target, compare to baseline, rank, trend) over catalog metrics | Metric specs, filters → result tables | `analyse(op, metric, filters)` | Wrong grain mixing | Role filter mandatory | Golden numeric questions (E7) |
| C10 | SQL generation and execution | Core | Render the plan approved by C21 as parameterised SQL; enforce read-only, row limit, timeout, scope | MetricSpec + filters → SQL + rows | `build(spec) -> Query`, `run(query)` | Timeout, big results | No free SQL from the model (fallback off); permission check at connect | SQL correctness (E6); injection tests (S1) |
| C11 | Question router | Core | Classify intent, resolve terms, choose plan template | Question, user → typed plan or clarifying question | `route(question, user) -> Plan` | Misclassification, ambiguous terms | Plan steps only from allow-listed tools | Intent accuracy on labelled questions; unsupported handling (E10). v5: the model fills a typed query (`AUTO_RAG_ARCHITECTURE_v5.md` §4) |
| C12 | LLM orchestration | Core | Call the model for intent JSON and final wording, with schema-constrained output | Prompts (config), tool results → JSON or text | `complete(prompt, schema)` | Invalid JSON, hallucinated numbers, timeouts | Model sees only scoped results; no tool access of its own | Number-leak test: every number in the answer must exist in tool results |
| C13 | Evidence and provenance | Core | Link every number and claim to its query, document chunk, event and knowledge version | Execution trace → evidence bundle | `attach(answer, trace)` | Missing links | Evidence respects scope | Evidence attribution (E9) |
| C14 | Knowledge Lifecycle Manager | Core | Detect change, version knowledge, impact analysis, re-validation, gate, rollback, health | Snapshots, hashes, watermarks, approvals → new version or rollback | `plan_refresh()`, `build_version()`, `promote(version)`, `rollback()` | Partial build, failed gate | Never overwrites an admin-owned definition; machine-owned items re-prove automatically | Refresh correctness and recovery (E12, E13) |
| C15 | Evaluation and benchmarking | Core | Run evaluation categories after every build and version | Suites, both POC databases → per-category scores and gate result | `evaluate(version) -> Report` | Flaky probabilistic tests | Uses test accounts only | Self-tests with known-bad versions must fail the gate |
| C16 | Security and access control | Core | Login (local users by default, optional `sql_table` adapter; D13), roles, scope, client sessions, network guard, secrets, audit | Local user store (or users table with `sql_table`), config → session + scope | `authenticate()`, `scope_for(user)` | Lockout, token theft | Engine bound to localhost in POC | Security suite S1-S22 (zero failures; tests for deferred features run when they are built) |
| C17 | Local model runtime | Core (ops) | Supervise llama.cpp, load model by checksum, queue requests | Model file, settings → OpenAI-compatible local endpoint | `health()`, `generate()` | Out of memory, slow tokens | Outbound blocked; checksum verified | Bake-off; load and checksum tests |
| C18 | Desktop app | Client | Chat, answer display, export, uploads | Engine API → screens | REST over local network | Engine unreachable | Holds no model or data; session token | UI tests; non-technical usability test |
| C19 | Administration interface | Client | **Partly superseded by `AUTO_RAG_ARCHITECTURE_v5.md` §8 and `KNOWLEDGE_LAYER_SPEC.md` §0b: there is no interview and no required review queue. v5 screens: Business profile, Connect, Choose, Build progress, Build report, "What I know about your business", Exception list (optional), Users (local), plus refresh, health and settings.** Original: connections, interview, review queue, trust levels, refresh, health, settings, users | Engine admin API → screens | REST | Admin mistakes | Admin role only | Admin UAT scripts |
| C20 | Scheduling and monitoring | Core | Run refresh, backups, clean-up; health signals and alerts | Config schedules → jobs, health states | `schedule(job)`, `health()` | Missed runs (machine asleep) | Jobs run as engine identity | Forced-failure and missed-run tests |
| C21 | Semantic query planner | Core | Decide whether metrics can be computed together at a grain and how: home facts, conformed dimensions, join paths, additivity, drill-across; issue a plan certificate | Metric ids, grain, filters, profile model → approved plan or refusal | `plan(request) -> Plan or Refusal` | Fan-out, wrong aggregation, ambiguous or missing paths | Refuses unverified relationships | QP-01 to QP-18 on both databases (E16) (`SEMANTIC_QUERY_PLANNER.md`) |
| C22 | Plugin runner | Core | **Built only when a pack ships code (D18).** Load approved, hash-pinned first-party pack plugins and run them in a restricted worker process (clean environment, audit hook, timeout, memory limit; `PLUGIN_SECURITY_MODEL.md` §1) | Plugin id + JSON input → JSON output or error | `call(plugin_id, payload)` | Crash, hang, hash mismatch | Out of process; no network; first-party code only (POC) | PS-01 to PS-13 (`PLUGIN_SECURITY_MODEL.md`) |
| C23 | Company profile manager | Core | **HMAC and Ed25519 signing deferred beyond G4 (D18); built when profile export is built.** Store (HMAC-protected), version, export (Ed25519-signed), import (trusted keys only), upgrade and roll back the company profile | Approvals, discovery → versioned profile | `save()`, `export()`, `import()`, `rollback(v)` | Tampered or incompatible file | Never contains credentials or data | CP-01 to CP-09 (`COMPANY_PROFILE_SPEC.md`) |

## Question execution (hybrid, deterministic)

*v5: the typed-query flow in `AUTO_RAG_ARCHITECTURE_v5.md` §4 supersedes the plan-template detail below where they differ.*

Traditional RAG cannot give correct numbers; free agentic loops are hard to test and can invent steps. The engine therefore uses **fixed plan templates** chosen by the router, with the model used only for (a) turning the question into a typed intent and (b) writing the explanation from results. There is no multi-agent runtime.

```
question → C11 router (model: intent JSON, schema-checked)
        → C5 term resolution (glossary, calendar)  ── unresolved/conflicting → clarify or refuse
        → C16 scope check + trust check            ── v5: low/conflicting/unknown → refuse with reason; accepted/inferred → labelled number
        → plan template (number | analysis | root cause | document | mixed)
        → C21 planner: grain, join paths, additivity → plan certificate  ── unsafe → refuse with reason
        → C9/C10 numbers · C8 documents · C22 pack plugins · diagnostic framework
        → verify (recompute, validation rules, number-leak check)
        → C12 compose (model writes from results only) → C13 evidence → answer
```

## Generic diagnostic framework (core) vs diagnosis content (pack)

| Core provides | Pack provides |
| --- | --- |
| Trigger evaluation on any metric vs target or baseline | Which metrics trigger and the thresholds |
| Calling plugins (C22), ranking drivers by contribution, applying materiality, assigning claim levels L1-L3 from evidence | Plugins that compute contributions (driver decomposition, backlog flow); materiality threshold; which evidence corroborates which driver |
| Event overlap (generic time overlap) | Which event types matter |
| Evidence bundle and answer template filling | Answer template wording |

## Deployment

- Engine machine: engine + model runtime + knowledge store (SQLite FTS5 + LanceDB, per ADR-003) (POC: Mac mini, localhost only).
- Shared folder: desktop app, documents to load, backups, logs.
- Production: engine on a company machine, LAN access with TLS and per-user sessions (see `THREAT_MODEL.md`).
# v6 review overlay

This v5 component map is preserved as historical architecture, not implementation inventory. The original archive contains no product source runtime. Apply `V6_ARCHITECTURE_AND_RESEARCH.md` and proposed ADR-004 for the connector boundary, loopback POC and source/model isolation. The app connects existing company sources through read-only adapters to an independent local knowledge layer, then supplies only permitted, minimized evidence to user-selected model adapters. Q26b freshness checks and Q13 ACL gates are mandatory. Every capability in this map remains proposed unless source and executed evidence demonstrate it.

---

