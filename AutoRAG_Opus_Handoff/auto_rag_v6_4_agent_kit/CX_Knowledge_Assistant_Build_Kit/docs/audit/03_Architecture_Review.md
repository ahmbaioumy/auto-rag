# 03 - Architecture Review (audit v5)

**For the owner, in plain English (5 lines):**
1. The heart of the design is right. The AI never invents numbers; it turns your question into a structured request, and checked SQL gets the number.
2. Around that heart there are too many parts (23 components, 117 settings, signing keys, sandboxes) for a first version built by AI agents for one owner.
3. The Mac mini is fine for the AI model, but SQL Server does not run natively on it. Put the test database on a Windows PC and keep the Mac for the model and the app.
4. Production will most likely run on a company Windows machine, so speed measured on the Mac may not hold there. Decide the target machine early.
5. Keep the design, shrink the first build to about 8 parts, and add the rest only when there is a working answer path.

---

## 1. Reconstructed architecture vs the documented one

| Layer | Documented (ARCHITECTURE.md / ADR-001) | Plan B change (spike spec) | Status |
| --- | --- | --- | --- |
| Model access | llama.cpp bundled + "OpenAI-compatible model slot" (ADR-001 lines 12-13) | Provider adapter for llama.cpp, LM Studio and Ollama, plus capability probes (spike line 22) | PLANNED; **ADR not updated** (PROVEN: 0 hits for "sqlglot", "sqlalchemy" or "capabilit" in ADR-001) |
| Source access | pymssql/pyodbc (ADR-001 line 17; schema `sources.sql_driver`) | SQLAlchemy + SQLGlot T-SQL render with an allow-list (spike lines 23, 29) | PLANNED; conflicts with the ADR |
| Question → numbers | Router classifies intent → plan template → metric catalog only (CLAUDE.md line 17; ARCHITECTURE lines 48-57) | Model fills a typed query request (IR) → planner → SQLGlot (spike line 27) | PLANNED; conflicts with CLAUDE.md rule 3 |
| Semantic layer | Pack standard fields are the only mapping target (ARCHITECTURE C5) | Generic mode with no pack (spike line 25) | PLANNED |
| Documents and notes | C7 parse, C8 BGE-M3 + LanceDB hybrid | Out of the spike | PLANNED only |
| Web | Playwright, recorded logins and paths | Out of the spike | PLANNED only |
| Lifecycle | C14 versions, gate, rollback | Out of the spike | PLANNED only |
| Desktop | PySide6, 13 mockup screens | Out of the spike | Mockup only (13 `<section class="screen">` elements, **PROVEN** by grep) |

**Conclusion:** after the Plan B decision, the kit holds **two architectures**: v3.2 in the governing documents and v4.1 in the spike spec. **PROVEN.** This must be merged into one before code starts (02, G-01).

## 2. Is the core design right?

| Decision | Verdict | Reason (technical and business) |
| --- | --- | --- |
| LLM produces a typed query request, not SQL | **Keep** | The model's error surface shrinks to choosing measures, filters and periods, which a validator can check. It works with weaker local models. Numbers stay deterministic. This is the single best design choice in the kit |
| Planner with grain, additivity and fan-out rules | **Keep, build incrementally** | Every trap reproduces on the data (PROVEN). Build R1-R8 first; add R13-R19 when a test needs them |
| SQLGlot as the render and validate layer | **Keep** (spike) | It parses all reference and load T-SQL here (PROVEN). Caveat (PROVEN): a naive SQLite→T-SQL `transpile` of G01 produced a doubled `NULLIF(NULLIF(...))`. Render from your own AST, do not transpile hand-written SQL, and test the rendered SQL against SQL Server, not SQLite |
| Domain pack as accelerator, generic mode underneath | **Keep the concept, re-order** | The pack (52 KPIs, 57 standard fields, **PROVEN** counts) is the fastest route to value for contact centers. Generic mode is the riskiest and least valuable to this owner now. Test it in the spike, but do not let it block the CC MVP |
| Fixed plan templates, no agent loop | **Keep** | Testable and predictable. Agentic loops add latency on local models and are hard to gate |
| FastAPI engine + separate desktop client | **Keep, but defer the split** | For a single-machine POC an in-process engine behind a thin local API is enough. The client/server split matters only for 10-50 users |
| SQLite as knowledge registry | **Keep** | One file, easy to back up and roll back |
| LanceDB + BGE-M3 | **Decide by measurement** | The text corpus is tiny in the POC (22 distinct notes texts, **PROVEN**). SQLite FTS5 + a small vector extension may be enough and simpler. BGE-M3 is about 2.2 GB and slow on CPU (ASSUMED) |
| PySide6 desktop | **Keep** | Owner familiarity; no browser rule. Cost: two packaging targets (macOS, Windows) |
| APScheduler | **Keep** | Low risk |

## 3. Overengineering (challenged as hard as the gaps)

| Item | Evidence | Problem | Recommendation |
| --- | --- | --- | --- |
| HMAC-protected local stores + Ed25519-signed exports | CLAUDE.md line 26; ADR-001 v3.2 notes; P0-03 | The keys live in the same OS user's key store as the engine (PLUGIN_SECURITY_MODEL.md line 26 admits the worker and engine share the OS user). Any attacker able to edit the profile can usually also use the key. There is no exchange partner yet | **Defer.** Use file permissions + SHA-256 corruption checks + an audit log. Revisit when profiles move between installations |
| Plugin worker with PEP 578 audit hooks, cleared env, resource limits, job objects | PLUGIN_SECURITY_MODEL.md §1 table | Built for third-party code that is explicitly refused. Cross-platform behaviour is listed as unproven (FINAL_REVIEW line 69) | **Defer.** Plugins are plain first-party Python functions with unit tests. Add a subprocess timeout if a plugin can hang |
| AST core-purity scanner | P0-05 | A clever check on code that does not exist. The real proof is behavioural (E15) | **Defer** until the core exists; a reviewer and the retail test cover it meanwhile |
| 117 settings, each with an admin screen | Schema (PROVEN 117 keys; 0 without `screen`) | A UI cost of about 117 fields; a non-technical admin cannot reason about most of them | Tier them (02, G-12) |
| 16 evaluation categories, all zero-failure or gated, on 3 databases from Phase 0 | EVALUATION.md | Good as a destination; as a starting gate it blocks progress | Start with E6, E7, E10, E16 + the spike's U-metrics; add the others per phase |
| 4-step protocol (work, challenge, audit, validate) per ticket, with separate agents, on 70 tickets | CLAUDE.md lines 30-37; backlog | For an AI-agent build this multiplies cost by roughly 3-4 per ticket (ASSUMED) and fills the context with process | Apply the full protocol at **phase gates** only; per ticket: test-first + one self-review checklist |
| 21 skills | `ls .claude/skills \| wc -l` = 21 | Many duplicate the docs, and one is stale (security-baseline: S1-S12, **PROVEN**) | Merge into about 8 skills that point to the docs instead of restating them |

**Counter-check (keeping valid complexity):** the planner rules, trust levels, read-only allow-list, number-leak check and golden tests are **not** overengineering. They are the product's promise.

## 4. Mac mini (macOS/ARM) vs the stated deployment

| Topic | Fact | Tag | Consequence | Recommendation |
| --- | --- | --- | --- | --- |
| SQL Server on Apple silicon | No native ARM build. It runs as the amd64 image under Docker Desktop with Rosetta; Azure SQL Edge was retired on 30 Sep 2025 (database.guide 2026 article) | **PROVEN** (external source) | Emulation costs RAM and CPU on the same box as the model, and it distorts M8 latency | Host SQL Server on a Windows PC or VM on the LAN for the POC. The Mac runs engine + model only |
| Docker Desktop licence | Docker Desktop is free only for small businesses; a large telecom needs a paid subscription | **ASSUMED** (Docker's published terms; verify) | A licence issue at a large company | Avoid Docker on company machines; use a Windows SQL Server instance |
| Production engine host | "High-spec company PC or data-center server" (PRD line 689); likely Windows | **ASSUMED** | llama.cpp on a Windows PC with no GPU runs a 14-32B model several times slower than an M-series Mac (ASSUMED). Speed proven on the Mac may not hold there | Decide the target engine hardware before the MVP. If Windows: budget a GPU (e.g. 24 GB VRAM) or accept a smaller model |
| SQL driver | ADR: pymssql (FreeTDS bundled) or pyodbc. ODBC on macOS needs Microsoft's driver install with admin rights | **ASSUMED** | Use pymssql on the Mac; ODBC is an option on Windows | Keep both behind SQLAlchemy (spike) |
| Network guard | Wraps Python sockets; FreeTDS (C), llama.cpp and Chromium bypass it (v4 review finding 7) | **ASSUMED** (reasoned; untested) | "100% local" cannot rest on it | An OS firewall + a traffic-capture test is the real proof; keep the guard as defence in depth |
| Desktop on macOS and Windows | PySide6 + PyInstaller, two builds | **PLANNED** | Packaging and code-signing work twice (macOS Gatekeeper, Windows SmartScreen) | The POC builds the Mac only; Windows packaging comes in the pilot phase |
| Memory budget | PRD targets 48-64 GB in 10k AED (line 693) | **ASSUMED** (price not checked) | A 32B Q4 model (about 20 GB) + KV cache + BGE-M3 + engine fits in 48 GB; Docker SQL Server on the same box makes it tight | Choose 64 GB if the budget allows; keep SQL Server off the Mac |

## 5. Alternatives considered

| Alternative | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| **A. Current design (IR + own planner + packs)** | Full control; local; correct-by-construction numbers | Building a semantic layer from scratch | **Preferred**, with a reduced first scope |
| B. Adopt an existing semantic-layer engine (MetricFlow, Cube) as the planner back end | Proven join and fan-out logic, multi-dialect | MetricFlow's SQL Server support is unverified (v4 review §4); Cube needs Node; both add a runtime | Take the **concepts** (entities, measures, metrics) for the model format; do not take the runtime dependency now |
| C. Free text-to-SQL by the LLM with guards | Fastest demo; flexible | Wrong numbers with confidence; violates the owner's rule; weak on local models | **Rejected** for answers; acceptable only as an admin "suggest a metric" helper with a human check |
| D. Pre-computed KPI tables + LLM over summaries (BI-style) | Very fast; simple | Rigid; summaries go stale; two sources of truth | Use only as a cache (G-13) |
| E. Classic vector RAG over SQL rows | — | Wrong and stale numbers (PRD line 71 agrees) | **Rejected** |
| F. Buy: Power BI Copilot or similar | Mature | Cloud; breaks the 100% local rule | Out of scope under the owner's constraints |

## 6. Recommended first-build architecture (8 parts)

1. **Provider adapter** (OpenAI-compatible + probes: JSON mode, context, speed).
2. **SQL connector** (SQLAlchemy, read-only login, SELECT-only AST allow-list, timeout, row cap).
3. **Discovery and profiler** → proposed semantic model (YAML) with trust levels.
4. **Approval step** (CLI/YAML in the spike → 1 screen in the MVP).
5. **IR builder** (model + JSON-schema validation + one repair + refusal) with conversation state.
6. **Planner** (R1-R8 first) → **SQLGlot renderer**.
7. **Answer composer** (numbers table, interpretation statement, plan certificate, number-leak check).
8. **Evaluation harness** (golden, paraphrase, must-refuse, unseen; worst of 3 runs).

Everything else (documents, web, lifecycle, diagnosis plugins, desktop UI, auth, signing) comes after the spike gate, in the order shown in `06_Revised_Development_Roadmap.md`.
