# WO-G7-PERF — Speed, accuracy and settings completeness (plan v1)

Status: proposed plan only · G7 · Tier-F · PM: Opus · Lean bar 2026-12-21.
Paths: R = autorag; W = PROJECT_HQ/WORK_ORDERS; K = AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit.

## Plan header
- **Kit sources:** K/docs/V6_2_GATES_G0_G10.md:14; K/docs/REUSE_MAP.md:19-29,33-39,60-74; K/config/config.schema.yaml:2396-2434,2731-2756,2915-2953.
- **Project sources:** CLAUDE.md:6-23; PROJECT_HQ/README.md:5-21; PROJECT_HQ/07_DECISIONS_LOG.md:12-21,33-44,65; W/WO-G4-QA-plan-v2.md:5-21,47-74; W/WO-G5-REFRESH-plan-v2.md:5-16,86-99.
- **Dependency sources:** g5-build worktree W/G5-REFRESH-CONTRACT.md:3-13 and R/engine/refresh_contract.py:74-129; W/run-G6G9-plan/attempt-1/result.json.finalMessage, G6/G9 draft sections. Drafts establish intended interfaces, not implementation readiness.
- **Reuse scout result:** ready OSS choices in REUSE_MAP are stdlib timing/statistics/SQLite, pytest (MIT), ranx 0.3.21 (MIT), structlog 26.1.0 (MIT/Apache-2.0), psutil 7.0.0 (BSD-3), and existing llama-server (MIT). Reuse G4 verification, G6 qrels/ablation and G9 load accounting; new code = thin instrumentation, report and enablement glue.
- **Dependency closure:** reuse installed approved artifacts first. ranx or any added dependency requires exact version, licence, transitive closure, offline Windows wheel, byte sizes/hashes and PM review; map listing is not proof of staging.
- **Process:** reuse scout → plan → one independent plan challenge → PM stamp/team card → whole-gate S-A/S-B, maximum two builder sessions → one independent audit + one result challenge → one fix round → verify → authorized push → private Windows CI → stamp.
- **Independence:** separate expected-value author; never self-review. A7: GPT Luna never builds oracle-checked code it planned; retain the prohibition on Luna implementing oracle-checked metric code.
- **Safety:** standard-user single_pc; local accounts; masking ON; English-only questions/MSG-SEM-05; real pinned ~0.5B GGUF, no stub; services bind 127.0.0.1; zero internet at runtime. Synthetic or owner-dummy data only.
- **Authorization:** plan only; no implementation, kit edit, commit, push or closure authorized. No skills read or invoked. Back up any subsequently approved kit edits.

## Scope and interfaces
IN: fair quality/latency measurements, always-on local timing/failure records, reranker enablement gate, evidence ordering, deterministic faithfulness reporting, complete settings-page inventory.
OUT: production-scale claims, new retrieval algorithms, LLM judges, runtime external comparison, tuning beyond gate needs, general UI redesign and optional Colab work.
DONE = G7 row criteria + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity; missing required evidence = HOLD.
G6/G7 split: G6 owns parsers, mixed Arabic-English source handling, embeddings/hybrid retrieval and real reranker ablation; G7 owns common measurement protocol and hard quality/latency enablement. G6 evidence cannot be deferred here.
G9 owns admission, overload recovery and safe tested capacity; G7 consumes its limits and request accounting. Sequence shared instrumentation/config edits; never introduce a competing queue.
G8 owns settings UI implementation; G7 must prove that actual page exists and covers every config key. Schema-only evidence cannot close G7; deliver the G8 settings slice before G7 exit without claiming G8 human acceptance.
Freeze W/G7-PERF-CONTRACT.md: request/run IDs, host/model/config/corpus/ACL hashes, queue/retrieval/rerank/model/verification/total spans, terminal outcome, first verified release timestamp and comparison provenance.
Consume G5 AnswerHandoff and all CacheIdentity fields, including mode, approved_sources, mask_enabled and hidden_names_key; preserve authorization before retrieval/cache and before release.
POC latest always refuses; historical evidence is allowed only at known age <= max_age_hours. Benchmark cache states must obey the same freshness, deletion and revocation rules.
Timing logs contain opaque request IDs, durations, outcome/message codes and safe configuration fingerprints—not questions, prompts, source text, customer names, credentials or sensitive paths.

## Independent oracle and measurement design
Independent author freezes nonempty route/format/access classes, exact numeric answers, permitted citations/spans, refusals and qrels before implementation; no product verifier/ranker/helper supplies expected values.
Freeze question/corpus/ACL/evidence hashes, model/settings, host details, warm-up policy, cold/warm cache strata, repetitions, concurrency levels and numerical latency/quality thresholds before measurements.
Use monotonic clocks; p50/p95 use a declared quantile method and denominator. Keep failures/timeouts/cancellations in request accounting; report successful latency separately without hiding unsuccessful work.
Time-to-first-verified-answer begins at request receipt and ends at the first actually released verified answer; raw token arrival/progress is not an answer. Refusals have a separate outcome/latency.
Use hand-worked metric fixtures: ranked relevances [0,1,1], two relevant items, k=3 gives Precision@3=2/3, Recall@3=1 and reciprocal rank=1/2; separately freeze nDCG and percentile vectors.
Rule-based faithfulness checks exact numeric support, cited spans and independently annotated supported claims; uncheckable claims remain unverified, never automatically faithful. No LLM judge; retain zero-wrong-number and unsupported-answer safeguards independently of aggregate scores.
External GPT comparison is a separately approved, human-operated synthetic/sanitized exercise outside the application/runtime. Freeze identical authorized evidence packets, questions and ACL scope; disable extra retrieval/tools and record exact model/date/prompt/settings.
Compare identical evidence answer quality; report local retrieval separately and disclose external network/provider latency. No GPT superiority claim from unequal contexts; protocol-only GPT-LOCAL-01 and synthetic CORE-PERF-01 are not actual comparison evidence.

## S-A — Freeze protocol/oracle and add measurement glue
Files: W/G7-REUSE-SCOUT.md, G7-PERF-CONTRACT.md; R/tests/fixtures/g7/**; R/testsupport/g7_oracle.py; R/tests/test_g7_*.py; proposed R/engine/performance_log.py; narrow coordinated G4/G6/G9 hooks.
Write independent red tests for timing boundaries/accounting, metric arithmetic, missing cases, redaction, ordering and reranker rejection before implementation.
BL-PLAN-G7-01: always-on local timing/failure log across success/refusal/error/timeout/cancel, including restart and bounded retention; logging level must not silently disable this record.
BL-PLAN-G7-02: publish Precision@k and MRR as report-only metrics; neither silently becomes a release threshold.
BL-PLAN-G7-03: reranking remains OFF unless held-out nDCG gain and frozen latency budgets both pass, with no lexical-baseline regression or safety failure; missing/stale evidence or missing licence/size/hash blocks enablement.
Bind enablement evidence to model/weights, retrieval configuration, corpus/ACL evaluation and tested host envelope; material changes invalidate eligibility. Admin toggling cannot bypass the gate.
BL-PLAN-G7-04: best passage first, short configured evidence list; move the same relevant passage through first/middle/last positions with unchanged distractors and test answer/citation correctness, truncation and ACL preservation.
BL-PLAN-G7-05: deterministic rule-based faithfulness only; RAGAs is optional Colab research on synthetic data, excluded from runtime dependencies and gate acceptance.

## S-B — Whole-gate comparison and settings proof
Files: S-A files; R/proofs/prove_g7_performance.py; approved schema/strings and R/engine/config.py; actual G8 settings modules after ownership handoff; W/G7-MANUAL-DRAFT.md and G7-EVIDENCE.md.
Run actual G4/G5/G6 paths with the pinned GGUF, G9-safe concurrency, cold/warm strata and identical benchmark inputs; preserve raw per-request measurements, rankings, exact outcomes and exclusions.
Import only approved external comparison results with provenance; no benchmark component may call an external API. Missing approval/results leaves comparison evidence HOLD.
Prove every schema key appears on the real admin page with current value, label, description/help, default, recommendation, safe range, group and Basic/Advanced tier; locked floors explain why.
Test settings validation, save/restart/runtime effect and zero operational literals in engine/ using the existing scanner; provide manual/index/glossary entries.

## Acceptance mapping — G7 row evidence and failure conditions
| Kit item | Required evidence / disposition |
|---|---|
| Same questions/corpus/ACL, local vs approved sanitized GPT | Paired hashes, identical evidence packets, approval and actual external results; missing comparison = HOLD. |
| Separate retrieval/model timings | Raw independently delimited spans, including queue/rerank/verification overhead; no mislabelled total as model time. |
| p50/p95 | Recomputable raw samples, declared quantiles/denominators and cold/warm/error strata. |
| Concurrency | Predeclared levels within G9-tested envelope, complete request accounting and host-bound observations. |
| Time-to-first-verified-answer | Actual verified-release event; no unverified token counted as useful output. |
| Quality rubric | Exact numeric/citation/refusal checks, Recall/nDCG, rule faithfulness and report-only Precision/MRR. |
| Raw runs and limitations | Local safe raw records, synthetic comparison artifacts, host/sample/model details and exclusions. |
| OWN-10 settings page and engine scan | Complete key-to-page metadata matrix, persistence/runtime-effect proof, zero operational literals outside settings. |
| Mismatched evidence | Any question/corpus/ACL/context mismatch invalidates the pair and required comparison; no silent exclusion. |
| Undisclosed external use | Approval/provenance absent or runtime external call = HOLD. |
| Absent sample/host details | Missing counts, workload or tested hardware prevents acceptance/capacity claims. |
| Threshold not met | Predeclared quality/latency failure = HOLD; no post-run threshold relaxation. |
| Missing OWN-10 item | Hard-coded operational value, missing metadata or missing actual page = HOLD. |

## Settings, risks, exit and RUN REQUESTS
OWN-10 inventory: reuse evaluation.retrieval_recall_at5_min_pct=85 and faithfulness_min_pct=95 (schema ranges 50..100), retrieval.rerank_enabled=false, final_top_k=8 [1,50], logging.keep_days=30 [1,365], existing model/G9 limits; threshold changes need recorded review and cannot weaken safety floors.
Proposed new keys, only if no equivalent exists: performance.log_enabled=true locked; retrieval.evidence_order=best_first (recommended; alternatives require position proof); benchmark repetitions/concurrency/latency budgets and reranker minimum gain. S-A freezes numeric defaults/recommendations/safe ranges, group/tier/help and manual entries before code; unset budgets prohibit acceptance/enablement.
Candidate reranker: BAAI/bge-reranker-v2-m3 (Apache-2.0) via verified fastembed/ONNX adapter; selected weight bytes, Windows wheel closure, installed size and hashes UNVERIFIED. Reuse G6-approved parser/embedding/XLSX closure and mixed Arabic-English tests; no new selection here.
GATE-BLOCKING: misleading timing/denominators, mismatched evidence, unverified claims/numbers, ACL/cache/PII leakage, runtime internet, invalid reranker enablement, missing settings UI or provenance. Other polish → BACKLOG with owner/rationale/file:line.
Carry-ins BL-PLAN-G7-01..05 come from this brief; inspected BACKLOG.md:7-15 contains only BL-G3-01..09. Preserve requested IDs and reconcile authoritative records before build.
Exit: executed revision/fixture/oracle hashes; raw runs and comparison approval; independent metric checks; threshold decisions; host/model manifest; ordering/reranker proof; redaction/offline traces; complete settings/manual evidence; affected tests; review dispositions; authorized push/CI identity. Builders run affected modules only; full suite on CI.
RR-1: confirm merged G3-G6/G9 revisions, active G4/G8 surfaces, exact shared-file ownership and frozen G5 precedence; freeze host-specific budgets/sample design and current usage allowance before execution.
RR-2: inventory approved offline wheels/weights/licences/hashes/bytes; resolve adapter compatibility and enablement-evidence invalidation rules.
RR-3: obtain separately recorded external-comparison approval and results; if unavailable, retain G7 HOLD rather than substitute a protocol or synthetic comparator.
RR-4: reconcile backlog IDs; authorized worker freezes/runs exact affected-test and proof commands and records real settings-page, host and offline evidence.
