# 01 - Executive Architecture Assessment (audit v5)

**For the owner, in plain English (5 lines):**
1. Nothing that answers a question exists yet. The kit has very good test data and very detailed plans (about 39,000 words), but no working app code. I checked this myself.
2. What you asked for is the right product. It is not really "RAG", though: most of your questions are numbers, and numbers must come from SQL queries, not from searching text. The kit already knows this, but the name "auto-RAG" sets the wrong expectations.
3. "Fully automatic" is not realistic, and it should not be. The system proposes, and an admin approves what the data means. That is a good design. Call it "assisted setup", not "autonomous".
4. The plan is far too heavy for one non-technical owner working with AI coding agents. Do about a third of it, prove it works, then add the rest.
5. The next step (the 3-4 week "Plan B spike") is the right idea, but its rules contradict the project's own rulebook, and some of its pass marks cannot be measured as written. Fix both before any coding starts (about 1-2 days of document work).

---

## 1. Scope and method

- **Audited folder:** `/home/claude/CX_Knowledge_Assistant_Build_Kit` (kit v4.1, CHANGELOG.md line 3). Read: README, CLAUDE.md, HANDOFF_PROMPT, CHANGELOG, all of `docs/` (PRD, ARCHITECTURE, ADR-001, SEMANTIC_QUERY_PLANNER, DOMAIN_PACK_CONTRACT, PLUGIN_SECURITY_MODEL, DIAGNOSTIC_VALIDATION, COMPANY_PROFILE_SPEC, EVALUATION, THREAT_MODEL, backlog, PHASE_0, PLAN_B_SPIKE_SPEC, FINAL_REVIEW, REVIEW-v3, reviews/), config, domain packs, poc, skills and the mockup.
- **No project file was modified.** The generators were run on a copy at `/tmp/kitcopy`.
- **Evidence tags:** **PROVEN** (a file and line, or a command I ran in this session and its output), **ASSUMED** (reasoned or external, not measured here), **PLANNED** (written in the kit, not built).

## 2. What actually exists (fact base)

| Claim | Evidence | Tag |
| --- | --- | --- |
| No engine or application code exists | `find . -name '*.py'` lists only 5 files: 4 generators and `poc/mock_website/mock_intranet.py`. `ls -d engine desktop tests vendor tools` gives "No such file or directory" for all 5 folders. The kit has 79 files. | **PROVEN** |
| No work has been recorded | `docs/worklog.md` and `docs/uat-results.md` hold only header rows (printed with `cat`) | **PROVEN** |
| The spec volume is large | `wc -w` over docs, README and CLAUDE.md = 39,148 words; 70 backlog tickets (`grep -o '^\| P[0-9]-' docs/backlog.md \| wc -l` gives 70); 117 config keys; 23 components; 21 skills; E1-E16; S1-S18; R1-R19 | **PROVEN** |
| The test data is deterministic and reproducible | All 4 generators re-run in a copy. All 10 generated text outputs are byte-identical to the shipped ones (`cmp`). `make_variant.py` prints "26 golden SQL queries give identical results on both schemas" | **PROVEN** |
| The golden answers match their reference SQL | My script ran 26 reference queries on both SQLite copies: 0 errors, variant rows identical, 45 values checked against `reference_result`, 0 mismatches | **PROVEN** |
| The planner "traps" are real | Recomputed: SL 64.4% (ratio of sums) vs 76.1% (average of interval ratios); fan-out 17,880 / 336 vs 1,192 / 7; backlog 13,702 (summed) vs 2,884 (last value); 38 sample rows; logged-in 8.53 average / 409.5 agent-half-hours; voice SL 81.0% vs 81.4% | **PROVEN** |
| The WFM maths in the pack is correct | My own Erlang C implementation reproduces all 3 reference vectors exactly (21 / 82.63 / 16.05; 60 / 92.27 / 4.22; 8 / 89.52 / 15.48). The four-term driver decomposition on P1-P4 reproduces every value in `plugins/SPEC.md` lines 44-47 | **PROVEN** |
| Config is internally consistent | Script: schema 117 keys = default 117 keys; 0 missing, 0 extra, 0 default mismatches, 0 out of range or enum; all `poc_test.yaml` keys exist; every key has a screen and help text; 0 doc-referenced config keys missing from the schema | **PROVEN** |
| All YAML parses; the T-SQL parses | `yaml.safe_load` gives OK for all 11 YAML files. SQLGlot 30.40.0 (T-SQL dialect) parses the 3 load scripts (71 / 67 / 12 statements, 0 errors; permission statements fall back to generic commands) and the 52 reference queries (all SELECT) | **PROVEN** |
| The reference SQL "runs unchanged on SQL Server" | Header of `reference_sql.sql` line 2. Never executed on SQL Server; only parsed | **ASSUMED** |
| A local model can do the job on a Mac mini | No model was run; no bake-off result exists | **ASSUMED** |

## 3. Independent reconstruction of the architecture (from the files, before reading the PRD's own story)

From the code that exists (data) and the specs (everything else), the intended system is:

1. **Structured path (about 90% of the value):** SQL Server connector → schema discovery and profiling → a semantic model (facts, measures with additivity, dimensions, relationships with cardinality and trust) mapped onto a domain pack → a planner (R1-R19) → parameterised SQL → numbers → the LLM writes the explanation. The LLM only classifies the question (v3.2) or fills a typed query request (Plan B, PLANNED).
2. **Diagnosis path:** pack plugins (Erlang C, four-term utilisation decomposition, backlog flow) produce ranked "contributing drivers" with claim levels.
3. **Text path:** document parsing, Arabic normalisation, BGE-M3 embeddings, LanceDB hybrid search. Also interaction-notes search and a Web Reader (Playwright) for intranet pages and report exports.
4. **Platform:** FastAPI engine, llama.cpp runtime, PySide6 desktop app, SQLite knowledge store, APScheduler refresh, versioned knowledge with an evaluation gate and rollback.

**Comparison with the PRD:** the PRD's own text agrees that this is a semantic layer plus diagnosis, not RAG (`docs/PRD.md` line 71: "Plain RAG works for documents but not for numbers"). Yet the PRD goal still says "Automate the whole retrieval-augmented generation (RAG) flow" (line 59). The product is a **governed natural-language analytics assistant with a small document-search side**. **PROVEN** (text). The framing problem is in naming and expectations, not in the core design.

## 4. Assessment by dimension

| Dimension | Score /10 | One-line reason |
| --- | --- | --- |
| A. PRD (is it the right product?) | 7 | The right problem and the right non-negotiables. "Autonomous", "any industry" and "RAG" overpromise. |
| B. Architecture | 6 | The numeric core is sound and the planner rules are excellent. Too many components for the stage; deployment platform not settled. |
| C. RAG lifecycle (document and web side) | 3 | Mostly unspecified: no corpus, no chunking policy, no reranking, no context or answer-faithfulness design, no document-level access model (see 04). |
| D. Agentic design | 7 | Deterministic plans with no free agent loop is correct for numbers. The Plan B query-request design is right but not yet written into the PRD. |
| E. Software engineering | 2 | No code. The work process (4-step protocol per ticket, 21 skills) is heavier than the build it governs. |
| F. Production readiness | 1 | Nothing runs. Platform, licensing, credentials and IT integration are open. |

## 5. What is GOOD and must be kept

All **PROVEN** by file or by command in this session:
- **"Numbers from data, never from the model"** (CLAUDE.md line 17) and **read-only sources**. This is the right centre of the product.
- **Planner rules R1-R8, R13, R17-R19** (`SEMANTIC_QUERY_PLANNER.md` lines 24-44). Every measured trap reproduces exactly on the data, so the rules protect against real errors.
- **Trust levels and refuse-when-unsure** (`PRD.md` lines 264-276).
- **Deterministic golden data with planted problems**: reproducible, with matching reference SQL, plus a variant database that genuinely tests renaming (0 of 108 variant column names equal a pack field name, vs 23 of 108 on CC_POC).
- **Correct WFM maths**: Erlang C is limited to voice, there is an exact decomposition, and the doc admits Erlang C's poor fit under overload (`DIAGNOSTIC_VALIDATION.md` §2-3).
- **Config discipline**: 117 keys, all consistent, with help text and production-safe defaults separated from the test profile.
- **The Plan B decision itself**: test the riskiest assumptions before building more.

## 6. What is weak (headline)

1. **P0: Governance conflict.** The rulebook the AI agent must obey (CLAUDE.md) still mandates the v3.2 design and Phase 0. It never mentions Plan B. The spike breaks at least 4 "non-negotiable" rules (see 02, G-01). **PROVEN**
2. **P0: The spike pass marks are partly unmeasurable or can be gamed** (M1 has no answer-rate floor, M3 has no unit and no answer key, M4 relies on YAML editing, M6 has a count inconsistency, the go rule says "most others pass"). **PROVEN** (spec lines 51, 62-69, 89)
3. **P0: The "RAG" half has no test material.** There are 0 documents in the kit and 0 golden questions about documents. The interaction notes contain only 11 distinct texts per language. **PROVEN**
4. **P1: Overengineering for this owner and stage.** HMAC/Ed25519, a plugin sandbox for first-party code, an AST purity scanner, 117 settings screens, a 4-agent protocol per ticket. **PROVEN** (counts); the value judgement is reasoned.
5. **P1: Platform reality is unresolved.** SQL Server on Apple silicon runs only under x86 emulation, Azure SQL Edge is retired, and the production engine is likely a Windows PC without the Mac's GPU. **PROVEN** (web source) / **ASSUMED** (company PC spec).
6. **P1: Credential handling for the Web Reader is risky as specified.** It uses admin credentials, recorded login replay, and session cookies kept for 7 days. The schema flags only 1 key as secret. **PROVEN** (schema lines 24, 27, 39, 49)
7. **P1: Local-LLM accuracy and latency are completely unmeasured.** **ASSUMED**

## 7. Verdict (short)

**APPROVED WITH CONDITIONS, for the Plan B spike only.** The full v3.2 nine-phase build is **not approved** as specified. The conditions are in `07_Final_Verdict.md`. In short: reconcile the rulebook, fix the pass marks, choose a realistic "unseen" test database, settle the SQL Server host, and cut the deferred scope explicitly.
