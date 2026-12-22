# WO-G7-PERF — Speed, accuracy and settings metadata (plan v3)

Status: proposed plan v3; not stamped (the v2 stamp is SUSPENDED 2026-12-22); needs verification and a new stamp; implementation requires the applicable PM stamp and separate authorization. Gate G7; Tier-F; Lean bar, 2026-12-21. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `W\` = `PROJECT_HQ\WORK_ORDERS\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K/docs/V6_2_GATES_G0_G10.md:14`; `K/docs/REUSE_MAP.md:19-29,60-74`; `K/config/config.schema.yaml` evaluation (:2396-2440), model.request_timeout_sec (:1907), conversation.max_answer_sec (:1947), retrieval (:2731-2756), logging (:2941). Confirm active line mappings before implementation.
- **Project sources:** `CLAUDE.md`; `PROJECT_HQ/07_DECISIONS_LOG.md` (Q1 hardware, OWN-10/12/19); `PROJECT_HQ/BACKLOG.md:24-28` (BL-PLAN-G7-01..05, each owned by G7 exactly once); `W/WO-G4-QA-plan-v2.md`; G5 refresh contract; `W/WO-G6-DOCS-plan-v2.md`; `W/WO-G9-SEC-plan-v2.md`; v2 plan; `AutoRAG_Knowledge_Layer_Refresh_Research.md:82` (kit root, G7 row) [v3-2]; `K/docs/EVALUATION.md:14,17,38` (E4, E7) [v3-2]; v1 plan + Neon challenge (`run-G7G10-plan`, `run-G7G10-planchal` result.json); PM rulings.
- No skills authorized. **No new dependency** (ranx dropped; recorded "evaluated, not adopted", same precedent as `dbt-semantic-interfaces`). Reuse stdlib `time.perf_counter`/`statistics`/`math`/`hashlib`/SQLite, pytest, existing `R/engine/audit.py`, structlog, psutil, llama-server.
- **Builder lanes:** PM records eligible builders per session. Oracle/fixtures authored by a model other than the metric builder; A7: GPT Luna never builds oracle-checked metric code it planned.
- **Review/Lean bar:** two builder sessions S-A/S-B; 2 auditors + 1 result challenger (see Review plan); findings tagged GATE-BLOCKING or BACKLOG; one fix round then verify-only; PM final judge.
- **OWN-10/19:** full schema metadata + ConfigService validation/persistence/runtime proof + existing literal scan + `W/G7-MANUAL-DRAFT.md` (index/glossary) for every G7 setting. Settings PAGE is G8.
- Standard-user single_pc, local accounts, synthetic/owner-dummy data, masking ON, English-only questions (`MSG-SEM-05`), real pinned ~0.5B GGUF (no stub), `127.0.0.1` only, zero internet at runtime.
- Backup approved kit edits to `_backup_before_G7/`; validate with `build_v64_bundle.py --check` only; never run `build_golden.py` / `run_core_harness.py`; preserve unrelated changes.

## Gate and scope

IN: fair quality/latency measurement, always-on timing/failure events, reranker enablement gate (sole owner), evidence ordering test, deterministic faithfulness report, G7 settings schema metadata + manual. OUT/BACKLOG: production-scale claims, new retrieval algorithms, LLM judges, runtime external comparison, multi-strategy ordering, settings-page UI, optional Colab/RAGAs.
DONE = kit G7 row + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Missing required evidence = HOLD.
**G7/G8 split (PM ruling, no cycle, no stub page):** G7 exit needs complete OWN-10 schema metadata (label, description, help, default, recommended, range/allowed, group, tier, lock reason) for every G7 setting + manual/index/glossary entries, proven through ConfigService and the literal scan. The settings PAGE is built only in G8; G8 exit proves every G7 key renders (G8 plan v3 DOM test). G7 never ships a placeholder page.
**[v3-1] Two-level result.** The kit G7 row (`K/docs/V6_2_GATES_G0_G10.md:14`) lists the settings page inside G7's own OWN-10 criteria and HOLD conditions. So the G7 exit is recorded as **"engineering pass, OWN-10 page open"**. A **full G7 pass** is recorded only after G8's DOM test covers every G7 key (and the target-PC run in the contract is done). No record, stamp or summary may shorten the first to "G7 passed". For G8 entry, "G7 merged and passed" means the engineering pass; for G10 entry it means the full pass.
**[v3-10] Entry:** G3 exit stamped; `g5-build`, G4 and G6 merged and passed.
**G6/G7 split:** G6 stages, licence-checks and ablates the reranker with `retrieval.rerank_enabled` locked false. G7 alone owns the enablement gate (BL-PLAN-G7-03). **G9** owns safe capacity; G7 uses only config-derived concurrency levels (1, C, C+Q) and makes no capacity claim.
POC latest always refuses; historical evidence allowed only at known age <= max_age_hours; benchmark cache states obey the same freshness/revocation rules. Consume G5 AnswerHandoff + full CacheIdentity (mode, approved_sources, mask_enabled, hidden_names_key); authorize before retrieval/cache and before release.

## G7-PERF-CONTRACT.md (frozen and PM-stamped BEFORE S-A; question-set and sample hashes added before measuring [v3-R2]; no owner sign-off step for the thresholds)

- **Host tiers and numeric budgets:** `dev_pc` (initial tier; G0-EVIDENCE: 15.84 GB RAM, 8 cores) and `target_pc` (final proof, Q1). Budgets taken from existing keys: p95 end-to-end <= `conversation.max_answer_sec` (90 s, schema:1947-1959); p95 model span <= `model.request_timeout_sec` (60 s, :1907-1917); any tier budget above these keys is invalid. [v3-2] The tighter numbers are frozen in this plan (table "G7 frozen numbers"); they apply to both tiers, are copied unchanged into the contract and cannot be edited after measurement. Dev-PC pass is marked initial; G7 is final only after the target-PC run; target PC unavailable = final proof HOLD.
- **Identity/spans:** request/run IDs; host/model/config/corpus/ACL hashes; queue/retrieval/rerank/model/verification/total spans (monotonic clock); terminal outcome; first verified-release timestamp. Time-to-first-verified-answer = request receipt to first actually released verified answer; raw tokens are not an answer; refusals have a separate outcome/latency.
- **Quantiles [v3-2]:** nearest-rank p50/p95 over every request of an answerable route. A timeout stays in the population and counts as over budget; a failure or unplanned cancellation is treated the same way. Nothing is dropped. Expected refusals form their own route with their own p50/p95. Report by stratum (cold/warm cache, outcome, route, concurrency level).
- **Quality formulas:** `faithfulness = supported / (supported + unsupported + uncheckable)` over all answerable document-based answers (uncheckable stays in the denominator); `false_abstention` = answerable questions refused (must be 0); [v3-3] Recall@5 >= **frozen 85** and faithfulness >= **frozen 95**, and the proof **FAILS** if the configured `evaluation.retrieval_recall_at5_min_pct` is below 85 or `evaluation.faithfulness_min_pct` is below 95 (the schema allows 50-100, `K/config/config.schema.yaml:2396-2408`); any wrong number = HOLD. Precision@k and MRR are report-only and can never fail the gate.
- **Comparison manifest:** `sha256(canonical JSON{question_set_sha256, evidence_packet_sha256, prompt_template_sha256, external_model_id, run_date})`, recomputed by the proof; any mismatch invalidates the pair.

## G7 frozen numbers [v3-2] — APPROVED by top PM with two changes [v3-Ra] [v3-Rb]

Base: `AutoRAG_Knowledge_Layer_Refresh_Research.md:82` (at least 50 queries per route x 3 repeats; cold/warm p50/p95; historical M8 warm median <= 30 s, p90 <= 60 s, not to be relabelled as p95; M8 source `K/docs/SPIKE_v5_AUTO_BUILD.md:171`). Routes are G4's (`W/WO-G4-QA-plan-v2.md:17`).

| Item | Value (APPROVED, top PM) | One-line reason |
|---|---|---|
| Routes | 5: metric/SQL, identifier, text, mixed, refusal | Every path G4 must select correctly |
| Questions per route | >= 50 (>= 250 total) | Research G7 row |
| Repeats | 3, seeded random order, temperature 0; quality gates use the **worst repeat** [v3-Ra] | Research G7 row and `:99`; `EVALUATION.md:37` |
| Cold / warm | repeat 1 starts with empty answer cache = cold; repeats 2-3 = warm | Gives both strata with no extra run |
| E7 set | all of G01-G22 inside the metric/SQL route, plus >= 28 new; zero failures on G01-G22 | `EVALUATION.md:17`; 22 alone is under 50 |
| E4 set | all 30 labelled English questions inside the text route, plus >= 20 new | `EVALUATION.md:14`; 30 alone is under 50 |
| Concurrency levels | [v3-Ra] 1, 2 (C), 10 (C+Q) with defaults C=2, Q=8. Full question set x 3 at level 1 only. Levels C and C+Q: one fixed seeded sample of 50 questions (10 per route) x 3, the same at both, chosen and hashed BEFORE any measuring | Level 1 carries quality; levels C and C+Q stay comparable and short |
| Max failure + timeout rate, levels 1 and C | 1% | Normal load should almost never fail |
| Failure + timeout rate, level C+Q | [v3-Rb] TARGET <= 5% | Matches the 5% tail that p95 allows |
| Busy refusals (`MSG-OFF-06`) at 1, C, C+Q | 0 | Offered load never exceeds C+Q |
| Time to first verified answer, level 1 warm | p50 <= 30 s, p90 <= 60 s | Keeps M8 exactly as written |
| Time to first verified answer, level 1 all requests | p95 <= 90 s | `conversation.max_answer_sec` ceiling |
| Level C pass | TTFVA p95 <= 90 s, failure + timeout <= 1%, 0 wrong numbers, 0 ACL leaks | Default load must stay within the user limit |
| Level C+Q hard rules | [v3-Rb] 0 wrong numbers, 0 leaks, 0 crashes, 0 hangs; every request ends within 90 s with a verified answer or a plain message | Never tradeable |
| Level C+Q targets | [v3-Rb] failure + timeout <= 5% and TTFVA p95 <= 90 s; a miss = HOLD, sent to the top PM with raw numbers, never adjusted by the builder | The builder cannot move its own bar |
| Model span | p95 <= 60 s at every level | `model.request_timeout_sec` |

**E4/E7 state:** E7 questions exist (`K/poc/golden/golden_questions.csv`). No E4 question file is in the kit (`EVALUATION.md:14,38`). [v3-R2] The 30 labelled E4 questions are written once the G6 test documents are frozen, by a model that builds neither G6 retrieval nor G7, together with a plain-English list for owner approval. **Only the measurement waits for them**; the other S-A work (contract, timing code, oracle) may start. The E4 set hash and the level C / C+Q sample hash [v3-Ra] are added to the contract and PM-stamped before any measuring; the thresholds do not change. If configured C or Q differ from the defaults, the run uses 2 and 8 and records the difference.

## S-A — Contract, oracle, always-on timing, report code

Files: `W/G7-REUSE-SCOUT.md`, `G7-PERF-CONTRACT.md`, `G7-MANUAL-DRAFT.md`; `R/tests/fixtures/g7/**`; `R/testsupport/g7_oracle.py`; `R/tests/test_g7_*.py`; `R/engine/audit.py` (extend); `R/engine/config.py`, `K/config/config.schema.yaml`, `K/config/strings.en.yaml`, `R/tests/test_literal_scan.py` only after the shared-file merge order below.
1. Independent author freezes nonempty oracle fixtures (route/format/access classes, exact numbers, permitted citations/spans, refusals, qrels) before product code; oracle imports no product verifier/ranker/helper. Write red tests first.
2. **BL-PLAN-G7-01:** extend `audit.py` with a timing/outcome event type (opaque request ID, span durations, outcome/message code, safe config fingerprint; no question, prompt, source text, customer name, secret or sensitive path), bypassing `logging.level` filtering; reuse its redaction, SQLite retention and `logging.keep_days`. No parallel logger/redactor. Covers success/refusal/error/timeout/cancel and survives restart.
3. **BL-PLAN-G7-02:** stdlib metrics (Recall@k, nDCG@k, Precision@k, MRR, percentiles) in `R/testsupport` or a thin engine report module; Precision@k/MRR report-only. [v3-R6] Also paired per-question differences with bootstrap confidence intervals, standard library only, seeded (PROPOSED: 10,000 resamples, 95% interval; if the code sits in `R/engine/`, both are settings with full OWN-10 metadata), for reranker on/off and for candidate vs baseline (the baseline configuration is named in the contract). Report-only; the reranker gate keeps using the nDCG gain as before.
4. **BL-PLAN-G7-04:** best passage first, short list from `retrieval.final_top_k`; no new ordering key. Test the same relevant passage at first/middle/last with unchanged distractors for answer/citation correctness, truncation and ACL preservation.
5. **BL-PLAN-G7-05:** deterministic rule-based faithfulness (exact numeric support, cited spans, annotated claims); no LLM judge; RAGAs stays optional Colab, excluded from runtime and acceptance.

## S-B — Whole-gate measurement, comparison, reranker gate, settings metadata proof

Files: S-A files; `R/proofs/prove_g7_performance.py`; `W/G7-EVIDENCE.md`.
1. Run actual G4/G5/G6 paths with the pinned GGUF, identical inputs, cold/warm strata, the frozen question set at level 1 and the hashed 50-question sample at levels 2 and 10 [v3-Ra]; report the paired differences and intervals [v3-R6]; keep raw per-request records, rankings, exclusions. Record host/CPU/RAM/model/sample counts.
2. **Reranker gate (BL-PLAN-G7-03, G7 only):** expected POC outcome `retrieval.rerank_enabled=false`. Eligible only if a small CPU-viable Apache-2.0/MIT ONNX cross-encoder (e.g. a ~22M MiniLM-class model; `bge-reranker-v2-m3`, ~568M, is NOT the default) passes ALL of: held-out nDCG gain >= `evaluation.rerank_min_ndcg_gain_pct`; added p95 <= `evaluation.rerank_max_added_latency_sec` with total still within the tier budget; no lexical-baseline regression; no ACL/safety failure; licence, size and hash verified offline via `R/tools/manifest.py`. Enablement record binds model/weights hash, retrieval config, corpus/ACL eval and tested host; material change invalidates it. ConfigService rejects `rerank_enabled=true` without a valid record, server-side, so admin toggling cannot bypass.
3. **GPT comparison:** fictional/nonce synthetic fixtures (invented entity names and values no model can know); closed-book control (same questions without packets must fail, else fixture invalid); identical authorized evidence packets, ACL scope and prompt template; manifest hash verified by the proof. External GPT is human-operated, outside the app, synthetic data only, results imported offline with provenance; no benchmark component calls an external API. Missing approval/results = comparison HOLD.
4. Prove each G7 setting through ConfigService: metadata complete, invalid values rejected, save/reload persistence, runtime effect, zero operational literals in `R/engine/` (existing scanner), manual/index/glossary entry present. No page claim.

## Oracle vectors (hand-worked, frozen before code)

- Relevances [0,1,1], 2 relevant, k=3: Precision@3 = 2/3; Recall@3 = 1; reciprocal rank = 1/2; DCG = 1/log2(3)+1/log2(4) = 1.13093; ideal [1,1,0] = 1.63093; nDCG@3 = 0.69343.
- Samples 1..10 s, nearest-rank: p50 = 5, p95 = 10. [v3-2] 20 answerable requests with 1 timeout: nearest-rank p95 = rank 19 = a real time (timeout rate 5%); with 2 timeouts rank 19 is over budget = FAIL. 10 requests = 8 success + 1 expected refusal + 1 timeout: answerable population 9, p95 = rank 9 = over budget; refusal reported in its own route; none dropped.
- Recall@5: 20 questions, 17 hits = 85 (pass); 16 hits = 80 (HOLD). [v3-3] Configured recall minimum 84 or faithfulness minimum 94 = proof FAIL even when measured scores are 100. Faithfulness: 19 supported + 0 unsupported + 1 uncheckable = 95 (pass); 18 + 0 + 2 = 90 (HOLD). One answerable question refused with faithfulness 100 = HOLD (false abstention).
- Negative test: Precision@k=0.1 and MRR=0.1 with Recall@5=90, faithfulness=96, zero wrong numbers = PASS (report-only). Wrong number with all aggregates passing = HOLD.
- [v3-R6] Paired vector: differences all +0.10 = mean 0.10, interval [0.10, 0.10]; all 0 = [0, 0]; same seed = same interval; mismatched question IDs = refused. [v3-Rb] Level C+Q: one request still open after 90 s = FAIL; a 6% failure + timeout rate with no hard-rule breach = HOLD to top PM. [v3-Ra] Sample = 50 IDs, 10 per route, hash recorded before the first run; repeats scoring 96, 96, 94 on faithfulness = gate value 94 = HOLD.
- Manifest vector: flip one byte of the evidence packet = hash mismatch = pair invalid. Timing log canary (synthetic phone, email, customer ID, hidden table name) absent from audit.sqlite, errors and exports.

## G7 row mapping

| Kit item | Evidence / HOLD condition |
|---|---|
| Same questions/corpus/ACL, local vs approved sanitized GPT | Manifest hash match, nonce fixtures, closed-book control; mismatch/no approval = HOLD |
| Separate retrieval/model timings; p50/p95; concurrency; TTFVA | Raw spans, nearest-rank vectors, strata, 1/C/C+Q levels, approved pass rules [v3-2] [v3-Ra] [v3-Rb]; paired differences with intervals [v3-R6]; no mislabelled totals |
| Quality rubric | Exact numeric/citation/refusal, Recall@5, rule faithfulness, 0 false abstention; report-only Precision/MRR |
| Raw runs/limitations; sample/host details | Raw local records, host/model/sample counts, exclusions; absent = HOLD |
| Threshold not met | Frozen tier budgets, no post-run relaxation |
| OWN-10 | Schema metadata + manual for every G7 key + literal scan = "engineering pass, OWN-10 page open"; full pass after G8 DOM test [v3-1] |

## OWN-10 settings

Reuse: `evaluation.retrieval_recall_at5_min_pct`=85 [50,100]; `evaluation.faithfulness_min_pct`=95 [50,100]; `retrieval.rerank_enabled`=false (locked false until a valid enablement record); `retrieval.final_top_k`=8 [1,50]; `logging.keep_days`=30 [1,365]; `conversation.max_answer_sec`; `model.request_timeout_sec`; G9 concurrency keys. New keys (all under `config.schema.yaml`, never `g1_config.yaml`; defaults/recommended/range frozen in S-A): `evaluation.rerank_min_ndcg_gain_pct`, `evaluation.rerank_max_added_latency_sec`, `evaluation.benchmark_repetitions`. Timing log is always on and not a setting.

## Review plan

Two auditors from different families (GPT Sol + agy Claude Sonnet; if the builder is GPT or Claude family, replace that seat with `opencode-go/qwen4-max`) plus one result challenger of a third family; at least one seat is a family different from every builder. No model audits or challenges work it planned, built or touched (the v1 planner cannot be the challenger). Reviewers read and judge; all runs go through RUN REQUESTS to Luna/Hydrogen. Neon challenge of v1 is not reused as a result challenge.

## Build order and merge order

Shared files: `R/engine/config.py`, `K/config/config.schema.yaml`, `K/config/strings.en.yaml`, `R/tests/test_literal_scan.py`, `R/engine/audit.py`, `R/engine/answer_router.py`, `R/engine/answer_verifier.py`, `R/engine/model_adapter.py`, `R/manifests/offline_manifest.json`. Order [v3-10]: (0) G3 exit stamped, (1) g5-build merged and passed, (2) G4 merged and passed (+ coordinated kit restamp BL-G5-03), (3) G6 merged and passed; then G7 S-A, G7 S-B (separate worktree, base = master after step 3), then G9, then G8, then G10. No concurrent writers on shared files; PM may swap G7/G9 only with a recorded owner handoff. RR-1 records exact SHAs.

## BACKLOG (not gate-blocking)

Multi-strategy evidence ordering; ranx/RAGAs; production-scale or capacity claims (G9 owns); per-document latency drill-downs; large multilingual rerankers; dashboard views of timing events (G8 later); LLM-judge scoring.

## Challenge findings -> resolution (every v1 GATE-BLOCKING)

| v1 finding (Neon) | v2 closure |
|---|---|
| 1 G7/G8 settings deadlock | Gate and scope (split), S-B step 4: G7 = schema metadata + manual only; page + DOM proof in G8; no stub page |
| 2 Unfair GPT comparison / loose budgets | G7-PERF-CONTRACT (tier budgets from schema keys, PM stamp before S-A, no post-run relaxation); S-B step 3 nonce fixtures, closed-book control, manifest hash |
| 3 Reranker ownership + CPU-heavy default | Scope (G7 sole owner), S-B step 2 (gate, expected false, small ONNX candidate, server-side reject) |
| 4 ranx unstaged | Plan header (dropped, stdlib metrics), S-A step 3, oracle vectors |
| 5 Faithfulness denominator / report-only boundary | Contract quality formulas; oracle vectors incl. negative test |
| 6 Stale BACKLOG claim, duplicate logger (improvement) | Header cites BACKLOG.md:24-28; S-A step 2 extends audit.py |
| 7 Shared-file order, scope trim (improvement) | Build order and merge order; BACKLOG list |

## Exit and RUN REQUESTS

Exit result name [v3-1]: "engineering pass, OWN-10 page open". Exit evidence: executed revision, fixture/oracle/manifest hashes, raw runs, tier budgets and results, comparison approval/results, reranker decision record, ordering/faithfulness/redaction/offline traces, settings metadata + manual proof, review dispositions, authorized push and private Windows CI identity. Builders run affected modules only; full suite on CI. Plan only: no implementation, kit edit, commit, push or closure authorized here.
RR-1: confirm the G3 exit stamp, the SHAs at which G4/G5/G6 were merged and passed [v3-10], shared-file ownership, G9/G8 status. RR-2: inventory approved offline wheels/weights/licences/hashes/bytes for the reranker candidate; measure CPU/RAM beside the GGUF. RR-3: obtain recorded external-comparison approval and results (human-operated). RR-4: authorized worker runs frozen test/proof commands on both host tiers.

## v2→v3 changes

- [v3-1] Exit is "engineering pass, OWN-10 page open"; full pass only after G8's DOM test covers every G7 key (Gate and scope, row mapping, Exit).
- [v3-2] Numbers frozen in the plan: table "G7 frozen numbers", approved by top PM with changes [v3-Ra] [v3-Rb]; timeouts count as over budget; E4/E7 sets; new timeout vectors.
- [v3-3] Proof uses frozen 85/95 and FAILS on a lower configured value (contract, oracle vectors).
- [v3-10] Wording "G3 exit stamped" and "merged and passed".

### Top PM rulings on v3

- [v3-Ra] Full set x 3 at level 1 only; hashed 50-question sample at levels C and C+Q; worst repeat for quality.
- [v3-Rb] Level C+Q hard rules separated from targets; a target miss = HOLD to top PM.
- [v3-R2] E4 authorship and timing; only measurement waits.
- [v3-R6] Paired differences with bootstrap intervals, report-only.
