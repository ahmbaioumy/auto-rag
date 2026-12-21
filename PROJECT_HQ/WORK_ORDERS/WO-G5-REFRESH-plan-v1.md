# WO-G5-REFRESH — Refresh and freshness (plan v1)

Status: proposed plan only · Tier-F / gate exit, source data, ACL/security, scheduler and offline proof · PM: Opus

## Plan Header

- **Tier:** Tier-F.
- **Kit sources (ALLOWED):**
  - `K\docs\REUSE_MAP.md:20-23,26,41-43` — FTS/ACL patterns, G5 migration choice (Alembic), and generation base.
  - `K\docs\V6_2_GATES_G0_G10.md:12` — G5 gate row quoted below.
  - `K\docs\contracts\PUBLICATION_CONTRACT.md:48-85,150-195` — generation publication, refresh, replay and message vectors (confirm exact active line mapping before implementation report).
  - `K\docs\contracts\ACCESS_CONTRACT.md:46-55,83,97,110` — ACL authority and pre-retrieval invalidation.
  - `K\docs\contracts\SEMANTIC_CONTRACT.md:147,259-277` — active-generation resolution and vectors, inherited from G3.
  - `K\docs\contracts\TRACEABILITY.md:15-28` — gate trace and evidence obligations.
  - `K\config\strings.en.yaml` — applicable `MSG-PUB-*`, ACL and offline refusals; cite exact IDs/lines in build report.
  - `K\config\config.schema.yaml` — `refresh.*`, `knowledge.*` and `privacy.*` source of user-visible settings; restricted product asset, applicability checked against OWN-10/11 before editing.
- **Required skills:** none authorized by this plan; worker follows its separately approved build brief and reports the permitted process material. No kit skills are authorized/read for this plan-writing task.
- **OWN-10 / OWN-11 / OWN-19:** every operational refresh value is configurable through the admin settings page with current/default/recommended/help/range; manual and glossary updated. `refresh.host_mode` exists; default `catch_up_on_wake` for `single_pc`, optional `always_on_host`. Standard-user POC, `single_pc`, no IT/admin requirement.
- **P1/P2/privacy:** synthetic data only, generic core, 127.0.0.1 only, zero internet egress, `privacy.mask_customer_data=true`, ACL before retrieval or cache lookup/use.
- **Rollback:** revert only G5 work-branch commits in reverse order; restore any approved kit edits from `_backup_before_G5`. Preserve parallel G4 changes. No commit is authorized by this plan.
- **Builder lane:** `claude-alt Sonnet` main; `agy Hydrogen` second after explicit handoff. GPT Luna NEVER for oracle-checked metric code (A7); this plan’s refresh/ACL state code and numeric-observation seams must not move metric oracle ownership to Luna.
- **Reuse scout (OWN-23):** before each Big/risky step, scout offline-capable open-source refresh/scheduling, migration, synchronization, ACL/cache-epoch and crash patterns. Suggestions only; record project/version/commit, paths used, licence, transitive dependencies, offline vendoring and fit. PM approves actual use. Prefer existing stdlib, SQLite, psutil and already pinned packages. New dependencies require full review, licence and offline-vendoring evidence.
- **Reviews:** one gate-level independent-family audit plus one result challenge after the whole slice, tagged `GATE-BLOCKING` / `BACKLOG`; one fix round, then verify-only re-check. No per-step review. Maximum three review rounds per step.
- **Parallel G4 ordering:** G5 owns refresh, source sync, generation/cache epochs, ACL change propagation and freshness status. G4 owns answer routing, SQL/metric compilation, response assembly and evidence presentation. Shared interfaces requiring ordering: G5 must first freeze/provide stable read-only generation snapshot + source watermark/ACL epoch/freshness result contracts; G4 may integrate against those contracts after the contract commit. Coordinate edits to `autorag/engine/config.py`, `autorag/engine/knowledge_store.py`, `autorag/engine/knowledge_resolve.py`, `autorag/engine/egress_guard.py`, shared `autorag/tests/test_config.py`, `autorag/tests/test_vertical_slice.py`, `autorag/tests/test_literal_scan.py`, kit `config/config.schema.yaml`, `config/strings.en.yaml`, and `PROJECT_HQ/03_PHASES_AND_STATUS.md` / `WORK_ORDERS/INDEX.md`. G5 edits shared files first in isolated commits; G4 must not edit them concurrently and rebases/merges only after G5 contract commit. Avoid changes to G4-owned `answer_router.py`, `answer_verifier.py`, routing fixtures and tests.

## Gate contract and boundary

Verbatim G5 row (`K\docs\V6_2_GATES_G0_G10.md:12`):

> G5 Refresh | Authorized source inserts, updates, deletes and ACL changes become visible; “latest” fails closed if freshness is unknown. | **Owner:** `architecture-lead`. **Roles:** `business-domain-analyst`; `security-supply-chain-reviewer`; `test-validator`; `independent-auditor`; `independent-challenger`; `area-manager` | Separate writer updates synthetic clone; read-only connector sees new state; deletion and ACL invalidation; cache epoch/version; atomic refresh/replay. `CORE-FRESH-01` existing synthetic; `CORE-ACL-01` existing synthetic. | Stale cache, deletion remains answerable, or only refresh-time snapshot shown as live.

**DONE means:** demonstrate authorized insert/update/delete and ACL changes on a separate synthetic writer clone, observed through the read-only connector; cache invalidation by epoch/version; atomic refresh/replay; unknown freshness makes `latest` refuse; `refresh.host_mode` and OWN-10 admin simplicity; offline-only runtime, no wrong numbers, no data/privacy leaks and no security holes. All other polish and rare edges go to `PROJECT_HQ/BACKLOG.md`, never block G5.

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

## Vertical-slice build order

### S0 — Freeze synthetic source-change oracle, contract seams and reuse decisions (Tier-F)

- **Files allowed:** `autorag/tests/fixtures/g5/**` (new synthetic snapshots, identities, source inserts/updates/deletes, ACL grant/revoke and independent expected state); `autorag/testsupport/g5_oracle.py`; `PROJECT_HQ/WORK_ORDERS/G5-REUSE-SCOUT.md`; new `autorag/tests/test_g5_refresh.py`, `test_g5_acl.py` (tests only). No product-code edits.
- **Tests written FIRST:** write held-out, independently authored red contract cases before implementation: authorized changes visible; unauthorized changes ignored/refused; delete no longer answerable; ACL revoke blocks before retrieval/cache; source watermark/ACL epoch invalidates cached result; atomic generation/replay on duplicate/retry; unknown freshness and long outage block `latest`; freshness age and catch-up behavior. Assert nonempty count per class. Oracle must not import/call product code.
- **Known failure classes:** include the full checklist above. Round-1 ownership: Unicode/name sink scan on fixture reports; T-SQL regression sweep inherited from shared connectors; unknown/latest/refusal vectors; real-kill scenarios defined for S2; non-vacuous oracle assertions; offline guard test design; OWN-10 settings inventory; `MSG-SEM-05` preservation; mask default assertion; ACL-before-retrieval event trace.
- **Done-proof:** red tests fail for the intended missing behaviors; independent expected states and ACL cases are frozen; every fixture is synthetic; scout has licence/dependency/offline disposition; G4 interface contract states snapshot generation, watermark, ACL epoch and freshness outcomes.
- **Builder lane:** `claude-alt Sonnet`; scout by eligible lower agent, suggestion only. **Review lane:** gate-level lane at end only.
- **Estimated sessions:** 1. Target: max 3 review rounds per step.

### S1 — Implement source refresh, generation publication/replay and freshness state (Tier-F)

- **Files allowed:** `autorag/engine/knowledge_store.py`, `knowledge_import.py`, `knowledge_resolve.py` (narrow G5 extension); new G5 refresh/scheduler module under `autorag/engine/` after PM chooses name; `autorag/engine/config.py`; `autorag/tests/test_g5_*.py`; `autorag/tests/test_config.py` only if scoped; `autorag/tests/test_literal_scan.py` only for new engine settings; kit `config/config.schema.yaml` and `config/strings.en.yaml` (applicable RESTRICTED assets, backup required first); `autorag/docs/manual/**`. No answer router/verifier/metric SQL implementation.
- **Tests written FIRST:** all S0 failures remain the red specification. Add per-source scheduled settings/retry/max-age/fail-closed tests, including OWN-11 host mode default and catch-up-on-wake; watermark monotonicity, no partial publish, replay idempotence; failure/unknown freshness refuses `latest`; snapshot-bounded read up to configured max age then block; long outage blocked per owner decision (`PROJECT_HQ/07_DECISIONS_LOG.md`). Migration tests use synthetic prior schema and verify backup/atomic restore; Alembic may be used only after scout approval, complete licence/dependency/offline closure. Tests compare with frozen oracle, not values returned by product.
- **Known failure classes:** include the full checklist above. Round-1 properties: Unicode labels/filenames/HTML sweep; T-SQL date/type regression suite; unknown latest and stale/missing watermark refusal; actual child-process kill at publication boundaries and rollback/replay; nonempty independent source vectors and uncaught exceptions; per-process offline guard + loopback assertion; setting inventory/literal scan and manual/glossary test; MSG-SEM-05 retained; default mask ON; ACL authorization check precedes any retrieval entrypoint.
- **Done-proof:** authorized synthetic inserts/updates are visible through a read-only generation; deletes disappear; refresh is atomic/replay-safe; watermark and source generation update only on successful publish; unknown freshness refuses latest; `refresh.host_mode` works with required single_pc default and display/help; configuration contains no hard-coded operational values; no new dependency unless fully reviewed and vendored offline.
- **Builder lane:** `claude-alt Sonnet` main; `agy Hydrogen` second. **Review lane:** gate-level lane at end only.
- **Estimated sessions:** 2. Target: max 3 review rounds per step.

### S2 — Integrate ACL epoch invalidation and prove end-to-end G5 slice (Tier-F)

- **Files allowed:** G5 S1 files; `autorag/engine/egress_guard.py` only if required for measured offline proof; new `autorag/proofs/prove_g5_refresh.py`; `autorag/tests/test_g5_*.py`; G5 fixtures/oracle; `PROJECT_HQ/WORK_ORDERS/G5-EVIDENCE.md` produced by final proof; narrowly necessary `autorag/engine/knowledge_store.py` integration seam. No edits to G4 answer route or metric code.
- **Tests written FIRST:** tests asserting ACL revoke increments epoch and invalidates cache before retrieval; grant/change propagation under the authorized role; delete and revocation after cache warmup; concurrent reader sees complete old or new generation, never mixed; child process is actually killed at each publication/replay crash boundary then fresh process recovers; unknown latest remains blocked through restart; separate writer and read-only connector observe expected authorized state. Include cache key binding to principal + ACL epoch + source watermark.
- **Known failure classes:** include the full checklist above. Round-1 properties: recursive hidden-name leak sweep through report/labels/paths/HTML; inherited T-SQL dialect regression sweep; unknown/latest under restart and outage; real process-kill recovery and rollback; test-count/non-vacuity/uncaught-exception proof; per-proof-process zero-egress guard and 127.0.0.1 bind; OWN-10 UI settings/manual/glossary audit; MSG-SEM-05 refusal; privacy mask-on output scan; event-order proof ACL-before-retrieval/cache.
- **Done-proof:** all held-out cases match independent expected states; denied/revoked access makes zero retrieval/cache-use calls; delete cannot be answered after successful publish; cache epoch/version invalidation is observed; replay is idempotent; generation is atomic under real process kills; freshness unknown makes latest fail closed; exact output counts and revision/file hashes captured.
- **Builder lane:** same `claude-alt Sonnet` session; `agy Hydrogen` may take a step after handoff. **Review lane:** one other-family auditor + one result challenger, `GATE-BLOCKING`/`BACKLOG`, one fix round then verify-only.
- **Estimated sessions:** 1–2. Target: max 3 review rounds per step.

## End-of-gate proof and exit

Run one end-of-gate proof after the slice is complete, not once per review round. Locally run only affected test modules; the full suite runs in GitHub Actions CI on the private Windows runner after a normal work-branch push, no force. Define the exact proof command in S2 and record it verbatim. Every child process installs the per-process offline guard before imports/network-capable work. Never use real company data; never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` except `--check`.

`PROJECT_HQ/WORK_ORDERS/G5-EVIDENCE.md` must bind revision and hashes; identify synthetic writer/read-only connector and independent oracle; provide nonempty counts and outcomes for insert/update/delete/ACL grant/revoke, freshness known/unknown, `latest`, outage, cache epoch/version, atomic publish/replay and real-kill recovery; show no stale/delete/ACL revoked result answered; include OWN-10 settings/manual/glossary evidence; masking and hidden-name leak scan; per-process loopback/offline evidence; dependency/licence inventory; affected test outputs; private Windows CI run; audit/challenge findings and disposition.

Exit exactly matches G5 gate row: authorized source inserts, updates, deletes and ACL changes visible; separate synthetic writer / read-only observer; deletion and ACL invalidation; cache epoch/version; atomic refresh/replay; `latest` refuses on unknown freshness. Also no wrong numbers, privacy/data leaks or security holes, offline runtime, and OWN-10 usability. No criterion may pass on empty cases. Accepted polish/rare edges are logged in `PROJECT_HQ/BACKLOG.md` with owner and rationale.

## Risks and open questions

- **OWNER choice (target/definition change):** none required. Escalate only if the owner wants to change the G5 target, the meaning of freshness/`latest`, the long-outage blocked decision, or OWN-11 host-mode behavior.
- **Technical choices (PM decides):** refresh module/API shape; transaction and replay boundary; watermark representation and source change detection; ACL epoch storage and cache invalidation mechanism; scheduler implementation; migration rollout and whether Alembic is introduced; exact proof command and existing connector seam. Resolve from scout and tests, not owner escalation.
- **Risks:** source cannot establish change ordering/watermark; partial refresh could publish mixed state; ACL revoke race could leave cache usable; scheduler asleep or long outage; migration dependency adds offline closure burden; shared G4 integration can race. Keep any gate-blocking risk in proof; other rare timing/performance polish goes to BACKLOG.
- **BACKLOG by default:** performance tuning, broad scheduler telemetry, advanced retry UI, rare multi-host scheduling, richer audit presentation, uncommon filesystem failure variants beyond required real-kill matrix, cosmetic settings/help refinements.

## Authorization boundary

This is a plan only; it does not authorize implementation, kit edits, push, CI submission or gate closure. Execution requires the applicable PM stamp/team card and separately recorded authorization. All work follows this plan’s exact file scopes, usage gate, family independence and dangerous-script restrictions.
