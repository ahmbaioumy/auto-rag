# WO-G9-SEC — Access isolation, resource limits and recovery (plan v2)

Status: proposed plan; implementation requires the applicable PM stamp and separate authorization. Gate G9; Tier-F; Lean bar, 2026-12-21. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K/docs/V6_2_GATES_G0_G10.md:16`; `K/docs/REUSE_MAP.md`; `K/docs/contracts/ACCESS_CONTRACT.md` §§0–9, especially §5/§7; `K/config/config.schema.yaml`; `K/config/strings.en.yaml`. Confirm active line mappings before implementation.
- **Project sources:** `PROJECT_HQ/07_DECISIONS_LOG.md`; G4 v2, G5 refresh contract/types, G6 v2; `PROJECT_HQ/BACKLOG.md`; complete original-plan/challenge result.json finalMessages; PM revision rulings.
- No skills authorized. Reuse SQLite, stdlib `hmac`/`base64`/`json`/`hashlib`/`secrets`, existing keyring, sqlglot, structlog and psutil. No itsdangerous dependency; PM-approved stdlib token substitution must be reflected in contract conformance records.
- **Builder lanes:** PM assigns and records eligible builders; independent fixtures/oracles and reviews; preserve A7 restrictions on Luna and oracle-checked metric implementation.
- **Review/Lean bar:** two builder sessions, S-A/S-B; one independent audit and one result challenge; GATE-BLOCKING/BACKLOG classification; one fix round then verify-only; PM final judgment.
- **OWN-10/19:** exact schema keys, complete metadata, ConfigService validation/persistence/runtime proof, literal scan and `G9-MANUAL-DRAFT.md` including index/glossary. G8 owns admin screens and settings-page interaction.
- Standard-user single_pc, local accounts, synthetic/authorized owner-dummy data, masking ON, English-only questions, real pinned ~0.5B GGUF, `127.0.0.1` listeners and zero internet runtime egress. No admin capture/firewall work.
- Before approved kit edits create `_backup_before_G9/`; restamp/validate using `build_v64_bundle.py --check` only. Never run `build_golden.py` or `run_core_harness.py`; preserve unrelated changes.

## Gate, scope and sequencing

IN: local auth/session/bootstrap enforcement, record/document/column default deny, cache partition/invalidation, hostile content, bounded work/deadlines, overload recovery, offline behavior and hardware-bound capacity evidence.
OUT: CSV bulk import and admin screens → G8; OD-06 off-box/share replication → not in G9; owned by G10; destination awaiting owner. Local revocation durability and rollback protection remain mandatory.
S-A freezes and implements core auth_acl.sqlite/session/lockout/bootstrap controls and the existing adapter repair; coordinate shared-file ownership. It cannot claim integrated records/docs/columns acceptance.
S-B requires G4+G5+G6 merged on master, exact SHAs recorded, and G7 timing/hardware harness available. Reuse that harness for saturation/recovery; do not build a second benchmark suite.
Enumerate every active query/retrieval/model/citation/cache/export/refresh/admin/UI/API surface. Missing required engine behavior is HOLD; absent G8 screens are recorded as deferred, not passed.
DONE requires all rows below, no wrong numbers/privacy leaks/security holes, offline-only runtime and OWN-10 proof. Capacity claims apply only to measured hardware/workload.

## Authorization, cache and oracle contract

Runtime policy authority is auth_acl.sqlite; schema roles are bootstrap seeds only. Unknown/disabled/locked/unauthenticated users deny; parent DENY wins; row predicates use fail-closed NULL semantics; D26 columns remain excluded as required.
Authorize before SQL/FTS/vector/RRF/rerank/context/cache/export and recheck immediately before release. Streaming/progress must not disclose unverified evidence. Revocation yields MSG-ACC-02, zero prohibited output, zero affected cache write/export.
Consume G5 AuthorizationSnapshot, AnswerHandoff and full CacheIdentity: principal, role scope, generation, ACL version, all source watermarks, mode, approved_sources, mask_enabled and hidden_names_key. Preserve POC latest refusal and historical-age limits.
Freeze nonempty independent positives/negatives/adversarial cases: two disjoint non-admin users, admin, unknown/disabled/locked users, parent DENY, mixed roles, NULL predicates, denied records/docs/columns and exact permitted answers/citations.
Oracle expectations cannot call product auth/filter/cache/verifier helpers. Use barriers for in-flight revoke/delete/disable; prove authorized access before mutation. Include mask_enabled true↔false and partial-source revoke of a mixed answer.
Cover cold/warm caches, changed generation with unchanged watermarks, ACL/source deletion, restart and rollback. Policy/revocation authority remains outside rollbackable knowledge generations; rollback cannot restore revoked rights.

## S-A / S1 — Core lifecycle and bounded admission

1. Record reuse/file ownership in `G9-REUSE-SCOUT.md` and freeze `G9-SEC-CONTRACT.md`; use existing auth/policy/audit/connector/egress seams and adapter admission. No separate resource_limits subsystem duplicating LocalModelAdapter.
2. Allowed files: these docs, `G9-MANUAL-DRAFT.md`, `R/tests/fixtures/g9/**`, `R/testsupport/g9_oracle.py`, `R/tests/test_g9_*.py`; narrowly coordinated auth/session, `model_adapter.py`, `audit.py`, config/schema/strings/literal-scan changes.
3. Implement signed tokens using stdlib HMAC-SHA256 plus base64/JSON; preserve principal_id, session_generation, issued_at and last_seen_at semantics. Use fixed validation rules, compare_digest, vault-held signing keys and authoritative session activity/generation checks; no plaintext secret fallback.
4. Implement §5 lifecycle and §7 audit obligations exactly as mapped below. First-login change/reset enforcement remains G9 core even though CSV import and its screen belong to G8.
5. Repair `R/engine/model_adapter.py:224-243`: pass request deadline/cancellation into slot acquisition, use `_cond.wait(timeout=remaining)`, check cancellation/expiry before immediate admission and after wake, and decrement `_waiting` exactly once on every exit.
6. Cancellation must wake queued callers promptly; timeout/cancel must not leak slots, queue counts or active work. Preserve MSG-OFF-05 timeout and MSG-OFF-06 busy semantics; freeze cancellation outcome against the message catalogue without mislabelling it as successful completion.
7. Establish one monotonic deadline at request admission from `conversation.max_answer_sec`; include source waits, retrieval, model queue/generation, retries, verification and release. Every stage receives the remaining budget; retries never reset it; cancel/expire produces no later answer/cache write.
8. Reuse source/model caps; enforce the smaller of remaining end-to-end time and the applicable stage timeout. Add deterministic queue-race/timeout/cancel tests and real-model S-B confirmation.

## ACCESS_CONTRACT §5/§7 — one-to-one acceptance mapping

| Normative obligation | Frozen vector / required outcome |
|---|---|
| §5.1 bootstrap lifecycle | ACC-USER-003 and engine portion of ACC-ADMUI-020: empty-store bootstrap; owner-SID-bound one-time token, owner-only NTFS access, configured TTL, expiry/reuse refusal, deletion after successful admin creation. Wizard presentation belongs to G8. |
| §5.1 no unauthenticated reveal | ACC-BOOT-022: unauthenticated loopback client and non-owning SID denied with MSG-ACC-01; zero bootstrap.token bytes. Verify OS access boundary and launcher handoff, not merely an application flag. |
| §5.2 password policy | ACC-PWD-007: minimum length >=12, PBKDF2-SHA256 iterations >=600000, per-user random salt, compare_digest verification; reject weak/local hash settings and short create/reset passwords. |
| §5.2 sql_table exclusion | ACC-SQLE-012: reject auth.method=sql_table at startup/save; app_users excluded from discovery, FTS/vector, model context and disclosures. |
| §5.3 revocation lifecycle | Disable/delete/role-binding removal/policy revoke atomically advance ACL epoch and invalidate sessions; durable local revocation ledger; failed persistence fails closed; restart/rollback cannot resurrect access. OD-06 replication: not in G9; owned by G10; destination awaiting owner. |
| §5.3 lockout/reset | ACC-LOCK-010: five failures lock for configured 15 minutes; sixth attempt MSG-ACC-03; unlock/reset clears lockout appropriately, enforces password floor and increments session generation. |
| §5.4 roles/last admin | ACC-ROLE-008: dependent role delete/rename blocked; BEGIN IMMEDIATE protects every admin-reducing mutation, including concurrent attempts to disable/demote/delete the sole admin. |
| §5.5 sessions | Validate signed payload, authoritative principal/generation, configured 30-minute idle and 12-hour absolute limits; reset/disable/delete/role change invalidate tokens immediately; PM stdlib substitution preserves semantics. |
| §5.5 secrets | ACC-VAULT-013: keyring/DPAPI failure gives MSG-ACC-04; zero plaintext signing keys/credentials in disk/log/error/export outputs. |
| §7 append-only storage | UPDATE and DELETE triggers reject audit_events mutation; SHA-256 prev_event_hash/event_hash chain verifies during audit and restore; missing/broken chain or trigger is a failed check. |
| §7 event coverage/privacy | Required login/account/password/role/revoke/access/query/export events carry permitted principal/sql-hash/epoch/watermark fields; policy_preview coverage follows G8 surface availability; customer text stripped by default. |

## S-B / S2 — Integrated isolation, canaries and four load tiers

Add `R/proofs/prove_g9_security.py` and `G9-EVIDENCE.md`; exercise actual G3/G4/G5/G6 paths with real embeddings/GGUF, including documents and mixed answers. Unit stubs cannot establish gate acceptance.
Run ACCESS_CONTRACT ACL/cache/in-flight/deleted-source vectors through active surfaces, alongside the §5/§7 map; direct/document-borne hostile instructions cannot grant access, write sources, bypass numeric verification or trigger internet fetches.
Patch `audit.py` as required: synthetic phone, customer-ID, email, credential and hidden table/document-name canaries must be absent from unauthorized outputs, audit.sqlite, exception strings, arbitrary detail keys, progress, caches and exports. Include numeric IDs, not only text-pattern matches.
Install proactive egress guards before network-capable imports; verify parser/model children receive `build_offline_env()` and their own enforcement. Test IPv4/IPv6 TCP, UDP/DNS and short-lived attempts, startup/error paths and clean restart.
psutil polling is corroborating evidence, not prevention: the <250 ms burst gap cannot establish zero egress. Record permitted loopback/owner-dummy proof traffic separately; other traffic is denied without elevated tools.
Freeze host/CPU/RAM/OS/Python, model/artifact hashes, corpus bytes/counts, ACL mix, request mix, repetitions, cold/warm split and numeric recovery deadline before measurement. Reuse G7 raw-run/timing format.
With C=model.max_concurrent_requests and Q=model.pending_queue_max, freeze simultaneous offered tiers: 1, C, C+Q, 2×(C+Q); defaults C=2,Q=8 give 1/2/10/20. Synchronize arrival and retain active work so saturation is actually reached.
At overload require refused_count>0 with MSG-OFF-06; active<=C and waiting<=Q throughout. Track every request ID to exactly one terminal completed/refused/cancelled/failed outcome; admitted IDs are separately counted; zero missing/duplicate terminal IDs.
Every successful admitted answer must match the independent numeric/evidence/ACL oracle; timed-out/cancelled work releases nothing. After offered load stops, recover within the frozen deadline without restart and prove a fresh authorized request succeeds.
Report throughput, p50/p95, refusals/errors/cancellations, recovery time and peak resources from raw measurements only; no extrapolated production/user-count claims.

## OWN-10 and gate acceptance

Use exact keys: `sources.query_timeout_sec`=30 [5,600]; `sources.max_parallel_queries`=2 [1,16]; `sources.max_rows_per_query`=50000 [100,1000000]; `model.max_concurrent_requests`=2 [1,16]; `model.request_timeout_sec`=60 [10,300]; `model.pending_queue_max`=8 [1,64]; `conversation.max_answer_sec`=90 [10,600]; `network.egress_scan_interval_ms` with its existing schema default/range.
Preserve auth/session/lockout keys, locked local-auth/fail-closed/vault floors, privacy.mask_customer_data=true and privacy.log_customer_text=false. Any additional operational limit needs full label/default/recommended/help/range/group/tier/manual metadata before code; no duplicate shorthand settings.

| G9 gate row | Required evidence |
|---|---|
| CORE-ACL-02 / records/docs/columns | Full independent matrix, positive controls, prefilter/release traces, §5/§7 vectors and hostile-content checks; zero cross-user content/metadata leakage. |
| Cache partition/invalidation | Complete identity dimensions; mask toggle; mixed-answer partial revoke; generation/epoch/watermark/deletion/in-flight/restart/rollback cases; zero prohibited hits/writes. |
| Load ramp/recovery | Four non-vacuous tiers, bounded queues/deadlines/cancellation, exact completed answers, exhaustive IDs and measured recovery. |
| No network/unsafe source access | Main/child IPv4/IPv6/UDP prevention evidence, offline env, read-only source connector and zero unapproved traffic/writes. |
| Hardware-bound capacity / OWN-10 | Raw host-bound runs, no extrapolation; exact-key validation/save/reload/runtime effect, literal scan and manual proof. |

## v1→v2 changes and exit

- F1: exact schema keys and end-to-end deadline; F2: explicit existing adapter wait/cancellation repair rather than duplicate admission code.
- F3: §5/§7 one-to-one vectors including bootstrap SID, password/lockout, last admin, sql_table, vault and audit integrity; F4: phone/customer-ID canaries plus IPv6/UDP/child-env prevention.
- F5: hard G4+G5+G6 merge prerequisite, four saturated tiers and mask/partial-revoke cache cases; PLAN-IMPROVEMENT: stdlib signed tokens, bounded core scope and G7 harness reuse.
- Carry CSV/admin-screen completion to G8, including UI portions of ACC-ADMUI-020/ACC-SCOPE-021/ACC-BULK-023/ACC-MASK-024; engine security remains G9. BL-G5-04 startup/wake belongs to app-shell wiring; OD-06 replication: not in G9; owned by G10; destination awaiting owner.
- Exit: exact tested revision, surface inventory, fixture/oracle hashes, nonempty counts, auth/cache/admission traces, canary/egress results, real-model runs, hardware/timings/recovery, OWN-10/manual proof and review dispositions. Affected tests locally; full suite on authorized private Windows CI.
- Authorization boundary: plan only; no implementation, kit edit, commit, push, CI submission or gate closure authorized here. Missing required evidence means HOLD; deferred UI/replication is not reported as tested.

## Amendment 2026-12-22 (top PM ruling)

OD-06 off-box/share replication wording changed in three places (OUT line, §5.3 revocation row, carry-over list) to: "not in G9; owned by G10; destination awaiting owner". No G9 build change.
