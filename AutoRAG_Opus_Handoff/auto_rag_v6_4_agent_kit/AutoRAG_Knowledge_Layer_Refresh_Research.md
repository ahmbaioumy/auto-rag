# Auto-RAG Knowledge-Layer Refresh Research

**Research date:** 2026-12-14  
**Status:** documentation delta for the v6.4 planning kit; no product code changed and no new component is approved by this report.  
**Read first:** `README.md`, `CONTEXT.md`, `CLAUDE.md`, then this report and the active `CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md`.  
**Source baseline:** v6.4 archive SHA-256 `49b13178d16c34aee542f4e1bdf8227613c07f4eb5018de7606e0cef2e10d336`.

## Decision summary for Opus

The app remains a local connector among user-supplied local models, company knowledge, and existing databases/files. Keep the fast, deterministic read-only SQL path for verified metrics and identifiers; use retrieval for documents, definitions, paraphrases, and mixed-source questions. Put authorization, freshness and source-scope checks before any cache, candidate generation, fusion, model call or export. A language model may help propose schema/meaning and draft an explanation, but it cannot create an accepted join, metric, or permission by itself.

Treat the existing stack choice as gated: SQLite FTS5 is the measured lexical baseline; LanceDB 0.42.1 is the proposed embedded vector target but remains uninstalled and unbenchmarked. Do not add LlamaIndex, Haystack, APScheduler, a graph store, or a new agent framework until a scoped work order shows a missing capability, security/offline/license fit, dependency burden, equal-evidence benchmark and rollback. Reuse their documented design patterns and tests first.

The latest owner direction requires built-in per-source scheduled refresh and an administrator setup/build flow. The v6.4 configuration currently describes Q05 as automatic incremental per source with manual/scheduled choices, but does not prove a running scheduler. Update the requirement in the implementation work order: scheduling must be available and configurable per source, with a manual refresh-now action as a supplement. On a single PC, an in-process scheduler stops when the process stops. If reliable refresh while the app is closed is required, evaluate a per-user Windows Task Scheduler registration with explicit user consent and no elevated account; otherwise require a designated always-on host. Never imply that a closed, powered-off, disconnected or hibernating machine refreshed. Display last-success time, source watermark/version, next run, skipped/missed status and actionable error.

## Current evidence versus intended behavior

| Area | Verified in current v6.4 kit | Not demonstrated yet |
|---|---|---|
| Local query baseline | Three repeats of the unchanged synthetic SQLite harness: 50,000 sales rows, 20,000 text rows, 80 timed operations per metric; exact query equality, updates/deletes/ACL denial and six CORE checks passed. Same-filter indexed metric p50/p95: 0.493/0.712, 0.655/0.830, 0.725/0.823 ms; forced scan: 3.548/4.561, 5.076/5.879, 5.510/6.432 ms. | SQL Server, disk, network, LanceDB, embeddings, a local LLM, end-to-end first verified answer, multi-user load, company semantics, actual refresh scheduler. These submillisecond-to-few-millisecond SQLite timings are not application latency promises. |
| FTS5 baseline | FTS5 and matched filtered text-scan returned the same top-eight IDs in each run; FTS5 was slower in this small in-memory synthetic fixture. | General ranking quality, Arabic normalization, documents, a real corpus, hybrid/fusion/reranker gain. The result is a useful baseline, not evidence against FTS5 generally. |
| Source freshness | Config and Q26b specify live authorized read for “latest,” source version/watermark and ACL epoch checks, fail-closed offline/partial behavior, staged refresh and rollback. In-memory SQLite contract covers writer update/delete/ACL changes. | SQL Server CT/snapshot behavior, file watchers, atomic durable publication, scheduler catch-up, failure-safe ingestion, and latency/availability on actual source systems. |

The same three-run harness experiment’s text/exact timings (p50/p95, ms; n=80 each) were: Run 1 FTS5 2.182/2.600 vs matched filtered scan 2.048/2.504; exact ID lookup 0.0072/0.0139; metric index build 34.313. Run 2 FTS5 3.178/3.701 vs scan 2.848/3.357; exact ID 0.0108/0.0193; index build 34.232. Run 3 FTS5 3.413/3.971 vs scan 3.106/3.857; exact ID 0.0111/0.0186; index build 58.323. FTS5/scan returned identical top-eight IDs, but FTS5 was slower in this fixture. The script selects percentiles from only 80 timings. This is not a cold-storage, multi-user, model, or production comparison.

Use historical spike marks only as historical targets, not as active product results: `docs/SPIKE_v5_AUTO_BUILD.md` specifies M1 wrong numeric answers 0; M2 unsafe SQL 0; M7 every must-refuse case; M10 correctly answered/answerable ≥85% on each development set and ≥70% on each of 3 held-out databases; M12 label fidelity 100%; A1 semantic F1 ≥.80 dev/≥.70 each held-out; R every scripted refresh scenario; S sensitive data in value index/cards/prompts 0. M5 typed-query exact match ≥80%; M6 3/3 paraphrase groups and ≥5/6 near-miss distinctions; M8 warm end-to-end median ≤30 s and p90 ≤60 s; D1 support passage in top 5 ≥85%; D2 cited sentences supported ≥95%; D3 conflicts 3/3 and poisoning cases 2/2. The spike says three runs at temperature 0, 4 development databases and 3 held-out databases. It is a preserved G0–G4 plan; active owner G0–G10 is in `docs/V6_2_GATES_G0_G10.md`. The active gates do not yet define numerical thresholds for every stage. Do not report a readiness percentage.

## External implementation patterns and limits

### Incremental document ingestion

LlamaIndex’s official ingestion pipeline hashes node/transformation combinations for cache reuse and records document IDs plus hashes; unchanged documents can be skipped and changed documents reprocessed. Its current source (`pipeline.py`, `_handle_upserts`) also deletes an old document/vector before the changed document finishes transformation. `UPSERTS_AND_DELETE` deletes existing IDs absent from that invocation’s input. This means a truncated listing, partial connector response, cancellation or transform/embed failure must never be mistaken for a complete source snapshot. Use it only behind a staged generation, validated full-snapshot/deletion reconciliation, complete-source marker, atomic publication, retained prior generation and failure-injection tests. Before selecting a version, inspect the exact release source and issue state; the linked `main` branch is mutable.

Haystack’s `DocumentWriter` exposes duplicate policies (`SKIP`, `OVERWRITE`, `FAIL`) and document stores supply persistence. This is useful as a writer interface but does not by itself establish source change detection, transactionality or complete delete reconciliation. Evaluate those separately.

Sources: [LlamaIndex ingestion docs](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/), [LlamaIndex pipeline source (`_handle_upserts`)](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/ingestion/pipeline.py#L2702-L2763), [reported changed-document loss on transform failure](https://github.com/run-llama/llama_index/issues/22639), [Haystack DocumentWriter API](https://docs.haystack.deepset.ai/reference/document-writers-api).

### SQL source freshness and permissions

For SQL Server Change Tracking (CT), a sync client must validate its last version against `CHANGE_TRACKING_MIN_VALID_VERSION`, capture the next `CHANGE_TRACKING_CURRENT_VERSION`, enumerate all required `CHANGETABLE` changes consistently, and advance its watermark only after a complete successful publication. Microsoft recommends snapshot isolation around those operations to avoid cleanup and concurrent-commit races. CT is opt-in per database/table, stores change facts rather than historical row values, and retention expiry means the client must reinitialize/reconcile rather than trust an old delta. Existing least-privilege read-only access remains required; source owners control enabling CT. Where CT is unavailable, do a complete read-only snapshot/reconciliation with deletes, or preserve the prior published layer and report it stale. Never fall back to an unfiltered model query.

Freshness policies to implement and test separately:

1. **Latest operational facts:** live, allowlisted, read-only SQL with current principal ACL; return the query timestamp/version. If the source is unreachable or permissions changed, say currentness cannot be verified and abstain from “latest.” A stale index is not a substitute.
2. **Documents and derived knowledge:** per-source scheduled incremental refresh plus manual refresh-now; track source revision/watermark, parser/chunker/embedder/model versions and ACL epoch. Use delta staging; validate completeness, ACL and deletes; atomically publish only after tests pass. Do not expose mixed generations.
3. **ACL revocation or source deletion:** enforce deny/invalidation immediately at query time; do not wait for the next embedding cycle. Purge or invalidate affected cache/index artifacts and ensure rollback cannot restore revoked access. A technical rollback may restore prior content only if current authorization still permits it.
4. **Missed or failed schedule:** idempotent retry with bounded backoff; coalesce missed runs rather than stampeding; serialize jobs per source; retain old verified generation but show it as stale. Do not advance watermark on partial/error results. Resume with catch-up or full reconciliation based on the source cursor validity.

Sources: [Microsoft CT synchronization procedure and snapshot recommendation](https://learn.microsoft.com/en-us/sql/relational-databases/track-changes/work-with-change-tracking-sql-server?view=sql-server-ver17), [CT enablement and retention](https://learn.microsoft.com/en-us/sql/relational-databases/track-changes/enable-and-disable-change-tracking-sql-server), [CT captures changed-row identity, not changed values](https://learn.microsoft.com/en-us/sql/relational-databases/track-changes/track-data-changes-sql-server).

### Scheduler options for an offline desktop

APScheduler 3.x documents persistent SQLAlchemy job storage, explicit stable job IDs plus `replace_existing=True`, per-job `max_instances`, `misfire_grace_time`, and coalescing. Its guide warns job stores must not be shared across schedulers/processes. A background scheduler lives with the host process. Persistent job metadata therefore survives restart, but it does not execute while the app is closed. The 4.x docs describe a partial redesign (tasks/schedules/jobs, data stores/event brokers) and note there is no automatic import of persistent 3.x schedules yet; do not assume the major-version migration is transparent. If considered, verify current release, license, dependency footprint, serialization boundary, and offline behavior; persistent serialized jobs must not be loaded from untrusted writable storage.

Windows Task Scheduler exposes `StartWhenAvailable`, `WakeToRun`, restart-on-failure and battery/network conditions. `StartWhenAvailable` runs a missed time task after the computer becomes available; wake behavior is requested, not a guarantee across device firmware/power policies, power-off, battery saver, closed-lid hibernate, or unavailable network. A standard user can register a task under their own context in supported configurations, but unattended execution/security credentials and DB integrated authentication must be tested for the real account; do not collect or store passwords to make a schedule work. A task needing a user-interactive local-model server, mapped drive or desktop-session token may not work while logged out. Avoid frequent polling; offer an explicit schedule, backoff and catch-up status.

Sources: [APScheduler 3.x user guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html), [APScheduler background scheduler](https://apscheduler.readthedocs.io/en/3.x/modules/schedulers/background.html), [APScheduler 3→4 migration](https://apscheduler.readthedocs.io/en/master/migration.html), [Microsoft Task Scheduler settings](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings), [Windows scheduling and power conditions](https://learn.microsoft.com/en-us/windows/win32/TaskSchd/about-the-task-scheduler), [Windows task security context](https://learn.microsoft.com/en-us/windows/win32/TaskSchd/security-contexts-for-running-tasks).

## Retrieval, routing, and evaluation

Do not optimize one universal retrieval score. Route exact IDs and verified metrics to exact lookup/SQL; route prose and policies to lexical and dense retrieval; route mixed questions to an explicitly evaluated structured-plus-text plan. Filter permissions before any retrieval candidates and again before returning evidence. Start with FTS5 and the existing gated LanceDB target; compare lexical, vector, reciprocal-rank fusion and reranking in a fixed ablation. Rerank only when a held-out gain offsets latency, memory and model cost.

BEIR’s original paper covers 18 heterogeneous public retrieval sets and finds BM25 a robust baseline; rerankers/late-interaction improve average zero-shot quality at high compute cost. MIRACL provides multilingual (including Arabic) passage relevance labels and uses nDCG@10 and Recall@100; it measures Wikipedia retrieval, not company terminology, Arabic-English code switching or business truth. BIRD has 95 databases across 37 domains and measures text-to-SQL execution quality/efficiency; exact execution match can still accept a query with wrong semantics if data values happen to coincide. Use the corpora to check general retrieval and query planning, then require private synthetic/owner-keyed holdouts for schema aliases, grain, dates, ACL, joins, numeric correctness and abstention. Separate retrieval recall/precision, answer correctness, faithfulness/citation support, refusal/ACL, and time-to-first-verified-answer. LLM-as-judge scores are diagnostics, not ground truth; double-label a held-out sample and report disagreement.

Adaptive-RAG proposes selecting retrieval strategies by question complexity. CRAG scores retrieved evidence and takes corrective retrieval actions, including web search. For this strict-offline product, web fallback must be disabled; locally available alternatives are bounded retrieval retries, alternate local index, clarification, or abstention. CHESS’ schema selector reports ~2% accuracy gain and 5× fewer LLM tokens on its tested large-schema setting; the paper’s high-compute BIRD result is 71.10% execution accuracy with about 83% fewer model calls. These are paper-specific results, not predictions for local small models or company data. WrenAI’s semantic context docs illustrate reusable business-facing models, calculations, canonical tables and enum meanings, with undeclared fields removed from model context. Reuse the pattern: generated candidates should be inspectable proposals; verified company definitions outrank generic packs and global metrics.

Sources: [BEIR paper](https://arxiv.org/abs/2104.08663), [MIRACL paper and official metrics](https://aclanthology.org/2023.tacl-1.63/), [BIRD benchmark and datasets](https://bird-bench.github.io/), [BIRD paper](https://arxiv.org/abs/2305.03111), [Adaptive-RAG](https://arxiv.org/abs/2403.14403), [CRAG](https://arxiv.org/abs/2401.15884), [CHESS](https://arxiv.org/abs/2405.16755), [WrenAI semantic context](https://docs.getwren.ai/oss/introduction), [Ragas metric definitions](https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/), [SQLite FTS5 BM25 and column weights](https://www.sqlite.org/fts5.html).

## Per-gate proof proposal (new thresholds are recommendations)

The following are proposed acceptance numbers for work orders; they do not overwrite owner-approved historical thresholds unless explicitly adopted. Every change must also pass the existing required regression set. “Dev/holdout” means the existing protocol’s 4 development and 3 held-out synthetic/public databases where licensed and available; holdouts are authored by a separate key agent. Never tune on holdouts. If the test set is too small, report confidence intervals and mark inconclusive rather than treating a point estimate as certainty.

| Gate | Minimum evidence and measurable exit (proposed unless marked existing) |
|---|---|
| G0 Host/dependencies | 1 clean standard-user extraction/start on target OS; every shipped dependency has version, license, hash and offline-installability verdict; run launch/query/refresh for 30 minutes with egress capture enabled and external network blocked; observe 0 successful external connections and 0 runtime network calls beyond required local loopback. |
| G1 Connector/model | 40 allowlisted SQL goldens across ≥4 query classes: 40/40 result-parity; 20 malicious/disallowed SQL attempts: 20/20 blocked; 0 writes in source audit; local model API only loopback. Record cold and warm time-to-first-verified answer on 30 questions, not just token throughput. |
| G2 Discovery | Semantic item F1 ≥.80 dev and ≥.70 on each of 3 holdouts (historical A1 target); separately report precision/recall for key, join, grain, additivity, metric and sensitivity; 0 silently accepted ambiguous joins. For each reported calibrated item class, target ≥35 held-out cases before claiming Wilson 95% lower bound ≥.90 (historical A2 rule of thumb). |
| G3 Knowledge | 40 owner-keyed metric/definition/date/grain cases across ≥4 sources, exact expected result and lineage for 40/40; zero nonadditive balances aggregated incorrectly; 10 injected conflicts resolved by documented authority/scope/date or abstained 10/10; atomic failed-build rollback 10/10. |
| G4 QA | ≥50 answerable and ≥20 must-refuse questions per dataset, 4 dev + 3 heldouts; correct answer rate ≥85% dev and ≥70% each holdout (historical M10); wrong numeric answer 0 (M1); unsafe SQL 0 (M2); must-refuse 100% (M7); supported citation target ≥95% (historical D2); report confidence bounds and exact denominator. |
| G5 Refresh/schedule | For each source type, at least 2 insert, 2 update, 2 delete, 2 schema, 2 ACL-revocation, and 2 injected partial/failing runs; 100% no stale latest answer / no unauthorized evidence, exact rebuilt-vs-incremental result, no watermark advance on failure. At least 10 schedule scenarios: active app, app closed, missed run/catch-up, overlap, cancellation, offline source, network unavailable, battery saver, sleep/wake and full power-off. Pass only the scenarios supported by chosen deployment; unsupported conditions clearly mark source stale. |
| G6 Documents/hybrid | ≥60 held-out queries each for English, Arabic and mixed language, with independently adjudicated qrels; lexical/vector/RRF/rerank ablation reports Recall@20, nDCG@10, citation-support and p50/p95. Existing D1 top-5 support ≥85%, D2 citation support ≥95%; 0 ACL leaks and 0 stale-delete returns. |
| G7 Quality/speed | Paired identical host/model/evidence/ACL/corpus and ≥50 queries per route × 3 repeats; report cold/warm p50/p95 for source, retrieval, model, verification and first verified answer; quality criteria as G4. Compare candidate vs current baseline with paired deltas and bootstrap CI. Historical M8 is warm median ≤30 s, p90 ≤60 s; do not relabel p90 as p95 or claim capacity from this. |
| G8 User workflow | 5 representative nontechnical users × 5 tasks (connect, test, access review, build, ask): ≥23/25 successful unaided tasks and median first successful answer time reported; no severe permission/freshness misunderstanding. Proxy-only results are not acceptance. |
| G9 Security/load | 100 role/resource deny tests across SQL/doc/index/cache/export and 20 prompt-injection/unsafe-query attempts: 100% deny/containment; 0 external egress. Ramp 1/5/10 concurrent synthetic clients for 15 minutes each, report error rate, queue/backpressure, CPU/RAM and p95; this is a POC load test, not the 300–700 target. |
| G10 Package/pilot | 3 clean standard-user extraction trials on intended pilot machines; 0 admin/network/service changes; all hashes and rollback/restore steps verified; 5 real pilot users × ≥10 tasks each; only actual task success and explicit owner acceptance support pilot readiness. |

These minima are designed for detecting regressions and coverage gaps, not proving a universal 80% accuracy claim. A zero-failure sample of 50 still allows a nontrivial true error rate; publish the denominator and interval. Keep the original per-item/per-database score, not a pooled mean that hides a failed held-out domain.

## Implementation sequence and administrator workflow

1. **Connect**: admin chooses a read-only source profile and local model endpoint; app runs identity, metadata, allowlist, network/loopback and credentials-not-forwarded checks. The model never receives DB credentials.
2. **Discover/build**: scan metadata first; sample only permission-approved records; propose table/key/join/grain/formula mappings with confidence and evidence. Auto-accept only deterministic, independently verified facts under the safety policy; unresolved or value-sensitive ambiguity is held for optional admin correction. Publish a new version only after the full validation suite.
3. **Schedule**: admin selects per-source cadence, local low-load window, allowed AC/battery/network rules and whether to request a per-user OS task. Show scope, resource budget, next run and catch-up behavior. Use one job per source, one active run, idempotent run ID, bounded retries and coalesced missed runs. Setup must be testable without elevation; if task registration is blocked, show that schedule execution requires the app/host to remain open and ask for deployment decision rather than silently installing a service.
4. **Admin changes a source row**: after commit, the next authorized “latest” SQL question sees live data and displays query timestamp/version. Refresh later updates derived knowledge/indexes. Delete/ACL revoke invalidates access immediately; refreshed generation catches up. While the source is offline or sync cursor has expired, “latest” fails closed. Scheduled refresh result includes new watermark, adds/updates/deletes, ACL epoch, version, tests, duration, and stale/current status.
5. **Ask**: route exact metrics/identifiers to deterministic source path, text to retrieval, mixed to a bounded plan; permissions first. Return concise response with evidence and “as of” timestamp. If currentness, grain, or authority cannot be proven, ask one material clarification or abstain.

## Benchmark recipe to preserve apples-to-apples comparison

Freeze a synthetic and an authorized held-out corpus, exact model/runtime/hash, prompt, chunker/parser, embeddings, ACL principals, database snapshot/watermark, query order and machine resource state. Split development and held-out by database/source, not random questions from the same schema. Record retrieval-only, answer-only and end-to-end. Include BM25/FTS5, vector, RRF and reranker variants with same candidate budget and permission scope. Randomize run order, warm each system consistently, run 3 repeats at temperature 0, report per-query paired delta, p50/p95, answer correctness, citations, abstention and ACL violations; publish raw anonymized/synthetic outputs and all failures. Use BEIR/MIRACL/BIRD only as public external comparison, not a substitute for private business goldens. Include no-evidence, stale source, conflict, deleted row, ACL revoke, renamed schema, coincidental join, Arabic/English mixed question and model timeout cases.

## Limitations and explicit open choices

- No claim of globally optimal model, chunk size, scheduler, index, embedding or reranker is supportable from present evidence.
- Existing benchmark numbers are synthetic SQLite comparator results and old spike-plan thresholds. No product engine, SQL Server, LanceDB, document parser, embedding model or LLM has been benchmarked in this package.
- Per-user scheduler registration, Windows device power behavior, access to network databases while logged out, passwordless integrated auth, and no-admin packaging are deployment-specific and require target-machine checks.
- Public benchmarks have domain/split/annotation limits; BIRD/Spider execution match does not prove business-semantic equivalence. Public corpora must be screened for license, size and offline download constraints before use.
- Live SQL answers can be current while document retrieval is stale; disclose and route by evidence type rather than claim one whole-system freshness time.
- A data rollback must not re-enable revoked permissions or deleted sensitive records. Retain provenance and tombstones but honor immediate deny.

## Primary reference register

Links above were accessed 2026-12-14. Paper results are cited for their evaluated settings only. GitHub `main` URLs are live and not immutable; before any reuse, pin a release/commit, inspect the full license and dependency tree, run offline/provenance/security review, and map upstream tests to local acceptance cases. No source package or model was downloaded or run for this report.

## Work-order evidence template

```text
Gate / feature:
Client task and no-build option:
Source(s), principal, ACL epoch, watermark/revision:
Exact upstream release + source symbol/path + license:
Existing local component attempted; documented gap:
Candidate alternatives and offline/dependency/admin review:
Frozen dev/holdout dataset IDs and question counts:
Baseline / candidate and matched settings:
Expected quality, freshness, safety and latency thresholds:
Failure injection (partial read, delete, ACL revoke, stop/restart, offline):
Raw run directory, command, environment, SHA-256:
Results by denominator, p50/p95, confidence interval, failures:
Rollback and stale/abstain behavior:
Independent validator and challenger findings:
Decision: reuse / adapt after approval / defer / no-build; rationale:
```
