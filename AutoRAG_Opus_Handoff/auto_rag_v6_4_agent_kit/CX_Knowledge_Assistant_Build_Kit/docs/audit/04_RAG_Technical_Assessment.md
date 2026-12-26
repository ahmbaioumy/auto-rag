# 04 - RAG Technical Assessment (audit v5)

**For the owner, in plain English (5 lines):**
1. For numbers, "RAG" (searching text and pasting it to the AI) is the wrong tool. Your design correctly uses SQL for numbers. That part is "text-to-query", not RAG.
2. RAG is right for SOPs, target sheets, customer notes and intranet pages. That side is mostly unplanned: no test documents, no test questions, and no rules for how text is split, ranked and checked.
3. "Self-building knowledge" really means: the system proposes, the admin approves, and data stays live. That is the safe way, and you should expect a setup session, not zero work.
4. A local model on a Mac mini can probably fill in structured requests well enough, but nobody has measured it yet. The spike must measure it.
5. The spike is the right next step once its pass marks are tightened so they cannot be passed by refusing everything.

---

## 1. Is "RAG" the right frame? (challenge 1)

**Finding R-01 (P1, PROVEN by data and files).** The question mix in the kit is overwhelmingly numeric:

- Golden set: 36 questions. KPI 14, WFM 6, Root cause 5, Interactions 2, Web Reader 2, Behaviour 2, Text (Arabic) 1, Text 1, Access 1, Mixed 1, Language 1 (command: `collections.Counter` over the CSV).
- At least 27 of 36 need SQL aggregation. **0 of 36** ask about a document (SOP or target sheet).
- The PRD itself says plain RAG fails for numbers (`PRD.md` line 71).

**Correct frame:** a **semantic layer with natural-language query (NL → typed IR → planner → SQL)** is the primary engine. **Retrieval** is a secondary engine for (a) documents, (b) interaction-notes themes, (c) schema linking (finding the right tables and columns in large schemas), and (d) web pages. A thin router chooses between them. This matches the v4 review §5 and is the right architecture. **Do not** embed SQL rows.

Why this matters for the owner: if the project is judged as "RAG", effort flows to embeddings and vector stores, which are not the hard part. The hard part is getting the IR and the semantic model right.

## 2. The 16-stage RAG lifecycle: coverage (challenge 2)

Status: **S** = specified with acceptance tests; **P** = partly specified (mentioned, no policy or tests); **M** = missing. No stage is implemented (PROVEN: no code).

| # | Stage | Document / web side | SQL / semantic side | Evidence |
| --- | --- | --- | --- | --- |
| 1 | Source connection and access | P (watched folder, upload, Web Reader) | S (connector, read-only, allow-list) | PRD lines 240, 335-347; S2 |
| 2 | Ingestion and change detection | P (file hash; web schedule) | S (schema snapshot, watermark) | PRD lines 284-287 |
| 3 | Parsing and extraction (incl. tables, scanned PDFs) | P (pdf/docx/xlsx/txt; **no OCR**; HTML tables to rows) | n/a | ARCHITECTURE C7 ("no OCR in POC") |
| 4 | Cleaning and normalisation | P (Arabic normalisation rules listed) | P (unit detection only in spike) | rag-pipeline skill line 9 |
| 5 | Chunking strategy | **M** (no size, overlap, structure or table-aware policy; no config key) | n/a | grep "chunk_size\|overlap" finds no RAG config key |
| 6 | Metadata and access tags | P (source, page, modified time) / **M** (how a document gets a role scope) | S (role scope column in SQL) | rag-pipeline skill line 8; THREAT S4 says "scope filter" but no doc-to-scope rule exists |
| 7 | Embedding | P (BGE-M3, local) | P (schema linking embeddings: spike excludes) | ADR-001 line 15 |
| 8 | Indexing and storage | P (LanceDB, per knowledge version) | S (SQLite registry) | ADR-001 line 16 |
| 9 | Query understanding and rewriting | P (intent classes) | S/P (IR in spike; v3.2 intent only) | PRD line 299; spike line 27 |
| 10 | Retrieval (hybrid) | P ("keyword + vector", no weights, no k) | n/a | ARCHITECTURE C8 |
| 11 | Reranking | **M** | n/a | grep "rerank" finds only the auditor's own agent file |
| 12 | Context assembly and prompt budgeting | **M** (no token budget, no dedup, no ordering, no quote rules) | P (only results go to the model) | `model.context_tokens` 16,384 (schema line 77) but no allocation |
| 13 | Generation with citations | P ("returns citations") | S (plan certificate, evidence panel) | C13; R12 |
| 14 | Grounding and verification | **M for text claims** (v4 review §8 notes non-numeric claims are not checked) | S (number-leak check, recompute) | ARCHITECTURE C12 test |
| 15 | Evaluation | P (recall@5 only: E4, E5; test sets "built in Phase 4"; no faithfulness or answer-correctness metric) | S (E6, E7, E16; spike M1-M9) | EVALUATION.md lines 12-13 |
| 16 | Feedback, refresh and observability | P (ratings, versions, health page; no retrieval logs or drift metrics) | P | PRD lines 384, 293 |

**Score:** the document side has 0 S, 10 P and 6 M of 16 stages. The SQL side is specified for its relevant stages.
**Finding R-02 (P1, PROVEN):** the "RAG" half of the product is at concept level. Before any document code: write a chunking and context policy, a document-to-role-scope rule, a reranking decision (local cross-encoder or none, measured), a faithfulness check for text answers (each sentence supported by a cited passage), and a test corpus (02, G-05).

**Finding R-03 (P1, PROVEN):** the notes data cannot test text retrieval. There are 11 distinct `notes_text` values per language over 1,680 rows (SQL: `count(distinct notes_text)` grouped by language = 11 / 11). Any retrieval method will look perfect on it. Generate varied notes (dialect, misspellings, code-switching Arabic and English, long notes) before E5 means anything.

**Finding R-04 (P2, ASSUMED):** web pages are a mix of numbers (report tables, CSV exports) and text (incidents). Numbers from web exports should be **landed as tables** and go through the semantic layer. Only page text should be indexed for retrieval. The PRD does not state this split; the B4 / UAT-21 mixed-source tests implicitly need it.

## 3. Is "autonomous" knowledge building real? (challenge 3)

| Step | Automatic? | Evidence |
| --- | --- | --- |
| Discover tables, columns, row counts, ranges | Yes (planned) | PRD line 200 |
| Propose grain, keys, links, meanings | Yes, as proposals with confidence | PRD lines 202-203; spike line 25 |
| Make a meaning usable for numbers | **No: admin approval** (or a validation against a trusted figure) | PRD lines 266-276; CLAUDE.md rule 8 |
| Define KPIs and targets | Pack defaults + admin confirmation | PRD line 168 |
| Daily refresh | Data: not needed (numbers are live SQL); schema drift: detect, then demote and re-ask; documents: re-index automatically | PRD lines 230-240, 284-290 |
| Improve from ratings | Admin correction | PRD line 412 |

**Verdict (PROVEN from the spec text):** it is an **approval-gated, assisted** workflow. The word "autonomous" is inaccurate. This is a **strength, not a defect**: an autonomous semantic layer would publish wrong KPI definitions silently. What the owner should demand instead is **low approval effort**: pack-driven defaults, blocking-items-first ordering (already in config `interview.ask_blocking_items_first`), bulk-accept for high-confidence items, and a measured time budget (02, G-03).

Note: in the spike, approval means **editing a YAML file** (spike line 26). CLAUDE.md rule 5 (line 19) calls any file edit by the admin a defect. The spike therefore **cannot measure H4** ("an admin can make the model usable with a short approval session") for this owner. It measures an engineer's editing time. **PROVEN** contradiction; see §5.

## 4. Local LLM feasibility on a Mac mini (challenge 5)

| Question | Assessment | Tag |
| --- | --- | --- |
| Can a 7-8B model fill a small JSON IR for clean questions? | Likely yes with schema-constrained decoding; weaker on paraphrases, multi-filter, comparisons and Arabic terms | ASSUMED |
| Can a 14-32B model reach M5 ≥ 80% exact IR match? | Plausible when the prompt holds a **short-listed** schema and glossary; not plausible if the full semantic model is in the prompt for large databases | ASSUMED |
| Latency | Prefill dominates: an IR prompt of about 3-6k tokens (schema, glossary, IR schema, few-shot examples) plus about 300 output tokens. On M-series hardware with a 14B Q4 model this is likely 10-25 s; with 32B, likely 25-60 s; a cold load adds tens of seconds. Prompt-prefix caching in llama.cpp lowers this a lot | ASSUMED (not measured) |
| Two model calls per question (IR + explanation) | Doubles generation time; the explanation could be templated for simple answers (no LLM) | ASSUMED |
| Concurrency | `max_concurrent_requests` 2 (schema line 79); 10-50 users → queue | PROVEN (config) / ASSUMED (impact) |
| Arabic | Questions are in English (PRD line 362); Arabic matters for glossary terms and notes. Lower risk than assumed for the IR, higher for notes summaries | ASSUMED |
| Default context 16,384 tokens | Enough for IR with schema linking; not enough to paste a large schema | PROVEN (config) / ASSUMED |

**Recommendations:** (1) a **deterministic fast path**: a glossary and rule parser for the 20 most common question shapes ("SL for X yesterday") that skips the LLM entirely. It is cheap, instant and testable, and it also serves as the ladder's last rung (v4 review §3). (2) Cache the static prompt prefix. (3) Template the explanation for single-number answers. (4) Measure the p90, not just the median.

## 5. Plan B spike: right next step? Are the pass marks measurable? (challenge 6)

**Right step:** yes. It tests H1-H5 on the command line before any UI or security work. It writes throwaway code, uses an independent question author, counts the worst of 3 runs, and has hard stop rules (M1, M2, M7). **PROVEN** (spike lines 6, 53, 72, 87-92).

**Problems (all PROVEN from `docs/PLAN_B_SPIKE_SPEC.md`):**

| # | Issue | Line | Fix |
| --- | --- | --- | --- |
| S-1 | **M1 = 0 wrong among answered** can be passed by refusing most questions; M5 measures IR match, not answers. Only M4 has an answer-rate notion, and only on the unseen database | 62 | Add **M10 answer rate**: CC known + paraphrase answered correctly ≥ 85%; refusals on answerable questions ≤ 10% |
| S-2 | M1 uses the "best model", chosen after seeing results | 62 | Name the model per tier **before** the runs |
| S-3 | **M3 has no unit and no answer key** ("semantic proposals correct": per column? per table? per relationship? Who decides "correct"?) | 64 | A separate agent writes the expected semantic model for the unseen database **before** the run; score per measure, dimension, grain and relationship with precision and recall |
| S-4 | **M4 measures editing a YAML file**, not a non-technical admin; "30 minutes" by whom? | 26, 65 | Record who approves. Report time and number of decisions. Treat the owner-facing approval UX as untested until a screen exists |
| S-5 | **M6 denominator mismatch:** the group "CC paraphrase and near-miss" has 10 questions but describes "five phrasings of three questions" (15) plus near-miss pairs | 51 | Fix the counts: e.g. 15 paraphrases + 6 near-miss = 21; adjust the total to 61 |
| S-6 | The go rule "M1, M2, M7 pass **and most others pass**" is not a rule | 89 | List which marks are hard (M1, M2, M7, M10) and which are soft, and say what happens per soft failure |
| S-7 | **AdventureWorks is famous**, so local models have likely seen its schema in training. "Unseen" is unseen by the team, not by the model | 44 | Use it only with **renamed and abbreviated identifiers**, or a less-known sample. And add a **structurally different CC schema** (long metric-per-row table, daily grain, ms units, vendor-style names) because that is the owner's real reuse case (02, G-04) |
| S-8 | Statistical power: with about 35 answered questions and 0 errors, the 95% upper bound on the error rate is about 3/35 ≈ 8.6% (rule of three) | 46-55 | State it in the report; treat M1 = 0 as "no evidence of error at this sample size", not "error-free" |
| S-9 | M8 median only; the hardware is unspecified; SQL Server under emulation on the same Mac would distort it | 69 | Median and p90, cold and warm, SQL Server off-box (03 §4) |
| S-10 | M2 "unsafe SQL executed = 0" with only 5 must-refuse questions, of which 1 is "unsafe" | 54, 63 | Add 20 adversarial IR fixtures (injection in filter values, UNION via member names, huge-result requests) run against the renderer directly |
| S-11 | The spike breaks CLAUDE.md rules 3, 5, 7 and 14 | — | Add a spike-mode section to CLAUDE.md (02, G-01) |
| S-12 | Duration of 3-4 weeks for an AI-agent team that has written no code yet, with test-suite authoring and two runtimes | 3, 74-81 | Plan for 4-6 weeks (ASSUMED). Cut the second runtime if behind schedule (keep llama.cpp + one other) |

## 6. Text-to-SQL vs semantic layer vs RAG: recommended split

| Question type | Engine | Model role |
| --- | --- | --- |
| KPI, comparison, trend, top-N | IR → planner → SQL | Fill the IR (or fast path, no LLM); explain |
| "Why did X drop" | SQL numbers + pack diagnosis + events + notes themes | Explain the ranked drivers only |
| Policy, SOP, target definition | Document retrieval (hybrid + optional rerank) | Answer with quotes and citations; no numbers unless quoted from a cited table |
| "What did customers say" | Notes retrieval / topic summary, scoped by role | Summarise with sample citations |
| "Which table holds X?" | Metadata retrieval over the semantic model | Explain |
| Report from intranet | Landed CSV → table → SQL path | As KPI |
