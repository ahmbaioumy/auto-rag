# 03 - Architecture Review (audit v6)

**For the owner, in plain English (5 lines):**
1. The architecture is sensible: one engine program, one local model, one knowledge store, and a fixed question path that avoids wandering "AI agents".
2. Its best idea is to let the model fill a form (a typed query) and let ordinary code write the SQL and check it.
3. Its weak spots are the word "proof" for things that are only consistent, the login that depends on your database, and not saying how heavy the build is on your real database.
4. There is no code yet, so I reviewed the design and the scripts. Nothing here is proven for the product.
5. I suggest keeping the design, tightening five things, and removing some machinery that a first version does not need.

## 1. The architecture as I reconstructed it (from ARCH v5, PRD, ADR-001/002, ARCHITECTURE.md)

```
Desktop app (PySide6, thin)  --HTTP-->  Engine (FastAPI, Python 3.12)
                                          |-- Auto-Builder: discover > profile > structure > meaning > metrics > verify > consistency > index > publish   [PLANNED]
                                          |-- Knowledge store: SQLite (cards, FTS5, versions, chats) + in-process vectors     [PLANNED; ADR-001 says LanceDB]
                                          |-- Answering: understand > retrieve > typed query > planner > SQLGlot > execute > verify > explain  [PLANNED]
                                          |-- Providers: OpenAI-compatible adapter -> llama.cpp / LM Studio / Ollama           [PLANNED]
                                          |-- Connectors: SQLAlchemy (SQL Server, SQLite), documents, web reader (deferred)    [PLANNED]
                                          |-- Scheduler (APScheduler), network guard, secrets (OS key store), plugin worker    [PLANNED]
Source DB (read-only)  <---- live SQL per question ----  Engine
```

Evidence of existence: 6 Python files, all under `poc/` (generators, probe, mock site). No engine, tests, CI, packaging [PROVEN: `find`].

## 2. Strengths (keep)

Typed-query main path; planner rules R1-R19 as a spec; trust levels with code-rendered labels; versioned knowledge with a publish gate and rollback; provider adapter; fixed plan templates; network allow-list; locked safety keys.

## 3. Architectural weaknesses

| # | Weakness | Evidence | Consequence | Fix |
| --- | --- | --- | --- | --- |
| W-1 | "Verified (proof)" tier is defined by structural tests (unique key, inclusion, identity, fan-out) | ARCH §3.6:121; probe README: tiny tables give accidental keys/links | Unlabelled numbers on a coincidental join (P0-2) | Rename tier "structurally verified"; unlabelled only with semantic corroboration (declared FK, or significance test + LLM + name/type compatibility + minimum domain size) and full-table scan |
| W-2 | Sample profile vs full-table proof | ARCH §3.2:74 vs §3.6:121; `auto_build.profile_sample_rows` 100,000 | A key unique on a sample is not unique | A sampled item can never exceed "accepted" |
| W-3 | Auth coupled to customer data | PRD:149-153; `auth.*` 11 keys; `auth.method` enum has 1 value | Breaks plug-and-play; hashes read from source | App-owned user store default (P1-1) |
| W-4 | Source-load model undefined | No keys for run window/concurrency; probe `load()` pulls whole tables into memory (`SELECT *`) [PROVEN: probe lines 24-27] | Production DB degraded by nightly rebuild; memory blow-up | Push-down profiling (SQL aggregates), run window, replica option, incremental proofs |
| W-5 | Two execution targets undefined | Web tables to "local store" (PRD L364), live source SQL | Cross-source answers unspecified | Engine-side merge of aggregated sub-results with size caps |
| W-6 | Hard-coded numbers in the design but not in config | e.g. sample/coverage threshold, inclusion share, "60+ measures", seed | Violates owner rule "nothing hardcoded" | Add keys (list in 02 §C) |
| W-7 | Planner depends on pack declarations in generic mode | R16 as-of dims, R17 `combinable`, R18 proration are "pack declares" [SQP lines 41-44] | Packless held-out runs cannot satisfy them; they default to refuse or to wrong | Define generic defaults: R17 refuse-or-label, R16 "current attribution" label, R18 partial label |
| W-8 | Planner "ask the admin" (R9) | SQP:34 | Violates "no human step" | Evidence-ranked default path, labelled, question queued |
| W-9 | Cache/state and knowledge version | `conversation.cache_answers_until_refresh` | Cache key must include scope + knowledge version + label state | Already in S5; add test that label survives cache (M12) |
| W-10 | Single points of failure | One engine host, one SQLite store, one llama-server, machine-bound secrets | Mac mini failure loses secrets, chats, versions unless backups off-box | Off-box backup default; restore runbook; watchdog for llama-server |
| W-11 | Context budget not composed | `model.context_tokens` 16,384 vs `retrieval.context_tokens` 6,000 + typed-query schema + few-shot + conversation history | Silent truncation | Per-intent token budget table in config |
| W-12 | Faithfulness judge per sentence at runtime | ARCH §6 stage 14 | +N model calls per document answer; latency | Cheap NLI cross-encoder at runtime; LLM judge only in evaluation |
| W-13 | Stale parts of ARCHITECTURE.md (C4, C5, C19 "interview") and `engine_internals.png` | grep | Agent confusion | Mark superseded rows; delete C19 interview wording |

## 4. Software-engineering audit (what can be inspected today)

| Item | Finding | Label |
| --- | --- | --- |
| Code organisation / coupling | Not applicable: no product code. Scripts are single-file, deterministic, seeded. `make_variant.py` imports `generate_poc_data` and fails under `python3 -I` (needs script directory on path); works with plain `python3` as README states | PROVEN |
| Dependency management | No `pyproject.toml`/lock file; stack named in ADRs only (FastAPI, SQLAlchemy, SQLGlot, PySide6, llama.cpp, Playwright, BGE-M3). Licence/offline checks are PLANNED | PROVEN gap |
| Config | Strong; see 01 | PROVEN |
| Tests | None. Golden data and reference SQL exist. The golden expected values are generated by running the reference SQL on the same data, so they validate the engine against the SQL, not the SQL against reality; the Python cross-check in `build_golden.py` covers key figures only | PROVEN |
| Type safety / lint | Rules in CLAUDE.md (ruff, black, type hints) | PLANNED |
| Logging/monitoring | 3 keys; no metrics | PROVEN gap |
| Exception handling | "Errors shown: what, why, next step, Copy details" in rules | PLANNED |
| Security vulnerabilities | Spec level: see THREAT_MODEL; gaps S21 (injection via database text), feedback poisoning, `poc_reader` is `db_datareader` and can read `app_users` hashes (SQL L20921) | PROVEN |
| Technical debt | The spike code is called "may be thrown away" (SPIKE intro) but is the product core; plan for it to be kept | ASSUMED |

## 5. Agentic AI audit

| Aspect | Finding | Verdict |
| --- | --- | --- |
| Runtime agents | None. Router + fixed templates; model used for classify/rewrite, typed query, naming, explanation | Good, keep. Do not add a free agent loop |
| Build-time agents | Build agent (Sonnet), key agent, auditor | Reasonable; the key agent must be independent and validated (P0-1) |
| Tool permissions | Plan steps only from allow-listed tools; read-only; retrieved text is data | Good |
| Loop prevention | `answer.self_correction_rounds` 2; invalid JSON retried once | Good; add LLM-call budget per build and per answer |
| Memory/context | Conversation state per chat; retention config | Specify token budget (W-11) |
| Human approval | Optional exception list; admin edits versioned | Good; ratings must not self-promote (P1-10) |
| Token consumption | Unbudgeted for the build (consistency check = metrics x dimensions x windows x 2 calls) | Add budget and measure in A5 |
| Model fallback | Provider adapter, but no secondary model on failure/timeout | Add `model.fallback_*` or document "fail closed with message" |
| Audit logs | Plan, queries, version logged | Good; ensure log has no customer text unless enabled |
| Overengineering | HMAC + Ed25519 profile signing, plugin sandbox for first-party code, AST purity scanner, 23 components, 21 skills, 4-step protocol | Defer: signing, sandbox, purity AST (use a grep list in CI), 23 -> about 10 modules for v1 |

## 6. Alternatives challenged

| Decision | Alternative | Judgement |
| --- | --- | --- |
| Typed query + planner | Raw text-to-SQL with self-correction | Keep typed query. On-prem 14-32B raw SQL is the least reliable path (ARCH §11 own evidence). Fallback stays off |
| Build semantic model from scratch | Start from an existing semantic layer (Wren MDL, MetricFlow, Vanna) | Study, but local-only and licence rules apply; building the discovery part is the unique value; keep as research only |
| Dense 14-32B model | MoE model (about 30B total, 3B active) | Must be in the bake-off: an external benchmark shows 35B-A3B 4-bit at about 71 tok/s generation and 831 tok/s prompt processing vs a dense 27B 8-bit at 8 tok/s and 113 tok/s on a Mac mini M4 Pro [source: hardware-corner.net]. That is about 9x faster; latency target M8 is only realistic with MoE or heavy caching [ASSUMED transfer to the chosen models] |
| llama.cpp only | MLX runtime on Mac | Include as a second runtime in the spike; adapter already allows it |
| PySide6 desktop from shared folder | Local web UI served by the engine | Owner asked for a desktop app; keep, but "run from a shared folder without install" is fragile (PyInstaller one-folder, antivirus, Qt on locked-down Windows) [ASSUMED]; budget packaging time |
| SQL Server via SQLAlchemy "any dialect" | Support 2 dialects first | Spike covers SQL Server + SQLite only; promise "SQL Server first, others when tested" |
| Users from source table | App-owned users | P1-1 |
| Nightly full rebuild | Change-detection only | Rebuild affected tables only (ARCH §3.9 intent); make full rebuild manual |

## 7. Production-readiness view

| Concern | State |
| --- | --- |
| Deployment (Windows company machine) | Undefined; CPU-only 32B on Windows is slow [ASSUMED]; needs GPU or a MoE model; decide hardware by measurement |
| Backup/recovery | 3 config keys; secrets machine-bound; no restore test spec beyond E13 |
| AuthN/Z | Roles good; login (P1-1); per-user session tokens deferred to production |
| Multi-user | 2 concurrent model requests; capacity arithmetic in 04 §6 shows overload at peak |
| Data isolation | Strong spec (SQL, retrieval, value index, cache) [PLANNED]; no test yet |
| Observability | Weak |
| Cost | Local only; the cost is hardware and build effort |
| Versioning/migration | Knowledge versions yes; app/config migrations no |
