# v6.4 G0–G10 start guide: prepare one reviewable Opus work order

**This is the active Opus G0–G10 entrypoint in the v6.4 final handoff package; the `V6_3_START_HERE.md` filename is inherited.** The project is currently a design/team kit with synthetic fixtures, not a working Auto-RAG app. Work one bounded, user-valued implementation slice at a time. G0–G10 remain owner-defined and have no calendar promises.

Read in this order: outer [release stamp](../../00_OPUS_HANDOFF.md) → this guide → [inherited readiness report](../audit/V6_3_READINESS_REPORT.md) → [frozen external checklist](../audit/V6_3_EXTERNAL_CHECKLIST.json) → [owner overlays](../audit/V6_3_OWNER_ADAPTATIONS.md) → [gate/module crosswalk](../audit/V6_3_GATE_MODULE_CROSSWALK.md) → [research comparisons](../audit/V6_3_RESEARCH_COMPARISON.md) → [pinned upstream source trace](../audit/V6_3_UPSTREAM_SOURCE_TRACE.md) → [review protocol](V6_2_REVIEW_PROTOCOL.md) and role catalog/module staffing. Preserve original Q01–Q28 owner decisions and v6.1/v6.2 artifacts as inherited inputs; use the v6.4 refresh research as the latest evidence delta.

For knowledge-layer or refresh work, also read the [v6.4 refresh research delta](../AutoRAG_Knowledge_Layer_Refresh_Research.md). It contains the most recent source evidence, observed synthetic performance, schedule deployment limits, and proposed—not yet owner-approved—numerical criteria. The latest user direction makes per-source scheduled refresh a required product capability; the current config and fixtures do not implement or prove it.

## Project and non-negotiable proof boundary

The intended product is the local connector between user-supplied interchangeable local model(s), an independent per-company knowledge layer, and existing source databases/files. It does not train a model, migrate source data, or give source credentials to the model. The connector mediates evidence and runs authorized read-only queries. The strict offline local POC is the owner default. A browser should connect to the single PC’s loopback service. LAN, central enterprise hosting, public-site import, remote AI and production access each remain separately governed owner decisions.

The requested current/latest behavior means an authorized live source read (even between background refreshes), validated source/ACL freshness and timestamp. No unvalidated answer cache may be reused. If freshness is unknown, fail closed for “latest.” Refresh should detect updates/inserts/deletes/schema/ACL changes, publish atomically, replay idempotently and roll back to the prior verified layer. Change Tracking is optional; use snapshot/reconciliation when disabled or unavailable. v6.2 demonstrates these requirements only with an in-memory synthetic SQLite contract.

For scheduled refresh, distinguish durable schedule metadata from an executing process. An in-process scheduler stops with the application; a missed run can catch up only when an approved scheduler/host starts again. On a desktop, test logged-out, sleeping, closed-lid, battery-saver, powered-off, network-unavailable and SQL-auth conditions. Expose the last successful watermark and stale status. ACL revocation is immediate at query time, not delayed until embeddings refresh; rollback must not restore revoked access.

Never claim a feature based on an ADR, interface contract, sample JSON, unit fixture, upstream project feature, or UI wireflow. Record implementation evidence and runtime evidence separately. Keep product external comparison limited to the explicitly owner-approved, synthetic/public sanitized benchmark; no private source schema/record, credential, or prompt goes to public research or an online comparator.

## Phase 0: freeze evidence and value before code

For each proposed task:

1. Ask what real person is trying to do and what they do today. Record a baseline, target outcome, affected role, owner of the problem, and a no-build condition. A simulated client proxy is a hypothesis check only.
2. Map scope to one gate, one or more of the 18 matrix rows, one or more frozen EXT check IDs, and relevant OWN overlay IDs. State explicit in-scope/out-of-scope behavior and dependencies.
3. Inventory local source code, tests, skills and prior proof first. Research maintained public ready code and existing API examples next. Before selecting a component, trace its code at an immutable upstream commit: entrypoint and function call sequence, parameters/units/defaults/fallbacks, data and permission flow, failure modes, and direct test file or missing test evidence. Then capture package-level license, model/data terms, dependency tree/advisories, support, offline artifact closure, standard-user fit and rollback. Compare observed upstream behavior against [the v6.3 source-level trace](../audit/V6_3_UPSTREAM_SOURCE_TRACE.md) and cite rejected candidates as well as selected ones. If the evidence does not justify reuse, document the smallest precise gap before any glue code.
4. Write each test before the implementation: a deterministic positive; the most likely misleading false positive; permission denial; unknown/ambiguous input; stale/deleted/revoked evidence if relevant; and a value/no-build check. Keep held-out examples out of tuning.
5. Hash canonical work-order JSON and its input evidence manifest. Public sources are allowed only in the development/research session under user policy; do not include private company data in their queries.

## Phase 1: independent prework review and PM handoff

The first G1 connector work order must include an unconditional SQL safety design. Never rely on a request flag to turn read-only policy on; require an AST allowlist, a database principal that cannot write, row/time limits, and tests against model/view expansion, multi-statement and unauthorized physical-table queries. The full Wren source trace explains why this distinction matters.

The first G5 refresh work order must include a partial-failure preservation test: a failed/truncated poll or delete-reconciliation pass leaves the active generation and watermark untouched. Only a complete source view with valid ACL scope may atomically promote. Test repeated update/delete/reindex and mapping cleanup.

The first G6 retrieval work order must separate exact/lexical, dense, fused and reranked runs. Filter ACL/source scope before either candidate list; hold corpus, query set and topK fixed; record actual candidate counts and settings; evaluate Arabic/English and no-lexical-overlap queries. For SQLite FTS5 external-content tables, test transactionally synchronized insert/update/delete, existing-row rebuild/backfill and integrity-check behavior; FTS5 requires the application to keep external content synchronized. Treat all upstream thresholds and candidate budgets as comparison values, not product defaults.

Use 2–4 separate reviewer contexts. Default three: technical/reuse, security/offline, and value/usefulness; include specialists for model, data, UI, dependencies or ACL when risk warrants a fourth. Every reviewer sees the same frozen scope and evidence. Each votes explicit yes/no with rationale and citations. The main Opus PM is not a voter. The tool cannot prove distinct contexts or truthful votes.

Commands, run from the inner kit folder:

```powershell
python tools/check_review_record.py --preflight examples/preflight-record-example.json
python tools/check_review_record.py --handoff examples/handoff-record-example.json
python tools/check_review_record.py examples/review-record-example.json
python -m unittest tests.test_review_record -v
```

The first record must end at the unanimous committee and set worker authorization false; expected output is PREFLIGHT_COMPLETE_NOT_AUTHORIZED. For an actual task, after unanimity, the PM makes the explicit decision and adds a scope-bound authorization object naming exactly one worker plus an authorization event. The separate handoff check verifies that record ends at authorization and contains no premature worker event. Expected output says handoff ready and PM authorization recorded, but not tool approval. A positive checker return is never itself permission to edit. A false/no-value/malformed/stale scope or mismatched reviewer/security dimension must hold or stop. A changed work order requires a new hash and fresh reviews.

## Phase 2: smallest vertical slice, then separate assurance

Use the existing `.claude/agents/` profiles and the primary assignment cards in `docs/V6_2_MODULE_STAFFING.md`. Before invocation, check each profile’s frontmatter and tool permission. Only one explicitly authorized worker receives edit/command tools. Read-only auditor/challenger/researcher profiles must not receive write or shell access. A validator may run approved tests only from a disposable copy with synthetic data; the profile’s tools do not technically sandbox shell operations. No nested teams or parallel writers.

The work order should bind these distinct outputs:

1. **Worker:** exact scoped diff, component reuse decision, test IDs, artifact hashes and known deviations.
2. **Independent validator:** actual commands/raw outputs on the clean copy, positive and negative test outcomes, plus hardware/dependency context.
3. **Read-only auditor:** what changed, link/license/data-boundary review, claim/evidence agreement, and unresolved risks.
4. **Independent challenger:** a concrete counterexample attempt, prior assumptions, stale/hash/ACL/freshness adversarial case, and whether it falsified a claim.
5. **Client proxy + end-user advocate:** response based only on sanitized user-need card, clearly labeled simulated; real user study separately specified when applicable.
6. **Area manager:** gate evidence against exit criteria, unresolved risk, and proceed/hold/rework recommendation.
7. **Main Opus PM last:** integrated recommendation and exact next gate; not a product release or owner acceptance.

Freeze a change hash after the worker; validator, auditor, challenger, proxy, manager and PM-last evidence must refer to that same hash. Any change to evidence-bearing artifacts requires re-review of impacted claims. The structural validator can detect mismatched values in the JSON, not prove the file hash, identity or review actually occurred.

## G0–G10 stage order and exit artifacts

| Gate | First implementation target | Required named test families | Client-visible exit |
|---|---|---|---|
| G0 | Verify host/runtime and dependency policy; reuse current stdlib proof harness | clean extraction/build; Python/OS/resource inventory; SBOM/license/provenance/offline check; **`OWN-12`** (~0.5B GGUF selection + licence + SHA-256); **`PUB-FEAS-023`** (4-state Windows `schtasks` + `keyring` proof); **`OFF-FWD-016`** (`pymssql`/forwarder TLS proof); **`OI-02`** (`tools/check_kit.py`) | Owner can see what is available and what must be staged without admin/network changes. |
| G1 | One local model API plus one synthetic SQL read-only connector | query allowlist; permission identity; no-write; model swap; credentials absent from model | User can test one approved local model and source connection and see a trustworthy status. |
| G2 | Read-only schema discovery with provisional evidenced links | metadata coverage; renamed/unseen schema; sensitive-field exclusion; ambiguous joins; safe query samples | Business owner can review tables, definitions and proposed joins without guessed relationships silently accepted. |
| G3 | Separate versioned company knowledge layer | scope/date/authority/grain conflict; formula/nonadditive metrics; atomic publish/rollback | Owner can inspect and update business meaning without modifying source data. |
| G4 | First verified answers across deterministic SQL and text routes | goldens; false joins; ambiguity/abstention; evidence citations; ACL-before-ranking/cache | User gets a correct answer with permitted source, timestamp and expandable SQL/formula/evidence. |
| G5 | Source freshness and refresh | update/insert/delete/schema/ACL; live query; CT version expiry; snapshot fallback; cache invalidation; rollback | Admin commit is visible to next “latest” answer or the app explicitly refuses freshness. |
| G6 | Documents, tables, hybrid search and reranking | labeled DOCX/PDF/XLSX; Arabic/mixed; parsed span/table check before qrels; lexical/dense/fusion/rerank ablation | User can retrieve an exact document passage or table and see its citation. |
| G7 | Quality and speed benchmark | identical evidence/prompt, holdout; source/model/retrieval phase p50/p95; time-to-first-verified answer; load and quality rubric | Owner sees measured quality and latency on named hardware; no extrapolated claims. **OWN-10 (G7):** the settings page shows admin label, description, default, recommended value, range, group and Basic/Advanced tier for every config key, and an `engine/` scan finds zero operational literals outside the settings table; any missing item holds the gate. |
| G8 | Simple English Configuration Center and chat | actual user connect/test/build/ask completion; errors, accessibility basics, freshness comprehension | A nontechnical user completes setup and asks a question without hidden settings. **OWN-10 (G8):** the built-in manual with index and glossary covers every feature and setting, and the admin finishes the first-run, schedule, scope and model-import wizards without typing code, cron or SQL; any missing item holds the gate. |
| G9 | Security and scaling | per-boundary ACL denies, injection, cache revoke, egress, overload and recovery; concurrency ladder | No unauthorized evidence exposure and bounded, recoverable behavior at the actually tested scale. |
| G10 | Portable package and controlled pilot | clean standard-user install-free launch, offline start, hash/provenance, backup/restore, rollback, support | Owner and actual intended pilot users explicitly accept the bounded deployment; no simulated acceptance. |

**P4 rollout-stage gating (owner principles 2026-12-14):** G10 is run per stage: (1) WFM team pilot, (2) contact center, (3) whole company. Each stage is its own gate with named pilot users and exit criteria (TBD by the owner); a later stage does not start until the earlier stage gate is passed with real user acceptance.

**G0 scope note (2026-12-14):** G0 is the inventory/research exit (host, runtime, dependency, reuse and offline assessment, on the dev PC first, then the owner's low-spec PC). Proposed launch, query and refresh runtime tests listed for G0 depend on later gates (launch G10, query G1/G4, refresh G5) and are not G0 exit criteria.

## Reuse decisions to keep visible

- Keep LanceDB 0.42.1 + SQLite FTS5 as the existing **gated** target only; current stdlib SQLite is a comparator/fallback, not evidence that the vector layer works.
- Use RAGFlow as a parsing/retrieval/answer-stage checklist; Onyx as load/poll/slim deletion and permission-sync lifecycle reference; WrenAI as semantic-layer/trace/ambiguity reference; AnythingLLM for local single-user interaction patterns; PrivateGPT for API/model-adapter and optional integration patterns; Docling for offline parser research; llama.cpp for reproducible local serving metrics. No candidate is approved merely because it is cited.
- Before coding, verify exact upstream release/commit and package-level license. Recheck at implementation time: repository branches/release state can change after the 2026-12-14 research snapshot.

## Stop, rollback, and promotion rules

Hold the gate if an expected test, external source/version, owner decision, security/reuse review or measurable value evidence is missing. Record no-build if the existing workflow has equal or better user value. Roll back an optimization if its held-out gain fails to replicate, freshness/ACL safety regresses, or resource/latency costs exceed the declared budget. Keep prior verified knowledge-layer versions and model-independent indexes until new build passes compatibility tests. G10 pilot and any LAN/enterprise deployment are separate from a technical pass and retain owner authorization.

## v6.3 audit status

The staged report and per-check ledger refer to the exact archived v6.2 files and clean-run output. The frozen EXT checklist is external-derived; Q26a/b, Q27/Q28 and current stack choices are recorded only as owner adaptations. The audited package is planning evidence. The product itself remains unimplemented/unverified.
