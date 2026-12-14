# 04 - RAG Technical Assessment (audit v6)

**For the owner, in plain English (5 lines):**
1. For numbers, your system is "retrieve the right knowledge, then build a safe query", which is the right use of RAG. For documents it is classic RAG and the plan is complete on paper but nothing exists to test.
2. "Automatic" is real for finding structure (keys, joins, totals, levels) and honest about what data cannot say (business formulas, which queue the IVR feeds).
3. A model that is too big and slow is the biggest practical risk on a 10,000 AED Mac mini. Test a faster type of model (mixture-of-experts) in the bake-off.
4. The spike can be passed or failed for the wrong reasons unless the test rules in 05 (P0-1, P1-4, P1-5) are tightened.
5. Documents, Arabic and "why" answers are the least tested parts; each needs its own pass mark.

Labels: PROVEN / ASSUMED / PLANNED. Everything about the product itself is PLANNED; what I could execute is the data kit and the probe.

## 1. What the probe proves (and does not)

| Claim in README / ARCH §10 | My check | Result |
| --- | --- | --- |
| Probe re-run gives the same output | `python3 -I poc/feasibility/auto_discovery_probe.py <variant.sqlite> <retail.sqlite>`; diff against `probe_output.txt` ignoring the timing line | IDENTICAL; 2.7 s (claimed 2.3 s) [PROVEN] |
| 6 of 7 entity joins incl. keyless `WFM_GRP -> tbl_Skill_Master.WFM_MAP` | Output lists exactly those 6 links; missing email->queue | PROVEN |
| 11/14 grains | 14 tables = 11 CC + 3 retail. Wrong/ambiguous: `EML_BKLG_D` (one queue), `INC_LOG` (4 rows), retail `store_target_monthly` (grain should include month). README table header says it is scored against `poc_data_map.yaml`, which has no retail grains | PROVEN (header slightly misleading) |
| All sum and flow identities | Finds `CALLS_OFF = CALLS_ANS + CALLS_ABN`, IVR split, 4 forms of the backlog flow. It misses a real near-identity: `logged_in_sec = break+meeting+training+other_aux+talk+hold+acw+available` holds within +-1 s on all 2,467 present rows (exact on 1,708). Probe tolerance is 1e-6 and max 4 terms (probe lines 15-18) | "All" is over-claimed (P1-6) [PROVEN] |
| Level measures and samples missed | Output classes `REQ_FTE`, `STAFFED_AVG`, `FC_AHT`, `CSAT` as plain measures; README says so | PROVEN, honestly reported |
| Business formulas are policy | Prestige 26 Nov SL: 61.2 (AT/O), 64.4 (AT/(O-S)), 68.0 ((AT+BT)/O), 73.1 (AT/A); abandon 16.2 vs 11.9 | All six numbers reproduced [PROVEN] |
| Inclusion gives "proof" | Retail output shows 4 links among 3 tiny tables (both directions of the same real link). Inclusion on tiny or low-cardinality domains is easily coincidental | Inclusion is necessary, not sufficient (P0-2) |
| Scale | Probe loads each table fully into Python (`SELECT *`) and tries combinations of columns; fine for 7,488 rows | Says nothing about 100M-row or 300-table databases (P1-7) |

Bias note: the probe was written after the answer key existed (the README scores against it). Thresholds `MATCH_SHARE`, `TOL`, `MAX_UCC` are fitted to a synthetic set whose identities are exact by construction (README admits it).

## 2. Is the Auto-Builder genuinely automatic?

**Automatic (planned, plausible):** catalog read, profiling, grain/join/identity/stock-level inference, metric templates, trust labelling, consistency check, publish gate.

**Hidden manual or external work (PROVEN from schema/PRD):**
1. IT creates a read-only account, and the app refuses write-capable accounts (S2).
2. Roles are required before non-admin chat (`roles.fail_closed`, locked).
3. Login source: users table, 11 `auth.*` keys, hashing method.
4. `network.allowed_hosts` (default 127.0.0.1 only) must include the DB host.
5. Local model file import and checksum register.
6. Business definitions: where no view/report SQL/authoritative document exists, the system labels an assumption; the owner's own decision table says "A3 passes only with documents and report SQL -> the product requires them at setup".
7. Links the data cannot show (IVR feeds Q02 and Q03; correlation 0.977-0.993 for all queues [probe README]).
8. Time zone / week start / fiscal calendar: no config key exists.

**Verdict:** the build is zero-step; the product is not zero-input. Reword the claim and show the checklist (02 R-01).

## 3. Can "any industry" be proven by the spike?

No. It can be supported, not proven. Reasons: only 3 held-out databases (one CC, one public sample after obfuscation, one synthetic) written by the same family of models that builds the system; none is larger than about 70 tables; clean identities; no real rounding noise. A pass supports "worked on these 3". Suggested wording for any release: "validated on N databases in M industries".

What would strengthen it cheaply: (a) one deliberately messy DB (no declared keys, soft deletes, SCD2 dimension, EAV table, JSON column, rounding noise, transliterated Arabic column names, 300+ tables, one 50M-row fact); (b) the owner's real schema as a metadata-only shadow build before any production claim; (c) a second key author for each key.

## 4. Spike gamability and statistical power

| Issue | Evidence | Effect | Fix |
| --- | --- | --- | --- |
| Feedback leakage | SPIKE §7: A6 "held-out scored runs" then "fixes allowed only on the system"; no cap on held-out runs and no limit on failure detail returned | Held-out becomes dev after the first look | Harness returns only per-mark pass/fail; at most 2 scored cycles; any fix after item-level feedback converts that DB to dev (P0-1) |
| Dev keys in the builder workspace | HANDOFF item 3 tells the builder to skim `golden_questions.md` and the feasibility README; `poc_data_map.yaml`, `variant_name_map.yaml`, `planted_problems.md` are in the repo; protection is an instruction | Contamination by design for dev; acceptable only if held-out catches it | Move dev keys to the harness repo too (P0-1) |
| Key validity | SPIKE §4: key agent writes model + SQL + expected answers; no second author | A wrong key can fail or pass the system wrongly | Two independent authors or executed cross-check (SQL on two engines, Python recomputation) for every numeric key |
| Harness never tested | No "known-bad system" run | Marks may not discriminate | Before first scored run, score three dummies: refuse-all (must fail M10), key-oracle (must pass all), naive text-to-SQL (must fail M1) |
| Shotgun alternatives | Appendix: correct if "label its definition and show the key's value as the alternative" | A system listing every plausible formula (4 for SL) passes without choosing | Cap alternatives at 2; primary must equal the key definition when a view/document defines it (P1-5) |
| Worst of 3 runs at temperature 0 | `spike.yaml` temperature 0.0 | Near-deterministic; 3 runs add little | Use 3 paraphrases and 2 seeds for variance |
| Wilson bound | Arithmetic below | A2(b) infeasible | Pool or report; see P1-4 |
| Small per-DB sets | 15+ questions per held-out DB; M10 >= 70% per DB | One question = 6-8 points | >= 40 numeric questions per held-out DB or aggregate across held-out |
| M1 power | 0 errors in n numeric answers gives a 95% upper bound of about 3/n (45 answers: 6.7%; 100: 3%) | "0 wrong" supports "<=7% wrong", not "never wrong" | State this in the report; keep the hard mark as a gate, not as a guarantee |

Wilson 95% lower bounds [PROVEN, computed]: all-correct n=10 -> 0.722; 20 -> 0.839; 30 -> 0.886; 35 -> 0.901; 50 -> 0.929. With one error: need n >= 53 to reach 0.90. A2(b) is defined on *accepted* (non-proven) items per type on held-out; three DBs will not yield 35 flawless items for joins, grains or identities. Consequence: the calibrated tier will likely never be earned, so almost everything non-proven stays labelled, and M11 (<= 25% labelled) fails or forces a lax "proof" definition (P0-2 link).

## 5. The 16-stage document lifecycle

| # | Stage | Design | Gap / risk | Status |
| --- | --- | --- | --- | --- |
| 1 | Source discovery | Watched folder, allow-listed sites | Folder ACL to role mapping default deny (good); network shares on Windows (permissions, locks) | PLANNED |
| 2 | Ingestion | Hash change detection | Hash only: moved/renamed files and near-duplicates unhandled | PLANNED |
| 3 | Parsing | PDF, DOCX, XLSX, CSV, TXT, HTML; tables kept; OCR optional | Library choice named (pypdf/pdfplumber); table-in-PDF quality unmeasured; Arabic PDFs frequently have broken text order/shaping [ASSUMED]; OCR model unnamed and bundled-offline unverified | PLANNED |
| 4 | Normalisation | NFKC + Arabic variants | Good; keep display text unmodified | PLANNED |
| 5 | Metadata | Source, title, date, owner, language, scope, version | "date" extraction from content unspecified (file mtime vs document date) | PLANNED |
| 6 | Chunking | Structure-aware, 512 tokens, 64 overlap | Defaults not tuned; Arabic token counts differ; evaluate 2 sizes on the corpus | PLANNED |
| 7 | Embedding | BGE-M3 | Good multilingual choice [ASSUMED fit]; model swap = re-embed all (documented) | PLANNED |
| 8 | Indexing | FTS5 + in-process vector | Index type unspecified (brute-force fine under ~100k chunks); decide by measurement | PLANNED |
| 9 | Hybrid retrieval | RRF k=60 | Standard | PLANNED |
| 10 | Rerank | Local multilingual cross-encoder | Model unnamed; adds latency; measure benefit (config switch exists) | PLANNED |
| 11 | Context build | Token budget, dedupe | Budget composition with typed-query prompt undefined (W-11) | PLANNED |
| 12 | Generation | Answer only from context, quote ids | OK | PLANNED |
| 13 | Citations | Per sentence | OK | PLANNED |
| 14 | Faithfulness | Local judge per cited sentence | Same-family judge; latency; use NLI model at runtime, LLM judge in eval | PLANNED |
| 15 | Updates/deletion | Re-chunk, retire at once, clear cache | Good; test that deleted-file chunks vanish from FTS and vectors | PLANNED |
| 16 | Freshness | Dates shown, stale alert | Good | PLANNED |

Corpus status: 0 documents and 0 document questions exist today [PROVEN]; Spike B plans 20-40 documents, 3 data-conflict documents and 2 poisoning documents, written by the key agent. The mock intranet has no hidden-instruction page (grep "ignore|inject" = 0) [PROVEN].

Evaluation of retrieval: targets exist (D1 top-5 >= 90%, D2 >= 95%, E4 85%, E5 80%) but the label sets are not written; Arabic questions are not part of M5/M6 typed-query marks.

## 6. Local LLM feasibility (Mac mini)

Facts used: Mac mini M4 Pro memory bandwidth 273 GB/s; 48 GB configuration USD 2,699; Qwen3.6 27B 8-bit at 16K context: 112.8 tok/s prompt processing, 8.1 tok/s generation; Qwen3.6 35B-A3B 4-bit: 831 tok/s and 71 tok/s [source: https://www.hardware-corner.net/is-mac-mini-m4-pro-good-for-llms/, retrieved 11 Dec 2026]. Everything below that is arithmetic from those numbers is **ASSUMED** (dense 4-bit would be somewhat faster than 8-bit).

Per answer (typed-query path): classify 400 in / 40 out; typed query 3,500 in / 150 out; explain 1,500 in / 250 out.
- Dense 27B-class: prefill (400+3,500+1,500)/113 = 48 s; generation 440/8 = 55 s; total about 100 s, more than `conversation.max_answer_sec` 90 and 3x the M8 target of 30 s. With 4-bit and prefix caching maybe 40-60 s.
- MoE 35B-A3B-class: 5,400/831 = 6.5 s + 440/71 = 6.2 s; about 13 s.
- Self-correction (up to 2 rounds) and per-sentence faithfulness checks add calls.

Capacity: 10 users asking at once with a dense model at about 60-100 s each, serial or lightly batched: last user waits 10-16 minutes. `model.max_concurrent_requests` 2 shares memory bandwidth and does not double throughput [ASSUMED].

Build: consistency check = metrics x dimensions x windows x 2 calls; with 100 metrics x 3 questions x 2 = 600 calls at about 15 s (dense) = 2.5 h versus the A5 target <= 30 min for <= 50 tables. Column annotation of 750 columns in per-table batches: about 70 min dense, about 8 min MoE.

Arabic: Qwen-family and BGE-M3 are reasonable for Modern Standard Arabic [ASSUMED]; Gulf dialect notes, Arabic-Indic digits and mixed-script names are the risk; only retrieval (D1/E5) and one golden question (B5) cover Arabic.

Memory: 32B Q4 about 20 GB + 16K KV + embedder + reranker + OS fits 48 GB; 24 GB limits to about 14B.

Recommendations: (1) bake-off must include a MoE candidate and the MLX runtime; (2) put a call budget per intent in config; (3) measure M8 on both models; (4) decide purchase after the bake-off, not before; (5) verify Apple UAE price and the current Mac mini generation (a newer chip may exist by Dec 2026).

## 7. Web reader security and credentials (deferred but specified)

Good: allow-list with resolved-IP check, redirect checks, scheme limits, blocked click words, encrypted temp files. Weak or open: admin credentials and "record the login once and replay" (G-06 still in PRD L379: stores typed password in recorded steps unless placeholdered); session cookies kept up to 30 days (`keep_session_days` 7 default); no fixture for hidden instructions on pages; screenshots of every page saved (`save_page_screenshots` default true) may contain customer data and are not mentioned in privacy keys. Required before building it: dedicated read-only service accounts, placeholder substitution, cookie jar in OS key store, screenshots off by default, injection fixture page.

## 8. Retrieval, planning and evaluation summary

| Area | Assessment |
| --- | --- |
| Knowledge cards + value index + examples | Sound pattern (Vanna-like). Value index must carry scope (planned) and exclude sensitive columns (planned) |
| Retrieval quality evaluation | Only document marks; no mark for card/column retrieval recall (does the planner see the right column?). Add "schema-linking recall@k" on all 7 DBs |
| Typed query exact match (M5 >= 80%) | Canonical form defined; expected queries written after schema freeze; reasonable |
| Planner | Strong spec; 18 tests QP-01..18; spike includes only R1-R8, R13, R17-R19 (X-05) |
| Consistency check | Honest: not accuracy. Cost not budgeted |
| Learning loop | Poisoning risk (P1-10) |
| Embedding/vector/rerank swap without rewrite | Provider/config design supports it; changing the embedder re-embeds into a new version (good) |
| Drift/refresh | Specified; excluded from spike (E12 not measured before product build) |
