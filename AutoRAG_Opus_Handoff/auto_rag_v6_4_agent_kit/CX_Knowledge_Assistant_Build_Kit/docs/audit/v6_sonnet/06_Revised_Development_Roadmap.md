# 06 - Revised Development Roadmap (audit v6)

**For the owner, in plain English (5 lines):**
1. Do not start with a 10-week all-in spike. Start with two weeks of paperwork and test-making, then a 3-week test of the cheapest, most decisive part (finding structure with no AI model).
2. Each step has a stop-or-go gate that I (the auditor) review and you sign. If a gate fails, you lose weeks, not months.
3. Your own work: approve scope, install SQL Server on a Windows machine, buy hardware only after the model test, and sign each gate.
4. Realistic total to a first pilot-ready core: about 16-20 weeks of AI-agent building, plus pilot time. These durations are my estimate (ASSUMED), not measured.
5. Production (Windows, many users, backups) comes last and needs a hardware decision made from measurements.

All durations ASSUMED. Dependencies and prerequisites are binding; gates need executed evidence (test output, timings), not documents.

## Phase 0 - Foundation (weeks 0-2)

| Work | Prerequisite | Output / gate G0 |
| --- | --- | --- |
| Apply P0-1, P0-2 and P1 document corrections (05 §B); one consistency script (counts, keys, stale terms) run at each gate | This audit | Corrected SPIKE, ARCH, PRD, CLAUDE, HANDOFF, schema; script output pasted in worklog |
| Setup checklist and unavoidable-inputs table; claim wording ("validated on N databases") | Owner decision D1 | PRD section |
| Key agent (separate, outside workspace) builds 3 held-out DBs (incl. one messy/wide) + CC_POC_DIRTY (with rounding noise, planted coincidences, injection note) + keys by two authors; hashes recorded | Owner approves SPIKE §10 | Key hashes in git and worklog |
| Evaluation harness built first, with the three dummy systems (refuse-all, oracle, naive text-to-SQL) | Keys | Harness self-test passes: dummies score as expected |
| Model bake-off on the target Mac: one dense and one MoE, llama.cpp and MLX; measure prefill, generation, memory, Arabic typed-query samples, concurrency | Mac mini (or any 48 GB Apple silicon) | Table: tokens/s, latency per call, memory; choice recorded |
| SQL Server on a Windows PC/VM (Developer edition) loaded with CC_POC, VARIANT, RETAIL; read-only login | Owner or IT | README step 4 results match golden |

## Phase 1 - Core MVP kill test: deterministic structure (weeks 3-5, gate G1)

Build only: connectors (SQLAlchemy: SQL Server + SQLite), catalog, push-down profiling, sensitivity profiling, grain/join/identity/stock/sample detection, additivity default "do not sum", tolerance with rounding, structural verification tier. **No LLM.**
Gate G1 (kill criteria): on all 7 databases, held-out additivity errors = 0; join and grain F1 >= 0.6 on held-out (reported with bounds); no planted coincidence reaches the unlabelled tier; scale DB profile within the load limits. Fail -> fix generic rules or narrow the promise before spending LLM time.

## Phase 2 - RAG engine for data (weeks 6-10, gate G2)

Provider adapter + probes; LLM naming/adjudication with decision cache; metric synthesis; definitions from views/report SQL; knowledge cards, value index with scope, hybrid retrieval; typed-query schema (frozen in week 0), planner R1-R19, SQLGlot render, certificates, code-rendered labels with <= 2 alternatives, follow-ups; safety tests QP-01..18, S19, S21, S22.
Dependencies: G1; bake-off choice; frozen typed-query schema.
Gate G2: dev sets: M1 0, M2 0 (+20 adversarial fixtures), M7 5/5, M12 100%, M10 >= 85%; M5/M6; latency M8 on both models; build time A5 including the consistency check.

## Phase 3 - Held-out scoring and "autonomy" evidence (weeks 11-14, gate G3 = Spike A gate)

Consistency check, exception list, publish gate, A6 repeatability. Held-out scored runs under the firewall (max 2 cycles). With/without documents and report SQL. Human-step run (<= 10 answers). Report with Wilson bounds and the claim table. Auditor reviews; owner decides go/stop.
Decision table in SPIKE §8 applies unchanged; add W (why) mark.

## Phase 4 - Documents, why, web inputs (weeks 15-19, Spike B and extension)

Document corpus and labels (key agent), 16-stage lifecycle, authoritative folder, poisoning/conflict tests (D1-D3), faithfulness via NLI at runtime, Arabic recall; generic why decompositions (W mark); fallback arm measured separately (stays off). Web Reader only after G3, with service accounts, placeholder recordings, injection fixture.

## Phase 5 - Evaluation and optimisation (overlaps Phase 4)

Schema-linking recall, retrieval ablations (rerank on/off, chunk size), prompt/few-shot tuning on dev only, model swap tests (UAT-15), regression suite of closed-period answers, drift/refresh (E12), rollback (E13).

## Phase 6 - Product build and production readiness (after G3 and G4)

| Work | Prerequisite |
| --- | --- |
| App-owned users, roles, per-user sessions, TLS, audit log | Phase 2 |
| Desktop app and admin console (mockup redrawn: Connect, Choose, Build, Build report, Setup checklist, Health) | Phase 3 passed |
| Packaging: engine installer, PyInstaller app, offline install; test on a locked-down Windows PC | Hardware decision |
| Backup/restore drill on a second machine; secrets re-entry runbook; schema_version and migrations | Phase 6 design |
| Observability: per-stage latency, token and call counts, cache hits | Phase 2 |
| Capacity test on the production machine class (10-50 users); decide GPU or MoE | Bake-off data |
| Shadow build on the owner's real schema (metadata first, then data in company), then UAT-01..24 | IT approval, read-only account, data-protection note |
| Pilot with 5-10 users, ratings review loop (signal only) | All above |

## Dependency summary

Keys and harness -> everything scored. Bake-off -> hardware purchase and M8/A5 targets. Typed-query schema freeze -> M5 keys. Local user store -> roles -> chat for non-admins. Structural verification (P0-2) -> labels -> M12. Held-out firewall (P0-1) -> any "any industry" statement. Real-schema shadow build -> production claim.

## What the owner does at each gate

G0: approve scope, sign key hashes. G1: read the one-page kill-test result (pass/fail table, plain English). G2: watch a live demo on dev data: ask 10 questions including a refusal. G3: decide go/stop with the auditor's report. G4: pilot readiness after real-schema shadow build.
