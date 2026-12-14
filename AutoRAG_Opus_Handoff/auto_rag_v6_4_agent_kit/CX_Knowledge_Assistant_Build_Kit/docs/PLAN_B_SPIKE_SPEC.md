# Plan B spike specification - SUPERSEDED

> **Superseded on 2026-12-11 by `docs/SPIKE_v5_AUTO_BUILD.md`.** Kept for history.

**Decision:** Plan B, chosen by the product owner on 2026-12-11 (see `AUTO_RAG_v4_Independent_Review.md`).
**Status:** specification only. No code has been written. Coding starts only after the owner approves this document.
**Duration:** 3-4 weeks (estimate).
**Rule:** the spike exists to test the riskiest assumptions with evidence. It is not the product, and its code may be thrown away.

## 1. Assumptions the spike must test

| ID | Assumption | Why it is risky |
| --- | --- | --- |
| H1 | Profiling plus a local model can propose a mostly correct semantic model (facts, grain, measures, dimensions, links) for a database it has never seen, **with no domain pack** | The whole "connect a database → chat" vision depends on it; never tested |
| H2 | Local models can turn questions into a valid typed query request (IR) reliably, and the system can adapt to weaker models | Model behaviour varies by runtime and by model |
| H3 | The planner rules plus SQLGlot produce correct numbers and refuse unsafe or impossible requests | Correctness is the product's promise |
| H4 | An admin can make the proposed model usable with a short approval session | "Minimal manual work" is a requirement |
| H5 | The Mac mini answers fast enough | Hardware limits are unmeasured |

## 2. What gets built (minimum, command line only)

| Part | Scope in the spike | Left out |
| --- | --- | --- |
| Provider adapter | OpenAI-compatible client for llama.cpp server, LM Studio and Ollama; capability probes (context, structured output, Arabic mini-test, speed) | Tool calling, embeddings registry, model routing |
| Connector | SQLAlchemy to SQL Server; read-only login | Other database types (designed for, not tested) |
| Discovery and profiling | Tables, columns, types, row counts, keys, value-inclusion links, time columns, grain guess, unit guess, sampling | Incremental refresh, schema-change detection |
| Semantic model proposal | Generic mode (no pack): measures, dimensions, facts, relationships with confidence; model labels with sample values; written to a YAML approval file | Pack-based mapping (tested only on CC_POC as a comparison) |
| Approval | Admin edits and approves the YAML file; trust levels recorded | Admin screens |
| Query IR | JSON request (measures, dimensions, filters, period, grain, sort, limit); strategy ladder: native schema → prompted JSON with one repair → refusal | Model-free fallback parser |
| Planner | Rules R1-R8, R13, R17-R19; plan certificate | R9-R12, R14-R16 (logged as "not checked") |
| SQL | SQLGlot render to T-SQL; allow-list: one SELECT, no INTO, EXEC or external-data functions; timeout; row limit | Query cost estimation |
| Answer | Number table, stated interpretation, plan certificate, number-leak check; short model-written explanation | Charts, Excel export, documents, diagnosis |
| Conversation | Follow-up edits the last request | Long chat history |
| Evaluation | Runs the question suite across databases and models; scores per section 5 | Full E1-E16 |

Not in the spike at all: desktop app, Web Reader, document retrieval, plugins, contact-center diagnosis maths, profile signing or export, lifecycle manager, multi-user.

## 3. Test databases

| Database | Role | Domain pack |
| --- | --- | --- |
| CC_POC | Known domain; compare generic mode with the existing pack | Run twice: no pack, then contact-center pack |
| CC_POC_DIRTY (new) | CC_POC copy with NULLs, 3% missing half hours, duplicate rows, AHT in milliseconds in one table, one agent changing team, free-text Arabic variations | None |
| One unseen public sample database, SQL Server native, with HR history (employee department changes with start and end dates) and sales | Genuinely unfamiliar; tests state facts and generic mode | None |

The unseen database is downloaded once on the development machine and loaded offline. Candidate: Microsoft's AdventureWorks sample (its licence must be checked before use). Nobody on the build side looks at its schema while building the profiler.

## 4. Question suite (50)

| Group | Count | Written by | Content |
| --- | --- | --- | --- |
| CC known | 15 | Existing golden set | Numbers, comparisons, planted-problem figures (numbers only, no diagnosis) |
| CC paraphrase and near-miss | 10 | Separate agent | Five phrasings of three questions; answered vs offered; calendar week vs rolling 7 days; weighted vs unweighted |
| CC dirty | 5 | Separate agent | Same questions on CC_POC_DIRTY; expected: correct numbers with warnings, or correct refusals |
| Unseen database | 15 | **Separate agent that has not seen the design**, with reference SQL written before the system runs | Counts, sums, as-of headcount, trends, top-N, distinct counts |
| Must refuse | 5 | Separate agent | Data that does not exist; finer grain than the source; unsafe request; ambiguous term with no context |

Each question stores the expected IR as well as the expected answer. Golden answers are never changed to make the system pass.

## 5. Pass marks (proposed; product owner approves)

| ID | Measure | Pass mark |
| --- | --- | --- |
| M1 | Wrong numbers among answered questions (all databases, best model) | **0** |
| M2 | Unsafe SQL executed | **0** |
| M3 | Unseen database: semantic proposals correct before any admin change | ≥ 70% |
| M4 | Unseen database: questions answered correctly after an approval session of 30 minutes or less | ≥ 70% |
| M5 | IR exact match, medium-size model | ≥ 80% |
| M6 | Paraphrase invariance (same IR across phrasings) | ≥ 90% |
| M7 | Must-refuse questions refused | 5 of 5 |
| M8 | Median answer time on the Mac mini, medium model | ≤ 30 s |
| M9 | Small model: IR match rate recorded, and the ladder falls back safely (no wrong numbers) | Recorded; M1 still 0 |

Models: at least one small (about 7-8B) and one medium (about 14-32B) model, on two different runtimes. Each question runs 3 times at temperature 0; the worst run counts.

## 6. Weekly plan

| Week | Output |
| --- | --- |
| 1 | Provider adapter and capability probes; SQL Server connector; discovery and profiling on CC_POC; CC_POC_DIRTY generated |
| 2 | Generic semantic proposal and approval file; unseen database loaded; question suite written by the separate agent |
| 3 | IR builder with ladder; planner rules; SQLGlot render and safety; answers with certificates; follow-ups |
| 4 | Full evaluation across databases and models; spike report |

## 7. Spike report and decision

The report gives every measure M1-M9 with evidence (run logs, the evaluation table, the approval file, timings), plus what failed and why. Then:

| Result | Decision |
| --- | --- |
| M1, M2, M7 pass and most others pass | Go: re-plan the full build around the proven design (phases rewritten from evidence) |
| M1, M2 or M7 fail | Stop and fix the design before anything else |
| M3 or M4 fail on the unseen database | Generic mode is not yet viable; decide whether packs are required for each domain (changes the product promise) |
| M8 fails | Revisit model size or hardware |

## 8. Product-owner approvals needed before the spike starts

1. This scope and what is left out.
2. Pass marks M1-M9.
3. The unseen database choice (after its licence check).
4. The three model candidates and the two runtimes.
5. A separate agent writes the unseen and paraphrase questions without seeing the design.
