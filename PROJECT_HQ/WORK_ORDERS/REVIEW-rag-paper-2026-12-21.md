# Review: generic "Building a RAG System (end-to-end)" paper vs Auto-RAG (2026-12-21)

Advisory only. No plan file changed. `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.
Verdict: the paper is a basic recipe; our kit already covers almost all of it, with stricter rules (ACL before retrieval, fail-closed, offline). Real gaps are small: thumbs feedback and latency/failure monitoring.

## Table

| # | Paper idea | Verdict | Where / why |
|---|---|---|---|
| 1 | Documents ingest (PDF, web, internal) | (a) covered / G6 | PDF/DOCX/XLSX parsing deferred to G6 (`WO-G4-QA-plan-v2.md:72`); `docling-core` chosen (`K\docs\REUSE_MAP.md:18`). Web pages: web-reader skill exists, not in scope now. |
| 2 | Cleaning (headers/footers, whitespace) | (a) covered / G6 | Part of Docling parsing step in G6 (`REUSE_MAP.md:18`). Nothing to add now. |
| 3 | Chunking 200-1000 tokens, 10-20% overlap | (a) ALREADY COVERED | Admin settings `retrieval.chunk_max_tokens` default 512 (range 128-2048) and `chunk_overlap_tokens` default 96 = 19% (range 0-512): `K\config\config.schema.yaml:2666-2691`. Both have label/help/recommended (OWN-10). Paper's page-1 and page-2 numbers disagree with each other, ours sits inside both. |
| 4 | Chunk metadata (source, page, section) | (a) covered | REUSE_MAP:18 requires exact page/cell/char spans + ACL metadata per chunk; G6 span proof. |
| 5 | Embeddings: OpenAI / BGE / Sentence-Transformers | (c) PARTLY DOES NOT FIT | OpenAI = cloud, breaks P1/OWN-14. BGE fits: `fastembed` + `BAAI/bge-m3` MIT, pre-staged weights, `HF_HUB_OFFLINE=1` (`REUSE_MAP.md:19,70`). English-only questions (OWN-16) means a smaller English BGE could also do; decide at G6 entry. |
| 6 | Vector DB: FAISS/Chroma/Qdrant/Pinecone | (c) / (a) | Pinecone = cloud, no. Ours: SQLite FTS5 first, `lancedb` only after ACL/delete/crash checks at G6 entry (`REUSE_MAP.md:20-21,71`). Keyword-first is right for a 0.5B model and a no-admin PC. |
| 7 | Top-k cosine retrieval, k = 3-5 | (a) covered | `keyword_top_k` 50, `vector_top_k` 50, `final_top_k` (chunks sent to model): `config.schema.yaml:2692-2759`. Hybrid fusion RRF k=60 (`REUSE_MAP.md:22`). |
| 8 | Reranker (cross-encoder), "recommended" | (a) covered, kept OFF | `rerank_enabled` default off; "enable only after held-out gain and latency budget proven": `config.schema.yaml:2731-2748`. Model: `BAAI/bge-reranker-v2-m3` Apache-2.0, via ONNX/fastembed, off by default (`REUSE_MAP.md:22`). Size caution: it is ~568M params (about as big as the whole local LLM, ~0.5B) so it competes for CPU on the dev PC. Our G7 "only if it pays" rule is right; the paper's "small latency" is optimistic for us. See add #3. |
| 9 | Grounded prompt: "answer only from context, else say you don't know" | (a) ALREADY COVERED, stronger | G4 plan: refusal on negatives = 100%, ungrounded-claim tests, prompt-injection tests, `answer_verifier` (`WO-G4-QA-plan-v2.md:17,53,58`). Refusal text lives in message catalogue (`MSG-SEM-01..05`, plan :58). |
| 10 | Query embedding with same model | (a) covered | Implicit in the embedding choice (G6). |
| 11 | Citations: file name, page, chunk ID | (a) covered (G4 minimal, G6 precise) | G4 gate: "citations/spans are correct" (`WO-G4-QA-plan-v2.md:17`); source/trace rules `K\docs\contracts\TRACEABILITY.md:15-28`; exact spans G6. Our format also covers SQL answers (metric + query + watermark), which the paper cannot. Fancy citation display is deferred (plan :72); G8 shows citations in UI. |
| 12 | Recall@k | (a) ALREADY COVERED | `retrieval_recall_at5_min_pct` default 85 (decision D24): `config.schema.yaml:2396-2408`. Arabic variant deferred by OWN-16 (:2409). |
| 13 | Precision@k | (b) USEFUL ADD (cheap) | Not in schema. Add as reported-only number in G7. See add #4. |
| 14 | MRR | (b) USEFUL ADD (cheap) | Not in schema. Report-only in G7 (same helper as Recall@k). See add #4. |
| 15 | Faithfulness (LLM-as-judge or manual) | (a) covered; judge part (c) | `faithfulness_min_pct` default 95: `config.schema.yaml:2422-2434`. LLM-as-judge with a ~0.5B model is unreliable; use deterministic span/claim support check (our `answer_verifier`) plus manual review on a small set. A cloud judge is allowed only on synthetic data (OWN-12/13, Colab). |
| 17 | Context-window assembly with sources | (a) covered | G4 response assembly, evidence presentation (`WO-G4-QA-plan-v2.md:19`). |
| 18 | Latency monitoring | (b) USEFUL ADD (partly planned) | G7 does p50/p95 benchmarks (`WO-G4-QA-plan-v2.md:72`). No always-on, admin-visible timing per answer in schema (no latency/monitor key found). See add #2. |
| 19 | Cost (tokens/API cost) | (c) DOES NOT FIT | No API cost offline; local model is free. Keep only token counts (context size vs model window) inside the latency log. For `company_model_api` (OWN-14) the audit log already records what was sent. |
| 20 | Failures (retrieval misses, timeouts) | (b) USEFUL ADD | Refusals and failures are audited (`audit.py`), but no admin "what failed this week" view. Fold into add #2. |
| 21 | Thumbs up/down feedback | (b) USEFUL ADD | No feedback key anywhere in schema. Local-only, tiny, helps non-tech admin see quality. Gate G8 (button) with a small G4 data hook. See add #1. |
| 22 | Improve loop (refine data, prompts, retrieval) | (a) partly / (b) | Held-out sets + knowledge lifecycle exist (G3/G5). The thumbs-down to "add to test set" step is new. Part of add #1. |
| 23 | Scalable API / web deployment | (c) DOES NOT FIT | OWN-15: engine on 127.0.0.1 only, no LAN web hosting; single PC (OWN-19). |
| 24 | Query rewriting, multi-hop, etc. | not in paper | n/a |

(Row 16 intentionally unused.)

## Recommended adds (max 5, ranked)

| Rank | Add | Gate | Impact | Effort |
|---|---|---|---|---|
| 1 | **Thumbs up/down + optional comment per answer**, stored locally (question id, route, evidence ids, rating, time), admin screen "answers rated poor"; poor ones can be copied into the held-out test set. Settings: `feedback.enabled` (default on), retention days. No question text stored if masking is on, per OWN-17. | G4 data hook only (a stored field), button in G8 | **User-visible** (positive: admin sees real quality; users feel heard). Privacy risk if comments contain customer data, so mask + retention needed. | Small (data) + small (UI) |
| 2 | **Always-on answer timing and failure log**: per answer record retrieval ms, model ms, total ms, context tokens, route, outcome (answered / refused / error). Admin sees median and slowest 5%. Reuses `audit.py`. Setting for the slow-answer warning threshold (OWN-10, no hard-coded number). | G7 (measure) + G8 (screen) | **User-visible** for admin (positive: explains "why slow" on a slow 0.5B model, shows whether reranker pays). Internal otherwise. | Small |
| 3 | **Reranker decision test with a hard budget**: at G7, test `bge-reranker-v2-m3` (and one smaller option, if licence-clean) on the same held-out set; enable only if recall/MRR gain and added seconds fit the budget on the dev PC and high-spec PC. Record size, SHA-256, licence per D-REUSE-02. Default stays OFF. | G7 (model staging at G6 entry) | **Internal** unless turned on; then user-visible (better ranking, slower). Mostly protects against a slow default. | Small-medium |
| 4 | **Add Precision@k and MRR as report-only numbers** next to existing Recall@5 and faithfulness in the G7/E4 report. No new pass/fail gate (Lean bar 2026-12-21: no extra gates). | G7 | **Internal** (evaluation/docs only). Gives a fair, standard comparison. | Very small (few lines) |
| 5 | **Plain-English citation line**: "Source: file, page/section, version/date, data age" in one fixed format from the message catalogue, same shape for SQL, text and mixed answers. Keep fancy display deferred. | G4 format, G8 display | **User-visible** (positive: trust). Low risk. G4 already gates "citations correct", so only the format is fixed here. | Very small |

## Not recommended (and why)

- Any OpenAI/Cohere/Pinecone/hosted API: breaks P1/OWN-14 (zero internet at runtime).
- Cloud LLM-as-judge at runtime: same; only synthetic data on Colab (OWN-13).
- Cost tracking: no per-query money offline.
- Scalable web API: forbidden by OWN-15/OWN-19.
- Turning reranker on by default: adds CPU load on a ~0.5B-model PC with unproven gain.

## Notes

- Paper's chunk numbers conflict (page 1: 500-1000 tokens; page 2: 200-500 with 50-100 overlap; summary: 200-1000). Our 512/96 fits all; keep as is. Settings are already editable, so no change needed.
- Facts checked in files read; the G6/G7 row text of `V6_2_GATES_G0_G10.md` was not fully read (long lines omitted by search), so G7 mapping of adds #2-#4 relies on `WO-G4-QA-plan-v2.md:72` and `REUSE_MAP.md:22`. PM should confirm against the G7 gate row before stamping.
- Reranker size (~568M params) is from general knowledge, not from a kit file; verify at G6 entry.

---

# Official research check (added 2026-12-21, owner follow-up)

Sources: the official arXiv ids from the owner's reading list. Reading was done through arXiv HTML/abstract pages (the PDF fetch returned unreadable bytes). Reliability tags: **[V]** read directly from page text/tables; **[S]** came from a tool-made summary of a page that was only partly returned, so verify before relying on it. Lewis (2005.11401) and the Gao survey body past section III-A were abstract/summary level only. Every paper tested models of roughly 7B to 175B parameters; **none tested a ~0.5B model**, so any "works on 0.5B" statement below is our inference and must be proven in G7.

## Key finding for G4

Our G4 plan does **not** ask an LLM to write SQL. Metric SQL is compiled from the semantic layer with a plan certificate and `sql_guard` (`WO-G4-QA-plan-v2.md:25-27`), and an LLM is used only for optional prose (`:49`); fuzzy natural-language route discovery is deferred (`:72`). So DIN-SQL / DAIL-SQL (which fix free-form LLM SQL generation) mostly solve a problem we have removed. We keep their useful ideas as tests and safeguards, not as extra model calls. Their reported cost confirms this: DIN-SQL used GPT-4 at about 60 s and about $0.5 per question [S] (2304.11015 §7); its modules ran as several sequential calls on CodeX/GPT-4, and smaller CodeX Cushman scored 47.6 vs 74.2 for GPT-4 on Spider dev [S] (§5.6) (a multi-call chain on a ~0.5B model is not credible).

## Table

| # | Technique (paper, section) | Verdict | Where / why |
|---|---|---|---|
| 1 | **Schema linking** (DIN-SQL 2304.11015 §4.1; ablation: removing it costs about 4.0 EX points, Davinci Spider dev [S] §5.6; survey 2611.00171 §10 calls it a dominant failure [V]) | (a) COVERED by design, (b) test add | Linking is done by the semantic layer and metric definitions, not by a prompt (`WO-G4-QA-plan-v2.md:25-27,58`: swapped label/value tests, names-as-data). Add near-miss/synonym label cases to the held-out set. See add #1. |
| 2 | **Query classification + decomposition** (DIN-SQL §4.2-4.3; classification replaced by plain few-shot loses about 6.8 points [S] §5.6) | (a) COVERED differently | Our router picks one of metric/SQL, identifier, text, mixed, refuse (`:17,53`), deterministically. LLM decomposition is a multi-call chain: DOES NOT FIT a ~0.5B model. Mixed-route questions are covered by the SQL + FTS5 span test (`:58`). |
| 3 | **Self-correction** (DIN-SQL §4.4: zero-shot fix pass, gain about 2.6 points Davinci, about 0.9 GPT-4; generic prompt made GPT-4 worse, 73.3 to 70.0 [S]) | (a) COVERED deterministically | Ours is validation, not a model pass: `sql_guard`, plan certificate vs compiled SQL, EXPLAIN parity (`:27`), fail-closed (`:37`). Survey §9.4 recommends dry-run validation with the error fed back [V]; §8.5 read-only execution + output validation [V]; §8.1 read-only roles [V]. All already in plan/G3 (`ReadOnlySqlConnector`). No LLM retry loop needed: refusal beats guess. |
| 4 | **Few-shot example selection** (DAIL-SQL 2308.15363 §3.2/§4.3: GPT-4 1-shot EX random 77.4, question-similar 78.8, masked 79.1, DAIL 80.2 [S]) | (b) USEFUL ADD, later | Only matters once fuzzy NL route discovery is built (deferred, `:72`). Then select a few verified question-to-route examples by masked-question similarity; no extra LLM call. Kit already lists "verified examples" in the retrieval layer (rag-pipeline skill). See add #4. |
| 5 | **Example organization: pairs without schema** (DAIL-SQL: DAIL organization 83.5 vs full-info 72.3 EX on Spider dev with GPT-4, and several times fewer tokens [S]) | (b) USEFUL ADD, later | Saves context, which matters most on a ~0.5B model with a small window. Part of add #4. |
| 6 | **Prompt format: code-style schema + foreign keys + rule "with no explanation"** (DAIL-SQL §3.1/§4.2: FK adds about 0.6-2.9 EX for OpenAI models [S]) | (c) DOES NOT FIT now | Applies to LLM-written SQL, which we do not do. Reconsider only if G6/G7 ever lets a model propose SQL. |
| 7 | **Self-consistency** (DAIL-SQL: +0.4 EX, "many times the cost" [S] §6) | (c) DOES NOT FIT | Multiple samples = several times the latency on a slow local model, for under 1 point. |
| 8 | **Small/open models for SQL** (DAIL-SQL §4.4: zero-shot open models far behind; fine-tuned models fail to learn from in-context examples [S]; survey §10: small models "for sensitive stages", gains depend more on grounding and execution feedback than model scale [V]) | (c) / supports our design | Confirms: do not make the 0.5B model write SQL; ground it with the semantic layer. Fine-tuning small models is out of scope (Unsloth later, owner decision 2026-12-16). |
| 9 | **Survey governance points** (2611.00171 §7.3/§8.4: row/column permissions in semantic layer, audit logs, human review [V]; abstention for high-stakes [S] §5.4) | (a) ALREADY COVERED | PolicyGate default-deny, column blocks, ACL before and after (`WO-G4-QA-plan-v2.md:60`); 100% refusal bar (`:17`). Survey itself says it has no offline-deployment guidance (so nothing new to import). |
| 10 | **Naive/Advanced/Modular RAG, pre/post-retrieval steps** (Gao 2312.10997 §II) [V] | (a) COVERED | Chunking, hybrid, rerank (off), top-k, rules in `config.schema.yaml:2666-2759`, `REUSE_MAP.md:18-22`. Query rewriting/expansion: not planned and not needed for English-only, domain-bounded questions; LLM rewrite adds a call. DOES NOT FIT now. |
| 11 | **Context compression** (Gao §IV-A; LLMLingua-style small-LM token dropping) [S] | (c) DOES NOT FIT | Output is unreadable to humans and breaks exact citations/spans (G6 needs exact spans, `REUSE_MAP.md:18`). Smaller `final_top_k` does the same job. |
| 12 | **RAG evaluation abilities: noise robustness, negative rejection, information integration, counterfactual robustness** (Gao §VI-C) [S] | (a) partly / (b) add | Negative rejection = our 100% refusal bar; integration = mixed route. Noise robustness (distractor passages present) and counterfactual (a conflicting doc) are not named in the G4 plan. See add #5. |
| 13 | **Lost in the Middle** (2307.03172 §2.3, §5, Table 6) | (b) USEFUL ADD (G6/G7) | See below and add #2. |
| 14 | **HyDE** (2212.10496 §3-5) | (c) DOES NOT FIT | Needs an LLM to write a fake document per query. Main model is 175B; Flan-T5 11B gave nDCG@10 48.9/52.9 vs 61.3/57.9 on TREC DL19/20 [V] (Table 4); Contriever alone 44.5/42.1. A 0.5B model is below even the 11B point, and it adds a model call per question. Authors also note generated text can be ungrounded [V] (§3.2). |
| 15 | **Self-RAG** (2310.11511 §3) | (c) DOES NOT FIT | Needs a trained 7B/13B generator with reflection tokens learned from a Llama-2-7B critic trained on GPT-4 labels [V] (§3.2); cannot be prompted onto an off-the-shelf tiny model (our inference). Its checks (is passage relevant, is output supported) are done by our deterministic `answer_verifier` + citation checks. |
| 16 | **DPR dense retrieval** (2004.04906 §3, §5, Table 2) | (a) COVERED | Top-20 NQ: BM25 59.1 vs DPR 78.4 vs hybrid 76.6; hybrid not always better; SQuAD (lexical) BM25 beats DPR [V]. Supports "FTS5 first, dense/hybrid at G6 only if held-out gain" (`REUSE_MAP.md:20-22,71`). Note DPR itself is cheap at query time (995 q/s vs BM25 23.7 per CPU thread [V] §5.5) but encoding 21M passages took 8.8 h on 8 GPUs, so index build time on a standard-user PC must be measured. |
| 17 | **RAGAs** (2309.15217 §3-5) | (b) PARTLY, (c) as designed | See below and add #3. |
| 18 | **Lewis RAG** (2005.11401, abstract) | (a) COVERED | Idea: separate retrievable knowledge you can update, with provenance; this is G3/G5 (versioned knowledge, refresh) and citations. No new action. |

## Lost in the Middle: what to adopt

Facts [V], 2307.03172 §2.3, Table 6 (20 documents, one holds the answer): accuracy is highest when the answer is first or last and lowest in the middle. GPT-3.5-Turbo: 75.8% first, 53.8% at position 10, 63.2% last, about a 22-point swing; closed-book (no documents) was 56.1%, so a mid-placed answer was worse than no documents (§2.3). LongChat-13B: 68.6 first vs 52.5 worst. §5: going from 20 to 50 retrieved documents added only about 1.5% (GPT-3.5) and about 1% (Claude-1.3); the paper recommends ranking so the best passages go first and truncating the list.
For us: keep `final_top_k` small (the kit setting `retrieval.final_top_k`, `config.schema.yaml:2751-2759`), put the best-scored chunk first, and **measure** on the real 0.5B model in G7 whether position matters (the paper tested 13B+ models only). Do not claim a result until measured. Gao's survey makes the same edge-placement point [V] (§II-B).

## RAGAs offline with a small model? (for G7)

Facts [V], 2309.15217 §3-5: three reference-free metrics. Faithfulness = supported statements / all statements: one LLM call splits the answer into statements, a second checks each against the context. Context relevance = extracted-useful-sentences / all context sentences: one LLM call. Answer relevance: LLM generates questions from the answer, then average cosine similarity using `text-embedding-ada-002` (OpenAI, cloud). All run on `gpt-3.5-turbo-16k`. Agreement with human pairwise labels on WikiEval (50 pages): faithfulness 0.95, answer relevance 0.78, context relevance 0.70 (GPT-3.5 ranking baseline 0.54/0.40/0.52).
Verdict: **does not fit as designed** (cloud LLM + cloud embeddings, several LLM calls per answer; a ~0.5B judge is likely much less reliable than the 0.70-0.95 agreement above, which was reached by GPT-3.5, our inference). **Partly fits** as ideas: (1) faithfulness = share of answer claims supported by cited evidence can be done deterministically for numbers/entities with our `answer_verifier` and span checks (exact, no model), and this already matches the kit's `faithfulness_min_pct` (`config.schema.yaml:2422-2434`); (2) context relevance = recall@k from held-out labels (already `retrieval_recall_at5_min_pct`, `:2396`); (3) answer relevance could use a local bge embedding, but is the weakest signal (0.78) and low priority. Run the RAGAs library only on Colab with synthetic data (OWN-13), as an extra opinion, never as the gate.

## Recommended adds (max 5, ranked)

| Rank | Add | Gate | Evidence | Impact | Effort |
|---|---|---|---|---|---|
| 1 | **Schema-linking and multi-part stress cases in the held-out G4 set**: near-miss and synonym metric/column names, two metrics in one question, a nested ("of those, which...") question; expected result is the exact route or a refusal, never a guess. Oracle written independently as already required. | G4 (S-A fixtures) | 2611.00171 §10 (dominant failure) [V]; 2304.11015 §5.6 (linking and classification were the biggest ablation drops) [S] | **Internal** (tests); protects against wrong numbers, the top lean-bar risk. | Small |
| 2 | **Context policy setting + G7 position test**: best chunk first, small `final_top_k`, admin setting stays; G7 measures accuracy with the answer chunk at first/middle/last on the real model and reports the gap; adopt reordering only if it helps. | G7 (setting exists; test at G6 entry) | 2307.03172 §2.3, §5, Table 6 [V] | **User-visible** if the gap is real (better answers); otherwise internal. | Small |
| 3 | **G7 faithfulness = deterministic first**: claim/number support checked by `answer_verifier`, plus manual review of a small set; no LLM judge in the gate. RAGAs on Colab synthetic only as an extra opinion. Report context relevance as recall@k. | G7 | 2309.15217 §3, Table 1 [V]; our 0.5B limit (inference) | **Internal** (evaluation). Avoids a fake-good score from a weak judge. | Small |
| 4 | **DAIL-style example bank for fuzzy routing (later)**: when fuzzy NL route discovery is built, pick k verified question-to-route examples by masked-question similarity; examples carry no schema text; k is an admin setting. No extra model call. | G7 or the later fuzzy-routing item (today deferred in the G4 plan) | 2308.15363 §3.2, §4.3 [S] | **User-visible** (more questions routed right), but only after the deferred item starts. | Medium |
| 5 | **Name two missing robustness cases in G4/G7**: "noise" (distractor passages/rows present) and "counterfactual" (a conflicting stale doc/version present; the answer must follow the authoritative/current source and cite it). Negative rejection and integration are already covered. | G4 (cases), G7 (rates) | Gao 2312.10997 §VI-C [S] | **Internal** (tests); catches silent wrong answers when sources disagree. | Small |

Not adopted (no fit): HyDE (needs 11B-175B LLM per query), Self-RAG (needs trained 7B/13B generator), DIN-SQL chain and self-consistency (several LLM calls, seconds-to-minutes latency), LLM-written SQL prompt tuning, context compression, query rewriting.

## Reliability notes for the PM

- **[V] numbers** (Lost in the Middle tables, HyDE tables, DPR Table 2, RAGAs metrics/Table 1, DIN-SQL module descriptions and Spider/BIRD headline accuracy, survey §8-10 quotes) were read from page text.
- **[S] numbers** (DIN-SQL ablation, cost/latency; DAIL-SQL selection/organization tables, SFT findings; survey small-model scores; Gao evaluation section; Self-RAG result tables) came from tool summaries of parts that were not returned in full. Re-read the cited section before quoting them in a stamp or a decision record.
- The papers' benchmarks (Spider, BIRD, NaturalQuestions) are English open-domain sets; none reflect call-centre metrics, so our own held-out oracle stays the only acceptance bar.
