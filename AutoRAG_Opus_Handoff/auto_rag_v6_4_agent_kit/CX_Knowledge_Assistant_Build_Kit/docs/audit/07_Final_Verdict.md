# 07 - Final Verdict (audit v5)

**For the owner, in plain English (5 lines):**
1. **Is it the right product?** Yes, with three honest rewordings: a data assistant plus document search (not "RAG"), assisted setup with approvals (not "autonomous"), and other contact centers first (not "any industry" yet).
2. **Is it the right way to build it?** The core idea is right; the amount of planning and machinery is not. Cut about two thirds of the scope for now.
3. **Is the next step right?** Yes, run the spike, but only after a 1-2 day fix of the rulebook and the pass marks.
4. **What is solid:** the test data, the expected answers, the WFM maths and the safety rules for numbers. I re-ran and re-checked them; they are correct.
5. **Verdict:** APPROVED WITH CONDITIONS for the spike only. The full original build plan is not approved as written.

---

## Verdict

**APPROVED WITH CONDITIONS: the Plan B spike (`docs/PLAN_B_SPIKE_SPEC.md`) may start once conditions C1-C6 are met.**
**REJECTED as specified: the v3.2 nine-phase build** (`docs/backlog.md`, `docs/PHASE_0_EXECUTION_PLAN.md`). It is already on hold. It must be re-planned from the spike report along the lines of `06_Revised_Development_Roadmap.md`, not resumed as is.

## Conditions for approval

| # | Condition | Evidence that it is met |
| --- | --- | --- |
| C1 | CLAUDE.md gains a "spike mode" section that replaces or suspends rules 3, 7, 10, 12 and 14 for the spike; HANDOFF_PROMPT line 16 is fixed; ADR-002 records SQLAlchemy + SQLGlot + the provider adapter | A fresh agent asked to list conflicts between HANDOFF, CLAUDE.md, PRD and the spike spec finds none |
| C2 | Spike pass marks are replaced by the corrected table (06 §2): M10 answer-rate floor, defined M3 with a pre-written answer key, M6 counts fixed, pre-named models, hard vs soft rule | Owner-approved table inside the spike spec |
| C3 | Test databases: add a structurally different CC database; use AdventureWorks (or similar) only with renamed identifiers; expected semantic models and IRs frozen before any run | Hash of the frozen answer files recorded in the worklog |
| C4 | SQL Server for the spike runs on a Windows PC or VM, not emulated on the Mac mini | Runbook names the host; M8 measured with the DB off-box |
| C5 | The deferred list (03 §3, 06 §1) is accepted by the owner, and specification work is frozen until the spike report | Owner sign-off line in CHANGELOG |
| C6 | The kit is placed under git before code starts | `git log` shows the baseline commit |

## Answers to the owner's two questions

**1. "Is what I specified the right product?"** Mostly yes.

| Element | Verdict |
| --- | --- |
| Local LLM + SQL by connection string + pick tables + interview + chat | Right |
| Numbers from data only; refuse when unsure; read-only | Right; the most important rule |
| Daily refresh + Refresh now | Right, but note that numbers are always live. "Refresh" mainly means schema-drift checks, document re-indexing and the evaluation gate |
| Roles limit data; own chats; 1-5 ratings; SQL users table login | Right; specify the ratings loop and the users-table security pattern |
| "Auto-RAG" | Re-frame: semantic-layer Q&A + document search |
| "Autonomous" knowledge building | Re-frame: automatic proposals, human approval. Measure the approval effort |
| Reusable for other industries without rebuilding | Long-term goal; promise "other contact centers" first |
| Intranet scraping with admin credentials | Change to dedicated read-only service accounts; defer path recording; start with exported files |
| Mac mini POC on dummy data | Right for the model; wrong host for SQL Server |

**2. "Is this the right way to build it?"** The **design principles are right**. The **delivery approach is not yet**: 39,148 words, 70 tickets, 117 settings and 0 lines of product code (all PROVEN). Plan B corrects the order. This audit corrects the spike's instructions and measures.

## What is solid and must be kept (PROVEN in this session)

- Deterministic generators: re-running all 4 reproduced 10/10 outputs byte-identically.
- Golden answers: 26 reference queries, 45 values checked, 0 mismatches; the variant database gives identical results.
- Planner traps reproduce exactly (64.4 vs 76.1; 1,192/7 vs 17,880/336; 2,884 vs 13,702; 8.53/409.5; 81.0 vs 81.4).
- WFM maths: Erlang C vectors and the P1-P4 decomposition reproduce exactly from my own independent code.
- Config: 117/117 keys consistent across schema, default and profile; every key documented.
- The pack's definitions file is valid YAML with 52 KPIs and 57 standard fields as claimed.
- The variant database is a genuine renaming test (0/108 column names match pack field names).

## Top weaknesses (PROVEN unless marked)

1. No product code; no executed product test.
2. Governing documents contradict the chosen next step.
3. Spike pass marks can be gamed or are undefined.
4. The document and web "RAG" side has no corpus, no questions and no policies (6 of 16 lifecycle stages missing).
5. Test data too clean (0 NULLs, 0 duplicates, full coverage, 11 distinct notes per language).
6. Overengineered security and process for the current stage.
7. Platform: SQL Server cannot run natively on the Mac; production hardware undecided.
8. Credential handling for the web and the users table is under-specified (the schema flags only `client_token` as secret).
9. Local-model accuracy and latency unmeasured (ASSUMED risk).

## Gatekeeper note

From here on this role reviews: (a) the C1-C6 changes before spike coding starts; (b) the spike report at G-Spike; (c) the MVP-1 gate. Approval at each gate requires executed evidence (test output, logs, timings), not documents.
