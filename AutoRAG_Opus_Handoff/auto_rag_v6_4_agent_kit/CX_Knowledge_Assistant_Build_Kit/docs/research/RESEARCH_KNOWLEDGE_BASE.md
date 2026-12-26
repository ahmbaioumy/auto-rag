# RESEARCH KNOWLEDGE BASE: Local auto-RAG knowledge-layer builder over SQL (+ English documents)

Compiled 11 Dec 2026. Trust-source for design and architecture.

## How to read this file (verification rules)

- Every paper listed here was located and its arXiv / publisher / author-hosted page was fetched in this session. Numbers are reported as they appear on that page (abstract, or full-text where stated).
- The page fetcher returns a summary of a stored copy of each page. Anything it could not show is marked **UNVERIFIED**. Where a page showed no title/author/venue, that is stated.
- Evidence strength: strong = multiple independent confirmations or large controlled study; moderate = one solid study or several consistent small ones; weak = single small/vendor/preprint study, or mechanism argued but not measured.
- "Frontier" = proprietary frontier API models (GPT-4o/5.x, Claude, Gemini). "Local/open" = open-weight models run on-prem.
- NOT FOUND: I did not locate any peer-reviewed or preprint paper that directly evaluates (a) automatic table-grain inference, (b) automatic additivity classification (additive / semi-additive / non-additive) with a labelled benchmark, (c) sum-identity discovery for business measures, or (d) end-to-end continuous auto-maintenance of an LLM semantic layer under schema drift. These are risks we carry (Section 4), not citations.

---

## 1. Plain-English summary (for the non-technical owner)

1. Research agrees that asking an AI to write SQL straight from raw table names is unreliable on real company databases: the best published agent scores only about 11% on a private-warehouse benchmark (BEAVER), versus 70%+ on tidy academic ones.
2. The biggest single lever found is telling the AI what the columns and measures MEAN. One careful study raised accuracy by 17-23 points on three top models just by adding a short business-meaning document; wrong answers were mostly confident, plausible, executable SQL.
3. Our idea (build that meaning layer automatically) is supported, but the evidence uses a hand-written document. Nobody has published proof that a fully automatic one is as good, and one study says truly ambiguous columns need a human expert.
4. The classic way a number goes wrong is summing something that should not be summed (stock levels across dates, averages, ratios). One study found this inflated a result about 1000x. Research on detecting this automatically is thin, so we must treat additivity as "inferred, flagged, and checked", never silently trusted.
5. Finding table links without declared keys is well studied, but no method is perfect: the best published numbers are roughly 88-93% recall/F1 on benchmarks and worse on messy schemas. Wrong joins make wrong numbers, so inferred joins must carry a confidence and be double-checked.
6. Small open models on our own hardware are weaker: a 32B open model got about 55% on a standard benchmark in a clean test, and only 10-13% on the hard enterprise-style Spider 2.0 SQLite set. Cheap tricks (self-correction) help a little (1-4 points); fancy ones (schema filtering, voting) mostly do not.
7. Confidence scores are the weakest link for a local-only product: the best published confidence signals need large frozen reasoning models; small fine-tuned checkers drop sharply on databases they have not seen.
8. Auto-generated test questions are useful for finding problems but cannot prove accuracy: even the famous public benchmarks have 50-60% annotation error rates in expert review.
9. Security is real: text stored in the database or in documents can carry instructions to the AI. The only defences with provable guarantees restrict what the AI can do (they cost some capability).
10. Bottom line: the architecture (typed query, deterministic compile to SQL, refuse when unsure) is the research-backed direction; the "100% automatic, no wrong numbers" promise is NOT yet backed by any published result and needs human-reviewable assumptions and refusal as the safety net.

---

## 2. Design principles backed by research

Pipeline stages: discover, profile, joins, grain, additivity, metrics, semantic layer, retrieval, typed query, planner/SQL, verification/calibration, refresh/drift, documents, evaluation, security, local LLM.

1. **Put business semantics in the context; it is the largest measured lever.** [semantic layer / metrics] +17.2 to +23.2 pp for three frontier models (45.5-50.5% to 67.7-68.7%) on 99 questions (arXiv 2604.25149). Profiling-derived metadata beat BIRD-supplied metadata (61.2 vs 59.6 no hints; 72.6 vs 72.0 with hints) (2505.19988). Evidence: moderate (single dataset each; frontier GPT-4o/Claude/GPT-5.4).
2. **Generated column descriptions help, but ambiguous columns need a human.** [semantic layer] 2408.04691. Evidence: moderate. Mark low-confidence descriptions as assumptions and queue for owner review.
3. **Execution success is not correctness.** [verification] Raw-condition errors were valid, executable SQL returning plausible wrong rows (2604.25149); EX itself yields false positives/negatives (FLEX 2409.19014, kappa 62 to 87.04 with LLM expert-imitation). Evidence: moderate-strong. Never use "query ran" as a trust signal.
4. **Treat measure additivity as a first-class, explicitly typed property, with the snapshot-vs-flow failure as the canonical test.** [additivity] Summing inventory snapshots across dates inflated values about 1000x (2604.25149); summarizability needs three conditions (Lenz & Shoshani 1997); surveys cover only the modelling side (Mazon et al. 2009). Evidence: strong on the need, weak on automatic detection.
5. **Fact/measure identification by heuristics only suggests candidates.** [grain, additivity, metrics] Romero & Abello (2009): fact identification is mostly manual; dimension identification more often automated; numeric attributes and table cardinality are heuristics. Evidence: moderate (survey, old). Store these as "proposed" with a verification step.
6. **Join inference: candidate generation by inclusion dependencies, then score/filter, then (optionally) LLM adjudication on data-grounded evidence.** [joins] BINDER/SPIDER/MIND family for INDs (Papenbrock 2015, Dürsch 2019); classifier features (Rostin 2009, F 0.71-1.0 leave-one-database-out, J48 avg 0.930); Randomness/EMD test (Zhang 2010); HoPF (88% PK / 91% FK recall); statistical pruning + LLM (2603.04176, 78-100% precision on well-structured schemas); LLM-FK (2603.07278, F1 above 93% on five benchmarks). Evidence: strong for IND pipelines, moderate for LLM adjudication (LLM identities/sizes UNVERIFIED).
7. **Filter accidental inclusion with several independent signals, not one.** [joins] Referenced side must be unique (UCC); drop PK-in-PK consecutive-range pairs; use value-distribution randomness; name/suffix features; out-of-range share; coverage; one-FK-one-PK and no-cycle consistency (HoPF, Rostin, Zhang). Evidence: moderate-strong.
8. **Primary-key detection first improves FK detection.** [joins, grain] HoPF: for MusicBrainz 141 true FKs found without PKs vs 161 with PKs detected first. Evidence: moderate.
9. **Model the join graph globally, not pair-by-pair.** [joins] Auto-BI (VLDB 2023) k-MCA formulation gives F1 above 0.9 on 100K+ real BI models and 4 TPC benchmarks (arXiv 2306.12515). Evidence: moderate-strong.
10. **Profile with exact methods where feasible and budget the rest.** [profile] UCC/FD discovery is NP-hard-ish; no tested FD algorithm scales to hundreds of columns and millions of rows (Papenbrock 2015); Abedjan et al. note approximate/sampled dependencies are often cheaper. Evidence: strong. Cap column-combination width, sample, label results "approximate".
11. **Algebraic/derived-column constraints are discoverable by sampled pairing, but only pairwise and only with a pairing rule.** [additivity, metrics] BHUNT (VLDB 2003): fuzzy constraints on column pairs via sampling and tolerance-interval sizing; none of the constraints found in its own big test was fuzzy. Evidence: weak-moderate for our use (built for query optimisation, 2003).
12. **Use sketches/incremental state for refresh.** [refresh/drift] Incremental data-quality metrics keep running state (Deequ, PVLDB 2018); DynFD (EDBT 2019) maintains FDs over an order of magnitude faster than recomputation on small/medium batches; EAIFD (2026 preprint) reports up to ~10x runtime and ~100x memory gains. Evidence: moderate.
13. **Schema evolution is its own problem: match before you re-infer.** [refresh/drift] PRISM (VLDB 2008) and LLM-assisted schema matching (Magneto, 2412.08194) exist; no end-to-end maintenance of an LLM semantic layer was found. Evidence: weak for our end-to-end claim.
14. **Do not default to schema linking; make it size-adaptive.** [retrieval] On clean BIRD with local open models schema linking never helped significantly and lexical linking cost 4.2 pts on Llama-3.3-70B (2606.29733); a pipeline that skips linking when schema fits ranked first on BIRD at 71.83% (2408.07702); but linking helped by about 2 pts on BIRD MiniDev with GPT-4o (2505.19988) and CHESS cut tokens 5x on industrial-scale DBs with about +2% accuracy (2405.16755). Evidence: moderate, conflicting. Apply retrieval only beyond a context-budget threshold.
15. **Hybrid lexical+dense retrieval with a reranker; BM25 stays strong for exact/numeric/identifier text.** [retrieval, documents] Two-stage hybrid+neural rerank reached Recall@5 0.816 and MRR@3 0.605 on 23,088 financial queries, and BM25 beat dense retrieval there (2604.01733); RRF with k = 60 beats best single systems on TREC (Cormack 2009). Evidence: moderate (financial text-and-table, one 2026 preprint).
16. **Chunking: structure-aware beats fixed-size; semantic chunking is not reliably worth its cost.** [documents] 36 methods: paragraph-group best (nDCG@5 about 0.459), fixed-size characters below 0.244 (2603.06976); semantic chunking gains inconsistent vs cost (2410.13070). Evidence: moderate.
17. **GraphRAG only for corpus-level questions over documents, never for numbers.** [documents] GraphRAG improves comprehensiveness/diversity on global sensemaking (2404.16130); systematic comparisons find task-dependent strengths and that GraphRAG often under-performs vanilla RAG (2502.11371, 2506.05690). Evidence: moderate.
18. **Compile a typed semantic query deterministically to SQL.** [typed query, planner/SQL] IRNet/SemQL (2019) and NatSQL (2021) showed intermediate representations help models of that era; a 2026 agent using a Semantic Model Query IR plus deterministic compiler reached 94.15% on the 547-task Spider2-snow with Gemini 3 Pro (2606.31041). Evidence: moderate for IR; the 2026 number is a single, frontier-model preprint with a curated semantic layer (not auto-built).
19. **Constrain only late; let the model reason freely first.** [typed query, local LLM] Format restrictions reduce reasoning (2408.02442); for 0.5-1.7B models hard schema decoding raised validity 61.5 to 100% but cut answer accuracy 19.7 to 11.0% (2605.26128); but JSONSchemaBench found constrained engines beat unconstrained on three tasks by about 3 pts (2501.10868). Evidence: moderate, conflicting; model-size dependent.
20. **Self-correction with execution feedback is the only cheap technique with consistent measured gain for local models.** [planner/SQL] +1.2 to +4.4 pts at 1.1-1.9x tokens (2606.29733); but intrinsic self-correction without external feedback can hurt (2310.01798). Evidence: moderate. Use execution/validator feedback, not "re-read your answer".
21. **Use self-consistency for confidence, not for accuracy.** [verification] Voting moved accuracy at most 0.13 pt at about 5x tokens (2606.29733) yet consistency-based signals are best among black-box confidence methods (2508.14056) and perturbation-based signals gave AUROC 0.78-0.86 vs 0.42-0.76 for self-evaluation on tabular QA (2604.12491). Evidence: moderate.
22. **Plan for weak confidence on local models; calibrate per database on held-out checks.** [verification/calibration] Strong models are overconfident on tabular QA (smooth ECE 0.35-0.64 across five LLMs, 2604.12491); fine-tuned 7B verifiers fell to about 0.66 AUROC on unseen schemas while frozen frontier judge ensembles reached 0.82 AUROC, ECE 0.03 (2607.06799). Evidence: moderate; the 2607.06799 and 2604.12491 results are single preprints.
23. **Abstention must be a scored product feature.** [verification] TrustSQL (2403.15879) penalty-based scoring; BAR-SQL (2601.10318) trains for abstention on ambiguous/unanswerable enterprise queries (91.48% reported on its own Ent-SQL-Bench; self-built benchmark); RTS conformal schema-linking abstention (2501.10858). Evidence: weak-moderate. Report coverage-vs-risk curves, with Wilson intervals (Brown-Cai-DasGupta 2001: Wald is untrustworthy; use Wilson or Jeffreys).
24. **Synthetic questions are for coverage and regression, not for absolute accuracy claims.** [evaluation] SING-SQL (2509.25672), OmniSQL (2503.02240), SQLForge (2505.13725, SQL-to-question back-translation to check consistency) help training; but BIRD Mini-Dev and Spider2-Snow have expert-assessed annotation error rates 52.8% and 62.8% (2601.08778). Evidence: moderate-strong that labels are noisy; weak that round-trip is unbiased (circularity is argued, not measured here).
25. **RAG metrics without references (RAGAS, ARES) need a small human-labelled anchor.** [evaluation, documents] ARES needs only a few hundred human annotations with prediction-powered inference; RAGAS gives reference-free metrics but is judge-dependent. Evidence: moderate.
26. **Treat all retrieved text (documents, text columns, column descriptions) as untrusted data.** [security] Indirect prompt injection (2302.12173); PoisonedRAG 90% attack success with 5 malicious texts in a database of millions (2402.07867); P2SQL attacks on LLM web apps (2308.01990). Evidence: strong.
27. **Security by design (separate control flow from data), accepting a utility cost.** [security] CaMeL solved 77% of AgentDojo tasks with provable security vs 84% undefended (2503.18813); design patterns (2506.08837). Evidence: moderate.
28. **Enforce SQL safety deterministically outside the model.** [security, planner/SQL] Read-only DB role, parse-and-allowlist, column-level policy by constrained decoding (PCC-SQL 0% leakage on supported fragment, 2607.12341). Fine-tuned text-to-SQL models can be backdoored (0.44% poisoned data gives 79.41% ASR, SIGMOD 2026, 2503.05445): use vetted open weights and never fine-tune on untrusted data.
29. **Quantize conservatively and evaluate on your own SQL tasks.** [local LLM] FP8 most robust; 4-bit hurts small models while 70B-scale stays stable (2409.11055, IJCAI 2025); a prior claim of a ~13-pt quantization penalty on BIRD was withdrawn by its own author (2606.29733 v2). Evidence: moderate for general, weak for SQL.
30. **Do not assume MoE is cheaper on consumer hardware.** [local LLM] OLMoE ran about 10% behind (laptop) and about 31% behind (edge) a same-active-size dense model, because cost tracks total parameters (2606.21428). Evidence: weak (one MoE model, two devices).

---

## 3. Where research CONTRADICTS or WEAKENS our current design

1. **"No wrong numbers" is not supported by any published system.** Best enterprise result: GPT-5.2 agentic reaches 10.8% on BEAVER (30.1% with all oracle subtask hints) (2409.02038); o1-preview code agent 21.3% on Spider 2.0 (2411.07763). Even the best semantic-layer experiment left about 31% failing with the document supplied (2604.25149, 67.7-68.7%). Refusal and labelled assumptions must carry the "no wrong numbers" guarantee, not generation accuracy.
2. **"Calibrated confidence" is the weakest-supported feature for a local-only product.** Generalizable correctness signals currently depend on large frozen reasoning models; fine-tuned verifiers lose about 11-13 AUROC points on unseen schemas (2607.06799). Models are badly overconfident on tabular QA (2604.12491). Local 7-32B models are the verified worst case here.
3. **Automatic additivity classification has no research backing.** Surveys say fact/measure identification is largely manual or heuristic-suggested (Romero & Abello 2009); Lenz & Shoshani conditions need semantic knowledge or data inspection. The one 2025 LLM study (Rizzi, 2502.02238) is qualitative about refining draft cube schemata with GPT-4o; its page shows no accuracy figures. Our "additive / semi-additive / non-additive inferred automatically" is novel and unvalidated.
4. **The semantic-layer evidence is thinner than it looks.** The +17-23 pp result is one dataset (Cleaned Contoso, ClickHouse), 99 questions, a hand-written document by an analyst who had seen the data, a judge from the same model family, and authors affiliated with a semantic-layer vendor; the document was context, not a runtime layer (2604.25149). Auto-generated metadata gains are small in the one study that measures them (+1.4 to +1.6 pts of profiling vs BIRD-supplied metadata on a 500-question subset with GPT-4o, 2505.19988).
5. **Join inference cannot be assumed correct.** Best published: HoPF 88% PK / 91% FK recall; join inference 78-100% precision, worse on poorly normalized schemas (2603.04176); TPC-E F below 0.6 against the declared schema (Zhang 2010). Enterprise schemas are exactly the poorly normalized case. A wrong join silently multiplies or drops rows.
6. **Schema-linking / retrieval is not a free win.** On clean benchmarks with open models, no significant benefit and sometimes harm (2606.29733, 2408.07702). Our "retrieval first" pipeline should be bypassed when the semantic layer fits in context.
7. **Self-consistency voting is poor value for local models** (<=0.13 pt for ~5x tokens, 2606.29733). If the planner uses N-sample voting for accuracy, remove it; keep samples only to compute confidence.
8. **Grammar-constrained typed output can hurt small local models.** The "constraint tax" (2605.26128) and format-restriction results (2408.02442) conflict with a design that forces the whole reasoning into a JSON/DSL. JSONSchemaBench (2501.10868) shows constrained decoding can help, so this is model-size dependent: test per model.
9. **Label-free self-evaluation is circular.** Synthetic question/SQL pairs inherit the generator's blind spots; public gold labels themselves are wrong in 52.8%-62.8% of sampled cases in two benchmarks (2601.08778), and changing the labels moved agent ranks by up to +/-9 positions and weakened rank agreement with the uncorrected set (Spearman 0.85 to 0.32). Self-generated test sets cannot certify absolute accuracy.
10. **Local model accuracy is materially lower than frontier.** Qwen2.5-Coder-Instruct 7B/14B/32B: 42.6/52.0/54.9% on BIRD dev zero-shot; CodeLlama 23.7/26.3% (2606.29733). OmniSQL-7B/14B/32B BIRD dev greedy 63.9/64.2/64.5 (maj@8 66.1/65.9/67.0) but Spider2.0-SQLite only 10.4/10.4/11.9 (2503.02240). Fine-tuned specialists look good on benchmarks and collapse on enterprise-style data.
11. **GraphRAG/LightRAG are not evidenced for our numeric, structured use case**; comparisons show task-dependent, often non-superior results (2502.11371, 2506.05690).
12. **Continuous nightly refresh with no human may amplify errors.** Incremental discovery (DynFD, EAIFD, Deequ) is established for dependencies and metrics, but no evidence exists that automatic semantic regeneration after drift stays correct; every automatic change to a measure definition is a potential silent number change.
13. **Vendor/self-reported leaderboards.** Several headline numbers are self-reported on self-built benchmarks (BAR-SQL Ent-SQL-Bench, Semantic-Layer agent Spider2-snow, Arctic-Text2SQL-R1 leaderboard) and should not be treated as independent evidence.

---

## 4. Open problems research has NOT solved (risks we carry)

1. Automatic grain inference (what one row represents) with accuracy numbers: no paper located; UCC discovery gives candidates only.
2. Automatic additivity/semi-additivity labelling with a benchmark; detection of "stock vs flow" from data alone (time-varying snapshots) is unproven.
3. Detection of ratio/average/derived columns and multi-column sum identities beyond pairwise algebraic constraints (BHUNT is pairwise, 2003).
4. Query-time fan-out / chasm-trap / double-counting detection for inferred joins: not located.
5. Measuring correctness of an auto-built semantic layer without gold labels (circularity; noisy public labels).
6. Calibrated confidence with local models, under distribution shift to a new schema; coverage-risk guarantees (conformal) for full SQL answers, not just schema linking.
7. End-to-end evaluation of continuous nightly maintenance after schema/data drift, including semantic-drift (column meaning changes while name and type stay).
8. Document-to-structured-data reconciliation (numbers in documents vs database) and injection resistance in the same pipeline.
9. Real enterprise performance of open 7-32B models with an auto-built semantic layer (no study located).
10. Quantization impact on SQL/typed-query accuracy for 7-32B local models (the one prior claim was withdrawn; no clean replacement located).
11. Human-in-the-loop cost: how many owner reviews are needed for acceptable correctness (not studied for auto-metadata).

---

## 5. Detailed per-area sections

Format per paper: citation | core finding | verified numbers | Design implication | Evidence | model class.

### A. Text-to-SQL with LLMs

**A1. Hong et al. (2024-2025). "Next-Generation Database Interfaces: A Survey of LLM-based Text-to-SQL." arXiv 2406.08426 (v8, 24 Nov 2025).** Survey of challenges, datasets, metrics, LLM methods. No numbers in abstract. Implication: use as map of methods, not as evidence of performance. Evidence: moderate (survey). Model class: mixed.

**A2. Liu et al. (2024-2026). "A Survey of Text-to-SQL in the Era of LLMs: Where are we, and where are we going?" arXiv 2408.05109 (v7 25 Aug 2026; DOI suggests IEEE TKDE, venue itself UNVERIFIED on page).** Surveys models, data synthesis, evaluation, error analysis; offers a rule of thumb for building solutions. No numbers. Implication: error-analysis taxonomy to seed our own error classes. Evidence: moderate.

**A3. Li et al. (2023). BIRD. "Can LLM Already Serve as A Database Interface?" arXiv 2305.03111.** 12,751 question-SQL pairs, 95 databases, 33.4 GB, 37 domains; best model at the time ChatGPT 40.08% EX vs 92.96% human; values and external knowledge matter. Implication: values matter, so value profiling/retrieval is needed. Evidence: strong as benchmark but see A9 on label errors.

**A4. Lei et al. (2024-2025). Spider 2.0. arXiv 2411.07763, ICLR 2025 oral.** 632 enterprise workflow tasks, databases often with over 1,000 columns, BigQuery/Snowflake; o1-preview code agent 21.3% vs 91.2% Spider 1.0 and 73.0% BIRD. Implication: academic scores overstate enterprise ability; schema scale and metadata search are central. Evidence: strong. Frontier.

**A5. Chen et al. (2024-2026). BEAVER. arXiv 2409.02038 (v3, 13 May 2026).** 9,128 question-SQL pairs from private data warehouses, 812 tables, 19 domains; agentic GPT-5.2 10.8%, 30.1% with all oracle subtask hints; subtask resolution a major bottleneck. Implication: the failing subtasks are exactly our pipeline stages (schema/join/domain knowledge); our offline-built layer targets these. Evidence: strong. Frontier.

**A6. Li et al. (2025). OmniSQL. arXiv 2503.02240 (v2 13 Jul 2025).** SynSQL-2.5M, 2.5M samples, over 16,000 synthetic databases; OmniSQL 7B/14B/32B. Table 5 (verified from full text): BIRD dev greedy 63.9/64.2/64.5, maj@8 66.1/65.9/67.0; Spider test 87.9/88.3/87.6; Spider2.0-SQLite 10.4/10.4/11.9 greedy; GPT-4o 61.9 BIRD dev, 14.8 Spider2.0-SQLite; DeepSeek-V3 63.2 and 12.6. Implication: best open local default candidate, but enterprise-like Spider2.0 shows about 10-13% so never trust raw generation. Evidence: moderate-strong. Local/open (7-32B).

**A7. Li et al. (2024). CodeS. arXiv 2402.16347.** Open models 1B-15B; claims SOTA open results on Spider, BIRD and robustness sets. No numbers in abstract (UNVERIFIED). Implication: precedent for small open specialists. Evidence: moderate. Local.

**A8. Gao et al. (2024). XiYan-SQL. arXiv 2411.08599 (v3).** Multi-generator ensemble, M-Schema; reported EX 75.63% BIRD, 89.65% Spider test, 69.86% SQL-Eval, 41.20% NL2GQL. Implication: M-Schema is a compact schema representation to borrow; ensemble cost may not suit local hardware. Evidence: moderate (self-reported). Mixed.

**A9. Jin et al. (2026). "Pervasive Annotation Errors Break Text-to-SQL Benchmarks and Leaderboards." arXiv 2601.08778; CIDR 2026 version titled "Text-to-SQL Benchmarks are Broken".** Error rates 52.8% BIRD Mini-Dev and 62.8% Spider 2.0-Snow; 16 agents re-evaluated; relative performance change -7% to +31%; rank change -9 to +9; Spearman 0.85 (uncorrected subset vs full dev) vs 0.32 (corrected). Implication: never calibrate our trust on public-benchmark gold labels; build a small human-verified set per customer. Evidence: moderate-strong (expert analysis, CIDR).

**A10. Kim et al. (2024). FLEX. arXiv 2409.19014.** LLM-imitating-expert execution metric; Cohen's kappa with experts 62 to 87.04; scores rise about 2.6 points on average, changing rankings. Implication: use equivalence-aware checking in evaluation. Evidence: moderate (preprint).

**A11. Zeng et al. (2025). "Taming SQL Complexity: LLM-Based Equivalence Evaluation for Text-to-SQL." arXiv 2506.09359.** LLM judging of semantic and "weak" equivalence; no numbers on page (UNVERIFIED). Evidence: weak.

**A12. Beskorovainyi (2026). "How far do on-premises open LLMs get on Text-to-SQL?" arXiv 2606.29733 (v2 20 Oct 2026).** On BIRD dev (1,534 items), zero-shot, official EX, read-only DBs: Qwen2.5-Coder 7B/14B/32B 42.6/52.0/54.9%; CodeLlama 7B/13B 23.7/26.3%. Self-correction +1.2 to +4.4 pts at 1.1-1.9x tokens (significant after Holm correction except Llama-3.3-70B). Schema linking never significantly helped (lexical linking -4.2 on Llama-3.3-70B; an embedding linker with higher table recall was not detectably different from none). Self-consistency moved accuracy at most 0.13 pt at about 5x tokens (one model). An API digit-spacing defect explained most of a 3-pt serving gap (54.5 API vs 54.9 self-hosted after repair). v2 withdraws v1's about 13-pt quantization penalty and fixes six defects. Implication: baseline expectations for local models; use execution-feedback self-correction, skip voting/linking by default; verify serving paths for tokenizer defects. Evidence: moderate (single author, corrected twice; but code and predictions released). Local/open at 16-bit.

**A13. Talaei et al. (2024). CHESS. arXiv 2405.16755 (v3).** Four-agent pipeline; Schema Selector gives about +2% and 5x fewer tokens on industrial-scale DBs; 71.10% BIRD test; about 83% fewer LLM calls than leading proprietary method. Implication: schema selection pays off in token/cost at scale. Evidence: moderate.

**A14. Maamari et al. (2024). "The Death of Schema Linking?" arXiv 2408.07702.** Skips schema linking when full schema fits; ranks first on BIRD at 71.83% (at time of writing). Implication: size-adaptive retrieval. Evidence: moderate. Frontier long-context models.

**A15. Nahid et al. (2025-2026). "Rethinking Schema Linking." arXiv 2510.14296 (v2).** Bidirectional retrieval; narrows full-schema vs perfect-schema gap by 50%; improves schema recall and cuts false positives on BIRD and Spider. Implication: when retrieval is needed, use table-first and column-first bidirectional retrieval. Evidence: moderate.

**A16. Huang et al. (2024). "Large Language Models Cannot Self-Correct Reasoning Yet." arXiv 2310.01798, ICLR 2024.** Intrinsic self-correction (no external feedback) often does not help and can hurt on reasoning. Implication: correct only with external signals (execution, validators). Evidence: strong (widely replicated; reasoning, not SQL specifically).

**A17. Gao et al. (2023-2024). DAIL-SQL. arXiv 2308.15363 (PVLDB 2024 per search listing).** Benchmarks question representation, example selection and organization; 86.6% EX on Spider; token efficiency. Implication: example selection quality and token cost matter; informs few-shot retrieval design. Evidence: moderate (Spider, old frontier).

**A18. Yao et al. (2025-2026). Arctic-Text2SQL-R1. arXiv 2505.20315 (v2).** RL with execution-correctness-only reward; claims SOTA across six benchmarks, 7B model beating prior 70B-class systems; value retrieval and majority voting at inference. No percentages in abstract (UNVERIFIED). Implication: small RL-trained models can be competitive; value retrieval is a recognized component. Evidence: moderate (self-reported).

### B. Semantic layer vs raw text-to-SQL; intermediate representations

**B1. Rumiantsau & Fokeev (2026). "Semantic Layers for Reliable LLM-Powered Data Analytics." arXiv 2604.25149 (28 Apr 2026).** Claude Opus 4.7, Sonnet 4.6, GPT-5.4; 100 questions (analysis n=99), Cleaned Contoso Retail in ClickHouse; schema-only vs schema+4 KB hand-written markdown. Raw 50.5/46.5/45.5%; with doc 67.7/68.7/68.7% (+17.2/+22.2/+23.2 pp); Wilson 95% CI with doc 58.0-76.1 / 59.0-77.0; all deltas significant (McNemar p<=0.0015); models indistinguishable within a condition. Error classes (qualitative): multi-fact-table ambiguity; snapshot vs flow (summing inventory snapshots across dates inflated about 1000x); calculated metrics approximated; implicit defaults/sentinels; time anchoring. Residual about 30% failures: percentiles, correlations, complex CTEs, ambiguous questions. Hallucination rate NOT reported. Limitations: single dataset, doc written by analyst who saw data, same-family judge, vendor affiliation (Cube), context form not runtime layer. Implication: semantic content (measures, snapshot semantics, defaults, anchors) is the right thing to generate; the five error classes are the checklist for our auto-builder and a regression test set. Evidence: moderate-weak (single dataset). Frontier.

**B2. Kim et al. (2026). "A Semantic-Layer-Mediated Agent for NL to SQL over Heterogeneous Enterprise Databases." arXiv 2606.31041 (30 Jun 2026).** Agent over curated semantic layer, Semantic Model Query IR, deterministic dialect compiler; Gemini 3 Pro 94.15% EX on 547-task Spider2-snow (third on leaderboard). Discusses layer quality vs overfitting. Implication: typed IR + deterministic compiler is the performing architecture, but semantic layer was curated, and Spider2-snow labels are 62.8% erroneous by expert review (see A9), so treat 94% as relative, not absolute. Evidence: weak-moderate. Frontier.

**B3. Guo et al. (2019). IRNet / SemQL. arXiv 1905.08205.** Schema linking, grammar-based SemQL, deterministic SemQL to SQL; 46.7% on Spider, +19.5 absolute. Implication: precedent for IR plus deterministic compile. Evidence: moderate (old, pre-LLM).

**B4. Gan et al. (2021). NatSQL. arXiv 2109.05153.** IR removing nested subqueries/set ops, fewer schema items to link; reports gains over other IRs on Spider (no numbers on page). Implication: simplify the target language, avoid nesting. Evidence: moderate (pre-LLM).

**B5. Scholak et al. (2021). PICARD. arXiv 2109.05093, EMNLP 2021.** Incremental parsing rejects invalid tokens; turns fine-tuned T5 into SOTA on Spider/CoSQL. Implication: syntax-constrained decoding works for fine-tuned seq2seq. Evidence: moderate (pre-LLM era).

### C. Automatic metadata / semantic generation

**C1. Shkapenyuk et al. (2025). "Automatic Metadata Extraction for Text-to-SQL." arXiv 2505.19988.** Profiling, query-log analysis, SQL-to-text. On 500-question BIRD MiniDev subset with GPT-4o: none 49.8; BIRD-supplied 59.6 (72.0 with hints); profiling 61.2 (72.6); fused 63.2 (73.0). Schema linking: full 61.2/71.2, theirs 63.2/73.0, perfect 69.0/77.4. About 25-27% of field-equality constraints used in dev queries are not documented in the schema. BIRD test 67.41% (no hints) / 77.14% (with hints). Implication: profiling-derived metadata can replace manual metadata; use data, not names; query logs recover undeclared joins. Evidence: moderate. Frontier.

**C2. Wretblad et al. (2024). "Synthetic SQL Column Descriptions." arXiv 2408.04691 (v4).** LLM-generated column descriptions consistently improve text-to-SQL (esp. GPT-4o, Qwen2 72B, Mixtral 8x22B); LLM descriptions with superfluous info beat gold; inherently ambiguous columns need manual expert input. Implication: auto-describe all columns, flag ambiguous ones for review. Evidence: moderate. Large open/frontier models.

**C3. Hulsebos et al. (2019). Sherlock. arXiv 1905.10688.** 686,765 VizNet columns, 78 DBpedia types, 1,588 features; support-weighted F1 0.89. Implication: single-column semantic types from value features; header-label supervision limitations. Evidence: moderate.

**C4. Zhang et al. (2019-2020). Sato. arXiv 1911.06311.** Adds table context; weighted F1 0.925, macro F1 0.735. Implication: use table context; macro F1 shows rare types are weak. Evidence: moderate.

**C5. Suhara et al. (2021-2022). Doduo. arXiv 2104.01785.** Whole-table PLM for column types and relations; up to +4.0% type and +11.9% relation; can beat previous best with 8 tokens/column. Implication: compact serialization works. Evidence: moderate.

**C6. Deng et al. (2020). TURL. arXiv 2006.14806 (v2).** Structure-aware Transformer pre-trained on about 570K Wikipedia tables, six table-understanding tasks; author list not shown on fetched page (UNVERIFIED). Implication: web-table pretraining; transfers partially to enterprise. Evidence: moderate.

**C7. Korini & Bizer (2023). "Column Type Annotation using ChatGPT." arXiv 2306.00745 (v2).** Zero/one-shot F1 above 85% with instructions and a two-step pipeline; RoBERTa needs 356 fine-tuning examples for similar F1. Implication: LLM can annotate column semantic types with a closed vocabulary; closed-world vocabularies reduce error. Evidence: moderate. Frontier (ChatGPT).

**C8. Rizzi (2025). "Using ChatGPT to refine draft conceptual schemata in supply-driven design of multidimensional cubes." arXiv 2502.02238.** Qualitative claims that prompt engineering improves refinement; no numbers on page. Implication: LLM-as-refiner for draft cube schemata is plausible but unquantified. Evidence: weak.

### D. Join / foreign key discovery

**D1. Papenbrock et al. (2015). BINDER. PVLDB 2015 (paper title "Divide & Conquer-based Inclusion Dependency Discovery").** Unary and n-ary IND discovery; up to 26x faster than SPIDER (unary) and over 2500x faster than MIND (n-ary). Implication: scalable exact IND discovery. Evidence: strong.

**D2. Dürsch et al. (CIKM 2019). "Inclusion Dependency Discovery: An Experimental Evaluation of Thirteen Algorithms."** De Marchi best in memory; BINDER best general purpose; FAIDA fastest n-ary if false positives tolerable; SINDY fastest unary with at least 8 cores; even the fastest exhaust memory/disk. Implication: use BINDER-class exact unary pass; FAIDA-class sketches for n-ary with verification. Evidence: strong.

**D3. Rostin et al. (WebDB 2009). "A Machine Learning Approach to Foreign Key Discovery."** Ten SQL-computable features (Coverage, ColumnName, OutOfRange, ValueLengthDiff, TypicalNameSuffix, table size ratio...). Leave-one-database-out F 0.71-1.0; averages NaiveBayes 0.846, SVM 0.78, J48 0.930; MSD held-out J48 0.78; adding 10% sampled MSD INDs raised it to 0.99. MSD ground truth partial (526 of 673 reviewed INDs true). Implication: a small trained classifier on cheap features works across domains, but needs per-database labels for hard cases; active learning with owner feedback is justified. Evidence: moderate (old, six datasets).

**D4. Zhang et al. (PVLDB 3(1), 2010). "On Multi-Column Foreign Key Discovery."** Randomness test using Quantile-EMD; TPC-H F above 0.8 (F about 0.95 without column names; 1.0 with); TPC-E F below 0.6 vs declared constraints (P=1, R=0.89, F=0.94 with extended valid set and name filter); IMDB F=1 with name filtering; Wikipedia F above 0.8. Implication: accidental-inclusion filter via value-distribution randomness; multi-column keys are possible but not complete. Evidence: moderate.

**D5. Jiang & Naumann (2019). HoPF. J. Intelligent Information Systems.** PK recall 88%, FK recall 91% on average; 31/32 TPC-E PKs; MusicBrainz 141 vs 161 true FKs with PKs first; filters: RHS unique, non-null, PK-subset-of-PK consecutive-run removal, one-PK-per-FK, no cycles. Implication: our accidental-inclusion filters. Evidence: moderate-strong.

**D6. Lin, He, Chaudhuri (PVLDB 2023). Auto-BI. arXiv 2306.12515.** k-MCA global schema graph; over 0.9 F1 on 100K+ real BI models and 4 TPC benchmarks; scales to about 100 tables sub-second. Implication: global optimization with a connected-schema prior reduces join errors. Evidence: moderate-strong.

**D7. Tripathi et al. (2026). "Scalable Join Inference for Large Context Graphs." arXiv 2603.04176.** Statistical pruning plus LLM adjudication for PK then IND; 78-100% precision on TPC-DS, TPC-H, BIRD-Dev and production on well-structured schemas; worse on poorly normalized schemas; uses query history. Which LLM: UNVERIFIED. Implication: hybrid data-grounded design is correct; expect failure on messy schemas. Evidence: weak-moderate.

**D8. Tang et al. (2026). LLM-FK. arXiv 2603.07278.** Four-agent pipeline; F1 above 93% across five benchmarks; +15% over baselines on MusicBrainz; shrinks candidate space by 2-3 orders of magnitude without losing true FKs. Which LLM: UNVERIFIED. Implication: unique-key decomposition prunes search; multi-agent consistency check across the schema. Evidence: weak-moderate.

**D9. Accidental inclusion summary.** Coincidental INDs arise with small domains, auto-increment IDs, status codes, dates. Filters verified in D3-D5: referenced-side uniqueness, consecutive-run keys, distribution randomness (EMD), out-of-range share, name and suffix cues, one reference per column, cycle rejection. No paper located giving a pure statistical-significance test on domain size (the statement is not backed beyond the above heuristics).

### E. Additivity / summarizability / multidimensional design

**E1. Lenz & Shoshani (SSDBM 1997). "Summarizability in OLAP and Statistical Data Bases."** Three necessary (and claimed sufficient) conditions for summarizability, checkable using semantic knowledge or inspecting the database. Condition names not shown on fetched page (UNVERIFIED; commonly disjointness, completeness, type compatibility). Implication: encode type compatibility (measure type vs aggregate function) as explicit rules; completeness and disjointness can be checked from data. Evidence: strong (foundational), but pre-LLM.

**E2. Mazon et al. (2009). "A survey on summarizability issues in multidimensional modeling." Data & Knowledge Engineering (DOI prefix; authors/journal not shown on page, taken from search listing; UNVERIFIED).** Reviews modelling approaches and mechanisms to avoid summarizability problems; semantic gap between conceptual and logical models. Implication: keep a conceptual measure/dimension model separate from physical tables. Evidence: moderate.

**E3. Hurtado & Mendelzon (ICDT 2001). "Reasoning about Summarizability in Heterogeneous Multidimensional Schemas."** Relaxes total rollup functions; constraints on dimension instances to test summarizability. Implication: non-total hierarchies (missing parents) break roll-up correctness; test with data. Evidence: moderate (theory).

**E4. Horner & Song (ER 2005). "A taxonomy of inaccurate summaries and their management in OLAP systems."** Located via search listing, page content NOT fetched: UNVERIFIED beyond title. Not used for any claim.

**E5. Romero & Abello (2009). "A Survey of Multidimensional Modeling Methodologies." IJDWM 5(2).** 17 works classified demand-driven / supply-driven / hybrid; hybrid is ideal; most are semi-automatic; fact identification mostly manual; heuristics (numeric attributes, cardinality) only suggest candidates; factless facts overlooked. Implication: we must output ranked candidates with evidence, not final labels. Evidence: moderate.

**E6. Brown & Haas (VLDB 2003). BHUNT.** Fuzzy algebraic constraints on column pairs (difference/sum/product within bump intervals) via sampled values; tolerance-interval sample sizing; 2.3 TB TPC-D-like test, discovery about 4 min, up to 6.83x query speedup, none of the discovered constraints were fuzzy. Implication: a sampled, pairwise "A+B=C / A-B in range" detector is established; multi-column and cross-table identities are not. Evidence: weak-moderate for our purpose.

### F. Data profiling and dependency discovery

**F1. Abedjan, Golab, Naumann. "Profiling Relational Data: A Survey." VLDB Journal 2015 (the fetched author-hosted manuscript did not state the venue; the DOI 10.1007/s00778-015-0389-y appeared in search; venue/year inferred, partly UNVERIFIED).** Taxonomy: single-column (cardinalities, distributions, patterns, data types, domain classification), multi-column (correlation, clusters, sketches), dependencies (UCC, IND, FD; conditional/approximate variants). Minimal UCC of size k is NP-complete; column-based methods suit many rows, row-based suit wide tables; FD naive search prohibitive; approximate/partial variants often cheaper via sampling. Implication: profiling budgets and algorithm choice by table shape. Evidence: strong.

**F2. Papenbrock et al. (PVLDB 8(10), 2015). "Functional Dependency Discovery: An Experimental Evaluation of Seven Algorithms."** Lattice methods (TANE/FUN/DFD) scale linearly in rows; agree-set methods quadratically; all exponential in columns; TANE out of memory at about 40 columns; DFD inapplicable beyond about 30; Fdep best for many columns, few rows; none scales to hundreds of columns and millions of rows. Implication: restrict FD search to bounded width or use sampled approximate methods. Evidence: strong.

**F3. Schelter et al. (PVLDB 11(12), 2018). Deequ.** Declarative constraints as unit tests; incremental state-based metrics for append-only data; constraint suggestion from profiling (human in the loop); anomaly detection on metric time series (online normal detector). Incremental runtime flat for single-pass metrics; slower than batch for all-unique columns (histogram grows). Implication: model for nightly profile refresh and drift alarms. Evidence: moderate-strong.

### G. Schema evolution, drift, incremental maintenance

**G1. Schirmer et al. (EDBT 2019). DynFD.** First algorithm maintaining FDs under inserts/updates/deletes; over an order of magnitude faster than re-running HyFD for small and medium batches; advantage shrinks for large batches. Evidence: moderate.

**G2. Xu et al. (2026). EAIFD. arXiv 2601.16025.** Incremental FD discovery via difference-set hypergraph; up to about order-of-magnitude runtime speedup and over two orders of magnitude memory reduction vs existing algorithms. Preprint. Evidence: weak-moderate.

**G3. Liu et al. (2024-2025). Magneto. arXiv 2412.08194 (v2).** Small LM retrieval plus LLM reranking for schema matching, small LMs fine-tuned on LLM-generated data; new biomedical benchmark; no numbers on page (UNVERIFIED). Implication: two-stage matching suits renamed/split columns after drift. Evidence: moderate.

**G4. Curino, Moon, Zaniolo (PVLDB 1(1), 2008). PRISM.** Located by search listing; page content not fetched. Cited only as the foundational schema-modification-operator approach; no claims used (UNVERIFIED).

### H. Synthetic question generation; evaluation

**H1. Caferoglu et al. (2025). SING-SQL. arXiv 2509.25672.** Schema split into sub-schemas, multi-complexity query generation, LLM-judge/executability/repair/column-balancing filters, no logs needed. SingSQL-LM-3B-R64: 82.87% Soft F1 and 73.03% EX upper bound with 32 candidates on a BIRD subset; +16.21 Soft F1 / +12.36 EX over best 3B baseline; 1.5B +9.30/+4.49; schema-free fine-tuning with schema-only inference most robust. Implication: per-database synthetic data is feasible for tuning and tests. Evidence: moderate-weak (subset; upper-bound metric over 32 candidates is not single-answer accuracy).

**H2. Guo et al. (2025). SQLForge. arXiv 2505.13725 (DOI suggests Findings of ACL 2025; venue not on page).** SQL-to-question back-translation to check semantic consistency; SQLForge-LM Spider dev 85.7%, BIRD dev 59.8%. Implication: round-trip checks filter some errors but share the generator's bias. Evidence: moderate.

**H3. Es et al. (2023-2025). RAGAS. arXiv 2309.15217.** Reference-free RAG metrics (retrieval quality, faithfulness, generation quality). No numbers. Evidence: moderate; judge-dependent.

**H4. Saad-Falcon et al. (2023-2024). ARES. arXiv 2311.09476.** Synthetic training data for lightweight judges of context relevance, faithfulness, answer relevance; prediction-powered inference from a few hundred human labels on eight tasks. Implication: add statistical correction with a small human set. Evidence: moderate.

**H5. Evaluation caveats from A9/A10.** See above.

### I. Calibration, abstention, selective prediction

**I1. Somov & Tutubalina (AAAI 2025). "Confidence Estimation for Error Detection in Text-to-SQL Systems." arXiv 2501.09527.** Entropy-based selective classifiers; T5 better calibrated than in-context GPT-4 and decoder-only Llama 3; detects irrelevant-question errors better than incorrect-generation errors. Evidence: moderate. Mixed.

**I2. Entezari Maleki, Pourreza, Rafiei (2025). "Confidence Estimation for Text-to-SQL in LLMs." arXiv 2508.14056.** Consistency-based best among black-box; SQL-syntax-aware logit methods help white-box; execution grounding improves both. No numbers on page. Evidence: moderate.

**I3. Voss (2026). "Calibrated Confidence Estimation for Tabular Question Answering." arXiv 2604.12491.** Five methods, five LLMs, two benchmarks; smooth ECE 0.35-0.64; self-evaluation AUROC 0.42-0.76; perturbation methods 0.78-0.86; Multi-Format Agreement cuts ECE 44-63%, mean AUROC 0.80 on TableBench; ensemble 0.74 to 0.82. Implication: re-serialization agreement is a cheap confidence signal for tables. Evidence: moderate-weak (single author preprint). Frontier APIs (e.g., GPT-4o-mini; full list UNVERIFIED).

**I4. Richardson (2026). "What Predicts Correctness in Text-to-SQL?" arXiv 2607.06799.** Black-box signals AUROC 0.61-0.68 (string self-consistency 0.675); log-prob 0.67; LLM judges 0.72-0.78; two-provider ensemble 0.82 AUROC, ECE 0.03, answers 27% at 24% selective risk; fine-tuned verifiers 0.77-0.79 in-distribution but about 0.66 on unseen schemas; scaling to 7B, schema diversity and distillation did not close the gap. Implication: critical for a local product; do not rely on a local fine-tuned verifier; combine deterministic checks. Evidence: moderate (hard multi-table BIRD/Spider, preprint). Mix: frontier judges, small fine-tuned local verifiers.

**I5. Chen et al. (2025). Reliable Text-to-SQL with Adaptive Abstention (RTS). arXiv 2501.10858.** Conformal-style Branching Point Prediction on hidden states gives probabilistic guarantees on schema linking; near-perfect schema linking accuracy on BIRD with human only when needed. No numbers on page. Evidence: weak-moderate. Needs white-box access (fits local models).

**I6. Lee et al. (2024). TrustSQL. arXiv 2403.15879.** Penalty-based scoring rewarding abstention on infeasible questions; scoring well under heavy penalties is hard. Evidence: moderate.

**I7. Tian et al. (2026). BAR-SQL. arXiv 2601.10318.** Boundary-aware enterprise NL2SQL; 91.48% on self-built Ent-SQL-Bench. Evidence: weak.

**I8. Wen et al. (2024-2025). "Know Your Limits: A Survey of Abstention in LLMs." arXiv 2407.18418 (TACL listing).** Abstention from query, model, human-values perspectives. Evidence: moderate (survey).

**I9. Angelopoulos et al. (ICLR 2024). "Conformal Risk Control." arXiv 2208.02814.** Controls expected monotone loss with finite-sample guarantee tight to O(1/n); extends to distribution shift. Implication: usable to set an abstention threshold with guaranteed expected error rate IF calibration data are exchangeable with deployment; schema drift violates this. Evidence: strong (statistical theory).

**I10. Brown, Cai, DasGupta (Statistical Science 2001). "Interval Estimation for a Binomial Proportion."** Wald interval unreliable; use Wilson or Jeffreys for small n, Agresti-Coull for larger n. Clopper-Pearson (1934) and Wilson (1927) originals were NOT located; cited through this paper only (the abstract page does not state the Clopper-Pearson verdict; UNVERIFIED). Implication: report Wilson intervals for per-database accuracy estimates from small held-out sets. Evidence: strong.

### J. Retrieval for structured knowledge

**J1. Wang et al. (2023-2025). DBCopilot. arXiv 2312.03463.** Schema routing with differentiable search index; trained with reverse schema-to-question generation, no manual labels. No numbers on page. Evidence: moderate.

**J2. Eben et al. (2025). RASL. arXiv 2507.23104.** Splits schema/metadata into semantic units indexed separately, table-first. No numbers. Evidence: weak-moderate.

**J3. Cormack, Clarke, Buttcher (SIGIR 2009). RRF.** Score = sum of 1/(60 + rank) across rankings; k=60 from pilot; RRF MAP 0.2145 vs 0.2016 best single in pilot; beat Condorcet and CombMNZ in the pilot, best on several TREC runs, comparable to CombMNZ on LETOR 3. Implication: parameter-free fusion of BM25 and dense. Evidence: strong (old but replicated broadly; verified from source).

**J4. Akarsu et al. (2026). "From BM25 to Corrective RAG." arXiv 2604.01733.** Ten strategies on 23,088 financial queries over 7,318 text-and-table documents: hybrid + neural rerank Recall@5 0.816, MRR@3 0.605; BM25 beats SOTA dense; query expansion and adaptive retrieval help little for numeric queries; contextual retrieval consistent gains. Evidence: moderate-weak.

**J5. Liu et al. (TACL 2024). "Lost in the Middle." arXiv 2307.03172.** Accuracy drops when relevant info is in the middle of long context. Implication: put the most relevant schema/semantic items at start/end; supports retrieval/shortlisting over dumping everything. Evidence: strong.

**J6. Qu et al. (2024). "Is Semantic Chunking Worth the Computational Cost?" arXiv 2410.13070.** No consistent gain justifying cost on three tasks. **Shaukat et al. (2026). arXiv 2603.06976.** 36 methods, 6 domains, 5 embedding models; Paragraph Group Chunking nDCG@5 about 0.459, P@1 about 24%, Hit@5 about 59%; fixed-size char chunking below 0.244 nDCG@5, P@1 2-3%. Implication: structure-aware chunking (headings/paragraphs) with modest size. Evidence: moderate.

**J7. Edge et al. (2024). GraphRAG. arXiv 2404.16130.** Entity graph plus community summaries for global questions over about 1M-token corpora; better comprehensiveness and diversity than vanilla RAG. **Guo et al. (2024). LightRAG. arXiv 2410.05779.** Graph plus vectors, dual-level retrieval, incremental updates; no numbers on page. **Han et al. (2025-2026). arXiv 2502.11371** and **Xiang et al. (2025-2026). arXiv 2506.05690 (GraphRAG-Bench).** Task-dependent strengths; GraphRAG often under-performs vanilla RAG; hybrids help. Implication: skip graph indexing for documents unless corpus-level summarization is a requirement; our structured graph is the schema, not extracted entities. Evidence: moderate.

**J8. Value retrieval / few-shot retrieval.** Covered by CHESS (A13), 2505.19988 (C1, LSH over field values), Arctic-Text2SQL-R1 (A18), DAIL-SQL (A17). No independent controlled study isolating value retrieval was located.

### K. Security

**K1. Greshake et al. (2023). Indirect Prompt Injection. arXiv 2302.12173.** Instructions planted in retrieved data can hijack LLM-integrated apps (Bing GPT-4 chat, code completion); taxonomy of data theft, worming, contamination; mitigations lacking. Evidence: strong.

**K2. Zou et al. (2024). PoisonedRAG. arXiv 2402.07867.** Five malicious texts per target question in a database of millions reach 90% attack success; tested defenses insufficient. Evidence: strong.

**K3. Pedro et al. (2023-2025). P2SQL. arXiv 2308.01990.** Prompt-to-SQL injections in Langchain apps; 7 LLMs tested; widespread; 4 defenses proposed. Evidence: moderate.

**K4. Lin et al. (SIGMOD 2026). ToxicSQL. arXiv 2503.05445.** Backdoor in fine-tuned text-to-SQL models; 0.44% poisoned data gives 79.41% attack success. Evidence: moderate-strong.

**K5. Miyamoto et al. (2026). PCC-SQL. arXiv 2607.12341.** Column-use policy via grammar-level logit masks; 0% leakage rate on supported fragment and up to 88.7% coverage on Spider-CU with three open models; at most 10% more tokens. Evidence: moderate-weak (preprint).

**K6. Debenedetti et al. (2025). CaMeL. arXiv 2503.18813.** Separates control and data flow with capabilities; 77% tasks with provable security vs 84% undefended on AgentDojo. **Beurer-Kellner et al. (2025). Design Patterns for Securing LLM Agents. arXiv 2506.08837.** Patterns trading utility for security. **Debenedetti et al. (2024). AgentDojo. arXiv 2406.13352.** 97 tasks, 629 security test cases; tools returning data hijack agents. Evidence: moderate-strong.

### L. Local LLM serving

**L1. Geng et al. (2025). JSONSchemaBench. arXiv 2501.10868.** 10K real schemas, six frameworks; Guidance best open-source compliance (e.g., GitHub Hard 0.69 vs Outlines 0.06); Guidance empirical coverage on Llama-3.2-1B 0.86 (Easy) and 0.41 (Hard) vs LM-only 0.65 and 0.13; constrained engines beat unconstrained by about 3 pts on three reasoning tasks (GSM8K 83.8 vs 80.1); about 50% speedup claimed in one setup. Evidence: moderate-strong.

**L2. Dong et al. (2024-2025). XGrammar. arXiv 2411.15100.** Up to 100x faster grammar-constrained decoding vs prior engines; near-zero end-to-end overhead. Evidence: moderate. (Compliance/coverage lower than Guidance on JSONSchemaBench, per L1.)

**L3. Tam et al. (2024). "Let Me Speak Freely?" arXiv 2408.02442.** Format restrictions degrade reasoning, stricter is worse. Evidence: moderate (contested; some critics later argued prompt design confounds, not located here).

**L4. Ray (2026). "The Constraint Tax." arXiv 2605.26128.** 15,000 generations on Qwen2.5-0.5B/1.5B and SmolLM2-1.7B: schema validity 61.5 to 100%, answer accuracy 19.7 to 11.0%, wrong-valid outputs 49.5 to 88.9%; calendar tool-call task Qwen2.5-1.5B 91.5% to 48.0%. Proposes "reason free, constrain late". Evidence: weak-moderate (single author; models far smaller than ours).

**L5. Lee et al. (IJCAI 2025). "Exploring the Trade-Offs: Quantization Methods, Task Difficulty, and Model Size..." arXiv 2409.11055 (earlier title "A Comprehensive Evaluation of Quantized Instruction-Tuned LLMs: An Experimental Analysis up to 405B").** 1B-405B, four methods, 13 datasets: FP8 most robust; AWQ tends to beat GPTQ; small models lose much at 4-bit, 70B stable; quantized models struggle with instruction-following and hallucination detection; LLM-judge shows large drops in coding. Evidence: moderate-strong (general, not SQL-specific).

**L6. Rathor & Azzam (2026). arXiv 2607.25583.** T5-small 60M on WikiSQL: LoRA r16 59.6 vs full FT 71.2 EM; QLoRA INT8 52.8, NF4 53.2. Not a model of our scale (shown only for completeness). Evidence: weak.

**L7. Alfarizy et al. (2026). "Does MoE Actually Help Inference on Consumer and Edge Hardware?" arXiv 2606.21428.** OLMoE-1B-7B vs dense via llama.cpp: about 10% behind on M2 Pro, about 31% behind on Jetson Orin Nano 8 GB, 2.1x energy per token; cost tracks total, not active, parameters. Evidence: weak (one MoE model, two devices).

---

## 6. Bibliography (all fetched; link = page used)

arXiv IDs resolve at https://arxiv.org/abs/<id>.

Text-to-SQL, benchmarks, surveys
1. Li et al. 2023. BIRD. arXiv 2305.03111. https://arxiv.org/abs/2305.03111
2. Lei et al. 2024. Spider 2.0. ICLR 2025. arXiv 2411.07763. https://arxiv.org/abs/2411.07763
3. Chen et al. 2024-26. BEAVER. arXiv 2409.02038. https://arxiv.org/abs/2409.02038
4. Li et al. 2025. OmniSQL. arXiv 2503.02240. https://arxiv.org/abs/2503.02240
5. Gao et al. 2024. XiYan-SQL. arXiv 2411.08599. https://arxiv.org/abs/2411.08599
6. Li et al. 2024. CodeS. arXiv 2402.16347. https://arxiv.org/abs/2402.16347
7. Hong et al. 2024-25. Next-Generation Database Interfaces (survey). arXiv 2406.08426. https://arxiv.org/abs/2406.08426
8. Liu et al. 2024-26. Survey of Text-to-SQL in the Era of LLMs. arXiv 2408.05109. https://arxiv.org/abs/2408.05109
9. Talaei et al. 2024. CHESS. arXiv 2405.16755. https://arxiv.org/abs/2405.16755
10. Maamari et al. 2024. Death of Schema Linking? arXiv 2408.07702. https://arxiv.org/abs/2408.07702
11. Beskorovainyi 2026. How far do on-premises open LLMs get on Text-to-SQL? arXiv 2606.29733. https://arxiv.org/abs/2606.29733
12. Gao et al. 2023. DAIL-SQL. arXiv 2308.15363. https://arxiv.org/abs/2308.15363
13. Yao et al. 2025. Arctic-Text2SQL-R1. arXiv 2505.20315. https://arxiv.org/abs/2505.20315
14. Jin et al. 2026. Pervasive Annotation Errors. arXiv 2601.08778. https://arxiv.org/abs/2601.08778
15. Kim et al. 2024. FLEX. arXiv 2409.19014. https://arxiv.org/abs/2409.19014
16. Zeng et al. 2025. Taming SQL Complexity. arXiv 2506.09359. https://arxiv.org/abs/2506.09359
17. Huang et al. 2024. LLMs Cannot Self-Correct Reasoning Yet. arXiv 2310.01798. https://arxiv.org/abs/2310.01798
18. Nahid et al. 2025-26. Rethinking Schema Linking. arXiv 2510.14296. https://arxiv.org/abs/2510.14296
19. Wang et al. 2023-25. DBCopilot. arXiv 2312.03463. https://arxiv.org/abs/2312.03463
20. Eben et al. 2025. RASL. arXiv 2507.23104. https://arxiv.org/abs/2507.23104

Semantic layer, IR, constrained decoding
21. Rumiantsau & Fokeev 2026. Semantic Layers for Reliable LLM-Powered Data Analytics. arXiv 2604.25149. https://arxiv.org/abs/2604.25149
22. Kim et al. 2026. Semantic-Layer-Mediated Agent. arXiv 2606.31041. https://arxiv.org/abs/2606.31041
23. Guo et al. 2019. IRNet. arXiv 1905.08205. https://arxiv.org/abs/1905.08205
24. Gan et al. 2021. NatSQL. arXiv 2109.05153. https://arxiv.org/abs/2109.05153
25. Scholak et al. 2021. PICARD. EMNLP 2021. arXiv 2109.05093. https://arxiv.org/abs/2109.05093

Metadata and semantic types
26. Shkapenyuk et al. 2025. Automatic Metadata Extraction for Text-to-SQL. arXiv 2505.19988. https://arxiv.org/abs/2505.19988
27. Wretblad et al. 2024. Synthetic SQL Column Descriptions. arXiv 2408.04691. https://arxiv.org/abs/2408.04691
28. Hulsebos et al. 2019. Sherlock. arXiv 1905.10688. https://arxiv.org/abs/1905.10688
29. Zhang et al. 2019. Sato. arXiv 1911.06311. https://arxiv.org/abs/1911.06311
30. Suhara et al. 2021. Doduo (Annotating Columns with Pre-trained Language Models). arXiv 2104.01785. https://arxiv.org/abs/2104.01785
31. Deng et al. 2020. TURL. arXiv 2006.14806. https://arxiv.org/abs/2006.14806
32. Korini & Bizer 2023. Column Type Annotation using ChatGPT. arXiv 2306.00745. https://arxiv.org/abs/2306.00745
33. Rizzi 2025. Using ChatGPT to refine draft conceptual schemata. arXiv 2502.02238. https://arxiv.org/abs/2502.02238

Joins, INDs, FKs
34. Tripathi et al. 2026. Scalable Join Inference for Large Context Graphs. arXiv 2603.04176. https://arxiv.org/abs/2603.04176
35. Tang et al. 2026. LLM-FK. arXiv 2603.07278. https://arxiv.org/abs/2603.07278
36. Lin, He, Chaudhuri 2023. Auto-BI. PVLDB 16. arXiv 2306.12515. https://arxiv.org/abs/2306.12515 ; https://www.vldb.org/pvldb/vol16/p2578-he.pdf
37. Zhang et al. 2010. On Multi-Column Foreign Key Discovery. PVLDB 3(1). https://www.comp.nus.edu.sg/~ooibc/vldb10-pkfk.pdf
38. Rostin et al. 2009. A Machine Learning Approach to Foreign Key Discovery. WebDB. https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/2009/WebDB09_crc.pdf
39. Papenbrock et al. 2015. Divide & Conquer-based IND Discovery (BINDER). PVLDB. https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/PDFs/2015_papenbrock_divide.pdf
40. Dürsch et al. 2019. IND Discovery: Thirteen Algorithms. CIKM. https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/PDFs/2019_duersch_inclusion.pdf
41. Jiang & Naumann 2019. Holistic primary key and foreign key detection (HoPF). JIIS. https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/PDFs/2020_jiang_holistic.pdf

Summarizability, multidimensional design, profiling
42. Lenz & Shoshani 1997. Summarizability in OLAP and Statistical Data Bases. SSDBM. https://www.sciweavers.org/node/173071
43. Mazon et al. 2009. A survey on summarizability issues in multidimensional modeling. DKE (partial verification). https://www.datalearner.com/academic/journal-papers/0169-023X/volumes-and-issues/222/paper-detail/32882
44. Hurtado & Mendelzon 2001. Reasoning about Summarizability in Heterogeneous Multidimensional Schemas. ICDT. https://link.springer.com/doi/10.1007/3-540-44503-X_24
45. Romero & Abello 2009. A Survey of Multidimensional Modeling Methodologies. IJDWM 5(2). https://www.cs.upc.edu/~aabello/publications/09.IJDWM.pdf
46. Brown & Haas 2003. BHUNT. VLDB. https://mail.vldb.org/archives/website/2003/papers/S20P03.pdf
47. Abedjan, Golab, Naumann 2015. Profiling Relational Data: A Survey. VLDBJ. https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/2015/dataprofiling_main.pdf
48. Papenbrock et al. 2015. FD Discovery: Experimental Evaluation of Seven Algorithms. PVLDB 8(10). https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/PDFs/2015_papenbrock_functional.pdf

Drift and maintenance
49. Schirmer et al. 2019. DynFD. EDBT. https://hpi.de/oldsite/fileadmin/user_upload/fachgebiete/naumann/publications/PDFs/2019_schirmer_dynfd.pdf
50. Xu et al. 2026. EAIFD. arXiv 2601.16025. https://arxiv.org/abs/2601.16025
51. Schelter et al. 2018. Automating Large-Scale Data Quality Verification (Deequ). PVLDB 11(12). https://www.vldb.org/pvldb/vol11/p1781-schelter.pdf
52. Liu et al. 2024-25. Magneto. arXiv 2412.08194. https://arxiv.org/abs/2412.08194

Synthetic data and evaluation
53. Caferoglu et al. 2025. SING-SQL. arXiv 2509.25672. https://arxiv.org/abs/2509.25672
54. Guo et al. 2025. SQLForge. arXiv 2505.13725. https://arxiv.org/abs/2505.13725
55. Es et al. 2023. RAGAS. arXiv 2309.15217. https://arxiv.org/abs/2309.15217
56. Saad-Falcon et al. 2023. ARES. arXiv 2311.09476. https://arxiv.org/abs/2311.09476

Calibration and abstention
57. Somov & Tutubalina 2025. Confidence Estimation for Error Detection in Text-to-SQL. AAAI 2025. arXiv 2501.09527. https://arxiv.org/abs/2501.09527
58. Entezari Maleki et al. 2025. Confidence Estimation for Text-to-SQL in LLMs. arXiv 2508.14056. https://arxiv.org/abs/2508.14056
59. Voss 2026. Calibrated Confidence Estimation for Tabular QA. arXiv 2604.12491. https://arxiv.org/abs/2604.12491
60. Chen et al. 2025. Reliable Text-to-SQL with Adaptive Abstention. arXiv 2501.10858. https://arxiv.org/abs/2501.10858
61. Lee et al. 2024. TrustSQL. arXiv 2403.15879. https://arxiv.org/abs/2403.15879
62. Tian et al. 2026. BAR-SQL (Boundary-Aware NL2SQL). arXiv 2601.10318. https://arxiv.org/abs/2601.10318
63. Richardson 2026. What Predicts Correctness in Text-to-SQL? arXiv 2607.06799. https://arxiv.org/abs/2607.06799
64. Angelopoulos et al. 2024. Conformal Risk Control. ICLR. arXiv 2208.02814. https://arxiv.org/abs/2208.02814
65. Wen et al. 2024-25. Know Your Limits: A Survey of Abstention. arXiv 2407.18418. https://arxiv.org/abs/2407.18418
66. Brown, Cai, DasGupta 2001. Interval Estimation for a Binomial Proportion. Statistical Science. https://repository.upenn.edu/handle/20.500.14332/47517

Retrieval and documents
67. Cormack, Clarke, Buttcher 2009. Reciprocal Rank Fusion. SIGIR. https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf
68. Akarsu et al. 2026. From BM25 to Corrective RAG. arXiv 2604.01733. https://arxiv.org/abs/2604.01733
69. Liu et al. 2024. Lost in the Middle. TACL. arXiv 2307.03172. https://arxiv.org/abs/2307.03172
70. Qu et al. 2024. Is Semantic Chunking Worth the Computational Cost? arXiv 2410.13070. https://arxiv.org/abs/2410.13070
71. Shaukat et al. 2026. Systematic Investigation of Document Chunking Strategies. arXiv 2603.06976. https://arxiv.org/abs/2603.06976
72. Edge et al. 2024. GraphRAG. arXiv 2404.16130. https://arxiv.org/abs/2404.16130
73. Guo et al. 2024. LightRAG. arXiv 2410.05779. https://arxiv.org/abs/2410.05779
74. Han et al. 2025-26. RAG vs. GraphRAG. arXiv 2502.11371. https://arxiv.org/abs/2502.11371
75. Xiang et al. 2025-26. When to use Graphs in RAG. arXiv 2506.05690. https://arxiv.org/abs/2506.05690

Security
76. Greshake et al. 2023. Indirect Prompt Injection. arXiv 2302.12173. https://arxiv.org/abs/2302.12173
77. Zou et al. 2024. PoisonedRAG. arXiv 2402.07867. https://arxiv.org/abs/2402.07867
78. Pedro et al. 2023-25. From Prompt Injections to SQL Injection Attacks. arXiv 2308.01990. https://arxiv.org/abs/2308.01990
79. Lin et al. 2025. ToxicSQL / Are Your LLM-based Text-to-SQL Models Secure? SIGMOD 2026. arXiv 2503.05445. https://arxiv.org/abs/2503.05445
80. Miyamoto et al. 2026. PCC-SQL. arXiv 2607.12341. https://arxiv.org/abs/2607.12341
81. Debenedetti et al. 2025. Defeating Prompt Injections by Design (CaMeL). arXiv 2503.18813. https://arxiv.org/abs/2503.18813
82. Beurer-Kellner et al. 2025. Design Patterns for Securing LLM Agents. arXiv 2506.08837. https://arxiv.org/abs/2506.08837
83. Debenedetti et al. 2024. AgentDojo. arXiv 2406.13352. https://arxiv.org/abs/2406.13352

Local serving
84. Geng et al. 2025. JSONSchemaBench. arXiv 2501.10868. https://arxiv.org/abs/2501.10868
85. Dong et al. 2024-25. XGrammar. arXiv 2411.15100. https://arxiv.org/abs/2411.15100
86. Tam et al. 2024. Let Me Speak Freely? arXiv 2408.02442. https://arxiv.org/abs/2408.02442
87. Ray 2026. The Constraint Tax. arXiv 2605.26128. https://arxiv.org/abs/2605.26128
88. Lee et al. 2024-25. Exploring the Trade-Offs: Quantization Methods... (IJCAI 2025). arXiv 2409.11055. https://arxiv.org/abs/2409.11055
89. Rathor & Azzam 2026. How Small Can You Go? arXiv 2607.25583. https://arxiv.org/abs/2607.25583
90. Alfarizy et al. 2026. Does MoE Actually Help on Consumer and Edge Hardware? arXiv 2606.21428. https://arxiv.org/abs/2606.21428

Located but NOT fetched or not usable (no claims relied on): Horner & Song 2005 (ER); Curino et al. 2008 PRISM (PVLDB 1(1)); Farquhar et al. 2024 semantic entropy (Nature; fetch failed); Wilson 1927 and Clopper-Pearson 1934 (not located); SPIDER (Bauckmann et al.) and MIND (De Marchi et al.) originals (not fetched; BINDER and the 13-algorithm study were used instead).
