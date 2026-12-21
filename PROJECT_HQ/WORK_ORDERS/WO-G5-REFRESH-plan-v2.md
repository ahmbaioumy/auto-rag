# WO-G5-REFRESH — Refresh and freshness (plan v2)

Status: proposed plan only · Tier-F / gate exit, source data, ACL/security, scheduler and offline proof · PM: Opus

## Plan header

- **Tier:** Tier-F.
- **Kit sources (ALLOWED):** `K/docs/REUSE_MAP.md:20-23,26,41-43`; `K/docs/V6_2_GATES_G0_G10.md:12`; `K/docs/contracts/PUBLICATION_CONTRACT.md:48-85,150-213`; `K/docs/contracts/ACCESS_CONTRACT.md:46-55,83,92-110,196-197`; `K/docs/contracts/SEMANTIC_CONTRACT.md:147,259-277`; `K/docs/contracts/TRACEABILITY.md:15-28`; `K/config/strings.en.yaml`; `K/config/config.schema.yaml`. Confirm active line mapping and applicable OWN-10/11 restrictions before any implementation asset edit.
- **Required skills:** none authorized by this plan. No kit skills authorized/read for this plan-writing task.
- **OWN-10/11/19:** all operational refresh values configurable and documented with default/recommended/help/range; manual and glossary updated. `refresh.host_mode` defaults to `catch_up_on_wake` for `single_pc`; standard-user POC, no IT/admin requirement. **Settings UI discovery:** no admin settings page exists under `autorag/` in this repository; `autorag/proofs/g3_proof_settings.yaml` is a proof fixture, not a UI. G5 implements schema and validation plus documented manual configuration. UI save/restart/runtime-effect proof is owned by G8 and is a carried item from G5 to G8.
- **P1/P2/privacy:** synthetic data only except the explicitly authorized local SQLEXPRESS dummy DB for the integrated closure proof; generic core, loopback only, zero internet egress, `privacy.mask_customer_data=true`, current ACL before retrieval/cache lookup or use.
- **Rollback:** revert only G5 work-branch commits in reverse order; restore approved kit edits from `_backup_before_G5`; preserve parallel G4 work. No commit is authorized by this plan.
- **Builder lane:** `claude-alt Sonnet` main; `agy Hydrogen` second only after explicit handoff. GPT Luna NEVER for oracle-checked metric code (A7); G5 refresh/ACL state and numeric-observation seams do not move metric oracle ownership to Luna.
- **Reuse:** one consolidated reuse assessment before builders. Reuse G3 locks, publication, pinning, recovery and real-kill harness; add refresh assertions only. New dependency only with full licence/offline closure and PM approval. No migration framework unless an actual schema change requires one; then provide upgrade/restore proof.
- **Review:** two builder sessions; one gate-level audit and one result challenge after the entire slice, tagged `GATE-BLOCKING`/`BACKLOG`; one fix round, then verify-only re-check. Lean-bar definition below. No per-step review rounds.
- **G4 coordination:** G5 owns source sync, freshness, source watermarks, generation/cache epochs and ACL propagation. G4 owns routing, SQL/metric compilation, response assembly and evidence presentation. Freeze contract in S0, then G4 may integrate. Shared coordination list: `autorag/engine/config.py`, `knowledge_store.py`, `knowledge_resolve.py`, `egress_guard.py`, `sql_connector.py` (if completeness work requires it), relevant model/definition files under `autorag/engine/`, shared tests/fixtures, kit config/schema/strings where applicable, and the authorized manual/glossary files. G5 contract-first edits are sequenced; no concurrent edits to shared files. Do not edit G4-owned answer router/verifier, routing fixtures or metric code. Final proof uses the merged G4 answer path; if G4 is not yet merged at S0, freeze a minimal stable answer entrypoint in the contract and prove against it, then rerun against G4 for closure.

## Gate contract and boundary

Verbatim G5 row (`K/docs/V6_2_GATES_G0_G10.md:12`):

> G5 Refresh | Authorized source inserts, updates, deletes and ACL changes become visible; “latest” fails closed if freshness is unknown. | **Owner:** `architecture-lead`. **Roles:** `business-domain-analyst`; `security-supply-chain-reviewer`; `test-validator`; `independent-auditor`; `independent-challenger`; `area-manager` | Separate writer updates synthetic clone; read-only connector sees new state; deletion and ACL invalidation; cache epoch/version; atomic refresh/replay. `CORE-FRESH-01` existing synthetic; `CORE-ACL-01` existing synthetic. | Stale cache, deletion remains answerable, or only refresh-time snapshot shown as live.

**DONE means:** the complete integrated proof shows an independent writer on the owner’s local SQLEXPRESS dummy DB committing insert/update/delete/grant/revoke; the production read-only connector observes those changes; production refresh publishes; and the actual answer path returns independently expected answer plus permitted evidence, including a positive answer before mutation. Run at G5 closure against G4 answer path (or S0-frozen stable answer entrypoint, then G4 rerun). In addition: freshness table below, completeness/pagination safety, per-source preservation, atomic durable replay, ACL/cache safety, startup/wake catch-up, standard-user `single_pc`, offline-only runtime, no wrong numbers, privacy leaks or security holes. Lean bar: gate criteria + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Other polish/rare edges go to `PROJECT_HQ/BACKLOG.md`, with owner and rationale.

## Frozen freshness decision table

Implement exactly this contract, consistent with OD-05 and ACCESS_CONTRACT:

| Request/source state | Decision |
| --- | --- |
| `latest` with live confirmation | Allowed only while live-confirmed for the request. |
| `latest` snapshot-only, even if snapshot age is within limit | Refuse. |
| Historical snapshot with known age `<= max_age_hours` | Allowed and labelled historical with snapshot time/age. |
| Age unknown or `> max_age_hours` | Block every answer contribution from that source, including cache hits and mixed answers. |

Test the exact age boundary, just-over-boundary, unknown age, restart, cached result and mixed-source result. If a blocked source is required for the requested answer, block the answer; never silently use it. Replace v1’s blanket “no stale result answered” wording with this table: labelled historical snapshots within the limit are permitted.

## Known failure classes (copy unchanged into every step brief)

Every step brief must reproduce this checklist verbatim and mark its owned property or sweep test in round 1:

- [ ] Unicode/encodings and names-as-data: hidden names must not leak via labels, filenames or HTML.
- [ ] T-SQL dialect: `N''` literals, `AVG` over `CAST DOUBLE`, `SUM(int)` overflow, CI collation, reserved words and dates.
- [ ] Fail-closed: refusal beats guess; unknown `latest` fails closed.
- [ ] Crash/rollback: use real killed processes.
- [ ] Non-vacuous tests: no empty lists; no expected value taken from the product under test; no caught-and-ignored exceptions.
- [ ] Offline: bind `127.0.0.1`, zero egress, per-process guard.
- [ ] OWN-10 zero hard-coded values: every setting appears on the admin settings page with default/recommended/hover; add manual/glossary entries.
- [ ] English-only questions: `MSG-SEM-05`.
- [ ] `privacy.mask_customer_data` default ON.
- [ ] ACL before retrieval.

For this plan, the OWN-10 checklist item is assessed against schema/manual/glossary in G5; the absent UI and G8-owned UI save/restart proof are explicitly carried forward.

## Contract and build order

### S0 — Freeze contract and independent oracle (builder session A begins)

- **Contract artifact:** create `PROJECT_HQ/WORK_ORDERS/G5-REFRESH-CONTRACT.md` and a typed interface module under `autorag/engine/`. Freeze callable signatures and types for source capture/page completion, refresh publication, freshness result, generation pin, ACL check/version, source watermark/cursor, cache identity, and answer-entrypoint handoff. Freeze semantics for completeness, authorization, per-source preservation, replay, and the decision table above before implementation. This is the G4 handoff contract.
- **Files allowed:** contract artifact/interface module; `autorag/tests/fixtures/g5/**`; `autorag/testsupport/g5_oracle.py`; `PROJECT_HQ/WORK_ORDERS/G5-REUSE-SCOUT.md`; new `autorag/tests/test_g5_refresh.py`, `test_g5_acl.py`. No other product implementation in S0.
- **Tests first:** held-out independently authored red cases: changed answer through integrated source path, authorized/unauthorized change, delete disappearance, grant/revoke, freshness boundary/restart, completeness and paging failure, empty complete source, two-source preservation, cursor/publication/run-status crash replay, warm-cache knowledge change, revoke + warm cache + rollback/recovery, catch-up invocation/coalescing and unavailable credentials. Oracle must not call/import product code. Keep fixtures synthetic; SQLEXPRESS belongs to closure proof only.
- **Known failure classes:** include full checklist. Round-1 ownership: Unicode/name sink scan; T-SQL regression inherited from connector; refusal/freshness vectors; real-kill boundaries defined for S-B; non-vacuity; offline guard design; settings inventory/manual/glossary; MSG-SEM-05; mask default; ACL-before-retrieval event trace.
- **Done-proof:** red tests fail for intended missing behavior; independent expected answers and permitted evidence frozen; complete S0 contract exists and G4 can implement against it; one reuse record captures project/version/commit, paths, licence, dependencies, vendoring and fit for any suggested reuse.

### S1 — Refresh, completeness, publication, freshness, ACL/cache (builder session A)

- **Files allowed:** S0 files; `autorag/engine/knowledge_store.py`, `knowledge_import.py`, `knowledge_resolve.py`, `sql_connector.py` if needed for completeness, typed interface module, narrowly scoped refresh module, `config.py`; `autorag/tests/test_g5_*.py`, scoped config/literal tests; approved kit schema/strings with required backup; `autorag/docs/manual/**` and glossary location. No answer router/verifier/metric implementation.
- **Completeness contract:** a source result is publishable only after every page is successfully consumed and validated to an explicit completion marker under configured limits. Over-limit datasets and mid-page failures do not prune existing records or advance successful watermark/cursor. A complete, validated empty source is distinct and does delete its old records. Tests cover dataset above limit, failure after an intermediate page, and complete-empty case.
- **Source isolation and durability:** each source retains its content and own watermark when another source refreshes; overlapping jobs are serialized or prove equivalent preservation. Source-cursor table, publication, and successful-run status are written in the same durable commit. Real-kill immediately before/around/after commit; fresh-process recovery must produce exact replay without skipped or duplicated changes. PM tech decision: use a **new source-cursor table**, not an extension of the checkpoint table.
- **ACL/cache (GATE-BLOCKING):** current authorization checked before retrieval/cache read/use. Revoke plus warm cache, then rollback/recovery, remains denied because authorization is independent of rollbackable content. At answer-assembly time, re-check the user's current ACL against the request's pinned ACL snapshot; if access changed mid-answer, refuse the answer or drop the affected evidence, and write nothing to cache. Prove with real concurrency: revoke and delete while a request is executing → zero disclosure and zero cache write. Cache identity includes question + principal + effective role scope + pinned knowledge generation + ACL version + relevant source watermarks; mixed answers bind all participating sources. Warm-cache test changes knowledge while watermark remains unchanged.
- **Freshness:** implement and test the frozen table through actual answer and cache paths, including restart. Deletion and revoke before next scheduled refresh are tested where live-capable source confirmation applies.
- **Settings:** validate nested `list[source_refresh]` overrides, rejecting malformed/unsafe values and unknown keys according to schema. No UI proof in G5 because no settings page exists; maintain documented config/manual scope and G8 carried item.
- **Known failure classes:** include full checklist. S1 tests cover Unicode labels/paths, T-SQL regressions, unknown/expired age and `latest`, actual kill/replay, nonempty independent vectors, zero-egress guard, settings inventory/manual/glossary, MSG-SEM-05, mask ON and ACL event ordering.
- **Done-proof:** only complete sources publish; per-source contents and watermarks preserved; atomic commit/replay proven; freshness/ACL/cache invariants match oracle; nested overrides reject unsafe inputs; no new dependency without approved offline/licence closure.

### S2 — Scheduler startup/wake and integrated closure proof (builder session B)

- **Files allowed:** S1 files; narrowly scoped scheduler module; `autorag/proofs/prove_g5_refresh.py`; `autorag/tests/test_g5_*.py`; fixtures/oracle; `PROJECT_HQ/WORK_ORDERS/G5-EVIDENCE.md`; only necessary `egress_guard.py` integration. No G4 route or metric edits.
- **Scheduler minimum:** for standard-user `single_pc`, prove the real startup/wake path invokes catch-up. A persisted missed run produces exactly one coalesced catch-up; status remains blocked/stale until successful completion; unavailable credentials produce no publication. Bounded retries and richer multi-schedule behavior are BACKLOG. Test persisted state across restart and actual invocation, not just helper calls.
- **Integrated proof:** one sequence on owner’s local SQLEXPRESS dummy DB: independent writer commits insert, update, delete, grant and revoke; production read-only connector observes; production refresh publishes; real answer path gives independently expected positive answer before mutation and expected answer/evidence after each mutation. Verify source contents/own watermark, permitted evidence, cache invalidation, freshness table and denied outcomes. G4 owns routing correctness. If S0 entrypoint fallback was used, closure must also run G4 route once available.
- **Crash and completeness proof:** reuse G3 lock/publication/pinning/recovery/real-kill harness for cursor/publication/status commit and exact replay; include pagination truncation, intermediate-page failure and complete-empty-source checks, plus two-source preservation.
- **Known failure classes:** include full checklist. One gate proof owns hidden-name scan; inherited T-SQL sweep; freshness/restart/outage; real kills; non-vacuity; per-process offline/loopback; schema/manual/glossary inventory; MSG-SEM-05; mask-on scan; ACL-before-retrieval trace.
- **Done-proof:** closure evidence contains positive-before-mutation and all required mutation answer/evidence outcomes from the integrated proof; G5 gate row passes, with no empty case classes. Record `PROJECT_HQ/WORK_ORDERS/G5-EVIDENCE.md` with revision/hashes, DB roles (no credentials), independent oracle counts, complete outcomes, exact proof command, affected tests, private Windows CI reference, scan/offline evidence, reuse/dependency inventory and review dispositions. G5→G8 carried item: admin UI schedule/age save, persistence after restart and runtime effect.

## End-of-gate proof and exit

Run one gate proof after the slice, not per review round. Builders run only affected test modules; full suite in private Windows GitHub Actions CI after normal work-branch push, no force. Freeze the exact proof command in S0/S2 contract and record verbatim. Every child process installs per-process offline guard before imports/network-capable work. Never use real company data; never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` except `--check`.

Exit exactly matches the G5 row and DONE above. Every class has nonempty independent cases. The exit proof includes answer-assembly ACL re-check and real-concurrency revoke-plus-delete during an executing request, demonstrating zero disclosure and zero cache write. Accepted backlog: bounded retry policy; richer multi-schedule behavior; G8 UI save/restart proof; polish/rare edges. Backlog entries need owner and rationale.

## Risks and PM technical choices

- **PM decision recorded:** source-cursor storage uses a new source-cursor table, not the checkpoint table; write it in the same durable commit as publication and successful-run status. Remaining implementation choices: refresh module/API naming details within frozen typed contract; source change-detection/watermark semantics; ACL version storage/cache mechanism; scheduler implementation; whether an actual schema change warrants migration machinery; exact proof command and connector seam. Resolve from contract, existing G3 implementation and tests; no owner target change implied.
- **Risks:** source cannot establish ordering/completion; partial capture could prune data; rollback could resurrect authorization; scheduler sleep/outage; shared G4 integration drift; unnecessary migration/dependency adds offline burden. Gate-blocking risks must be exercised in proof; rare timing/performance polish goes to backlog.

## Authorization boundary

Plan only; does not authorize implementation, kit edits, push, CI submission or gate closure. Execution requires applicable PM stamp/team card and separately recorded authorization. No commit authorized.
