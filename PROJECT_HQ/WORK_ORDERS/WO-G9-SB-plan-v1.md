# WO-G9-SB plan v1: knowledge-store "writer item" (fair publisher access, clear timeout messages, legitimate restore)

Base: `g9-build` (store code = G3, `autorag/engine/knowledge_store.py`, tests `autorag/tests/test_g3_store.py`). Plan only; no code, no run. Author: claude-alt Sonnet (plan writer). Tier-F (data integrity, audit, restore/tamper). Standard user only (`OWN-19`), offline, `OWN-10`. Plan is a sub-item of `WO-G9-SEC` S-B (`WO-G9-SEC-plan-v2.md`, stamp `WO-G9-SEC-STAMP.md`); it needs its own PM approval line + stamp (`OWN-20`) before any worker edits.
Evidence used: `G3-EVIDENCE.md` §6 (Verdict A, worst 10.3 s with 8 tight-loop readers, 1.3 s realistic, 20/20 PASS max 1.81 s under 4 CPU + 4 fsync load; "KNOWN LIMIT: no fairness guarantee for writers... binding G9 S-B items"); G3 code read in full (`commit_lock` :605, `_txn` :318, `_pin` :922, `_unpin` :975, `_busy_refused` :228); `auth_store.py` ledger/rollback pattern (:166, :188); `auth_session.py` vault key loader (:73); `G9-SEC-CONTRACT.md:16`.

## 0. Why readers starve a publisher (root cause, from the code)
- A reader does **two sqlite write transactions** per read: `_pin` (`BEGIN IMMEDIATE` + INSERT, :927) and `_unpin` (DELETE, :978). So 8 tight-loop readers are 8 competing meta writers.
- SQLite's busy handler (Python `sqlite3.connect(timeout=...)` = `sqlite3_busy_timeout`) is **not a queue**: each loser sleeps a backoff step (up to ~100 ms) and retries; whoever wakes when the lock is free wins. The publisher's `BEGIN IMMEDIATE` (`_txn`, :322) and the audit append share that lottery. No ordering, so wait time is unbounded in theory (G3 saw 10.3 s).
- The OS commit lock (`_try_lock`, polled with `sleep`) is writer-vs-writer only and not involved in reader starvation.

## 1. (a) FAIR WRITER ACCESS
### 1.1 Mechanism: writer-intent gate (turnstile), cross-process
- **Source (pattern only, no code copied):** the "no-starve readers-writers" turnstile, A. Downey, *The Little Book of Semaphores* §5.2 (Green Tea Press, free, CC BY-NC; pattern is public-domain knowledge, we copy no text). Rationale for SQLite behaviour: SQLite docs "File Locking And Concurrency" and `sqlite3_busy_timeout` (public domain). Python stdlib only, **no new dependency**.
- **Realisation reuses the existing OS-lock code** (`_os_lock` / `_os_unlock`, :487): the lock file `meta.commit.lock` gets a **second byte** at a new offset `_GATE_BYTE_OFFSET` (internal layout constant, goes in the one marked constants block). Byte-range locks are released by the OS when a process dies, same R-S3-1 property as the commit lock, so a dead writer never leaves the gate closed.
- **Writer side** (new `_raise_gate()` context, used only around the meta write window, **not** during staging/file writes, so readers keep reading the old generation while a build runs): take the commit lock as today, then immediately before `BEGIN IMMEDIATE` in `_txn()` (covers publish `_commit_meta`, `_set_active`, gc mark, orphan intent, restore ledger step) lock the gate byte (non-blocking succeeds at once: only commit-lock holders ever take it), run the txn, unlock. Gate hold time = drain of in-flight pins + one txn (milliseconds).
- **Reader side** (`_pin` only): before `BEGIN IMMEDIATE`, probe the gate byte (try-lock then unlock at once; a probe never holds it). Gate closed -> sleep `rename_retry_wait_ms` (existing borrowed pause) and retry until `knowledge.reader_wait_sec`, then refuse (§2). `_unpin` is **not** gated (a pin must always be releasable; no reader-holds-pin-while-waiting-at-gate deadlock; each reader has at most one unpin in flight, so writer wait stays bounded).
- **Bound (argument the tests check):** after the gate closes no new pin can start; only pins already past the probe (at most N readers, one txn each) and at most N unpins are ahead of the writer, so writer wait <= (2N txn times + one busy backoff step of <= 100 ms), independent of how fast new readers arrive. Today it has no bound.
- **Not changed:** journal mode stays rollback-journal. **WAL rejected for this WO** (changes on-disk files `-wal`/`-shm`, breaks the "meta.sqlite only" backup/restore assumption and several G3 tests; WAL still has one writer at a time and the same unfair busy handler, so it would not fix starvation). Writer-vs-writer fairness (3+ polling writers on the OS lock) is not in scope; measured only, BACKLOG if a test shows it (`test_many_threads_never_hold_the_lock_together` already passes).
- Writer priority can be switched off (diagnosis) with the setting below; default on.

### 1.2 Settings (OWN-10; `config.schema.yaml` + `default.yaml`; every key has type, default, range, admin_label, description, help, recommended, screen `Knowledge > Versions`, group `knowledge`, tier Advanced)
| Key | Default | Range | Meaning (admin wording) |
|---|---|---|---|
| `knowledge.reader_wait_sec` (new) | 15 | 1-600 | "How long a question waits for a save in progress to open the knowledge before giving up." 15 s sits above the 9.59 s G3 worst case. |
| `knowledge.writer_priority` (new, bool) | true | - | "Let a save go ahead of new readers so it is never held up for long." Off only for diagnosis. |
| `knowledge.commit_lock_wait_sec` (existing, 30) | unchanged | 1-600 | Stays the **writer's** wait (lock + meta transaction). 30 s sits above the 17.33 s ceiling. |
- Proof targets (not admin-facing, named, in the engine-settings file read by `get_engine_setting`, new section `g9_store_fairness`; builder confirms the exact file next to `audit.sentinel_no_port`): `publish_ceiling_sec_heavy = 17.33`, `reader_wait_ceiling_sec_heavy = 9.59`, `publish_ceiling_sec_light = 2.0` (G3: 1.3 s observed realistic, 1.81 s max under CPU+fsync load; PM to confirm), `readers_heavy = 8`, `readers_light = 2`, `reader_pause_ms_light = 50`, `heavy_publishes = 10`, `light_publishes = 20`, `repeat_runs = 20`, `background_cpu_procs = 4`, `background_fsync_procs = 4`. No literal in test or product code (`test_literal_scan` stays green).
- Honest note: 17.33 s / 9.59 s are **ceilings** from G3 load data, not the expected result. The gate should land far below them; the evidence file reports measured median/p95/max so the PM can tighten the ceilings later (open question 1).

### 1.3 How it is measured (standard user, temp folders, no admin tools, no sockets: `g3_netguard`)
- Harness: new `autorag/tests/test_g9_sb_fairness.py` + helper in `autorag/testsupport/` (reuses the `_reader_loop` / `_publish_multi` / `_generation_view` helpers from `test_g3_store.py` by import or small copy; reuses the G7 timing harness named in the stamp for the timer/report format, no second benchmark suite).
- **Readers are real processes** (`subprocess`, `sys.executable`, same pattern as `TestKernelLockR1`) for the cross-process gate; thread readers add the same-process case. Reader loop: `with store.reader(): read all files`, `sleep(0.001)` (heavy) or `sleep(0.05)` (light). Each reader logs per-pin wait (time inside `_pin`) to a temp JSONL.
- **Light tier:** 2 readers, 50 ms pause, 20 publishes. Pass: every publish wall time <= `publish_ceiling_sec_light`; zero reader refusals.
- **Heavy tier:** 8 readers tight loop, 10 publishes (also one `rollback`, one `activate`, one `gc` to cover all writer paths). Pass: max publish <= 17.33; max reader pin wait <= 9.59; zero errors except none expected; zero mixed-generation views (`_generation_view`); `verify_audit_chain()` true; `verify_generation` true for all.
- **Combined tier (as G3 proof):** heavy + 4 CPU busy-loop processes + 4 fsync-writer processes (plain `python -c` children, no admin tool). Repeat `repeat_runs` = 20 times, 20/20 must pass.
- **Report:** p50 / p95 / max of publish time and reader pin wait per tier, writer-priority on vs off, written to `PROJECT_HQ/WORK_ORDERS/G9-SB-FAIRNESS.md` (junit + JSON kept like `run-G3-evidence*`).
- **Deterministic tests (these carry the "goes red without the protection" proof; the timing tests are statistical and cannot):** (1) with the gate raised by a writer thread parked via `txn_hook`, 8 reader threads attempting `_pin` all stay out until it drops, then all proceed; (2) with 8 readers parked **just before** `BEGIN IMMEDIATE` (new `pin_hook`, like `kill_hook`), the writer's txn completes without waiting for any of them to re-loop; (3) gate released on `SimulatedKill` and on a killed child process (new reader never blocked after a writer is killed); (4) `writer_priority=false` removes the gate (mutation run shows (1)(2) red). Starvation under load is shown as a measured comparison (off vs on), not as a pass/fail test, because it is probabilistic.

## 2. (b) CLEAR TIMEOUT MESSAGES
Existing ids (kit `strings.en.yaml`): `MSG-KNW-39` ("busy right now", used today for **every** sqlite-busy or OS-lock timeout), `-43` (build time), `-44` (files in use), `-47` (lock lost), `-55` (saved, cleanup failed). All are one-line plain English but 39 does not say who waited or whether anything was saved. **New ids (approved kit step; ids 56+ are free; back up to `_backup_before_G9/` first; `build_v64_bundle.py --check` only; restamp):**
- `MSG-KNW-56` writer timed out: "This update was not saved because the knowledge store stayed busy for {seconds} seconds. Your current version is unchanged. Try again in a minute; if it keeps happening, ask your admin to raise 'Wait for another save'."
- `MSG-KNW-57` reader timed out: "The knowledge could not be opened in time because a save was in progress. Nothing was changed. Try your question again in a moment."
- `MSG-KNW-58` reader during restore: "The knowledge is being restored by an administrator. Try again in a few minutes."
- `MSG-KNW-59` restore refused: "The restore was not done because {reason}. Your current version is unchanged."
- `MSG-KNW-60` store older than its record: "The saved knowledge is older than the app's record of it, so it was not used. Ask your administrator to restore the newest copy or confirm the restored copy in Knowledge > Versions."
- `MSG-KNW-61` restore recorded: "The restored copy was accepted by {admin_id}. It is now in use and the change is in the audit log."
- `MSG-KNW-39` stays for "another save holds the commit lock" (writer waited for another writer); its literal text is asserted at `test_g3_store.py:563`, so it is not reworded.
- **Routing:** `_busy_refused` takes a role (`reader|writer`); `_pin`, `reader()`, `reader_for()`, `active_generation`, `generation_ids`, `watermarks`, `audit_events` -> 57; `_txn`, publish/gc/rollback/activate/recover, `_next_gen_id`, `_finish_orphans`, `_drop_intent`, `_retry_marked_folders` -> 56; `commit_lock` held by another process -> 39 (unchanged). `{seconds}` is the configured wait, filled by `get_message`. Fixed text only (no raw error leaks; `_store_boundary` unchanged).
- **Audited, without needing the busy database:** writer timeout is recorded after the gate and commit lock are released (`knowledge_writer_timeout`, rule `KNW-FAIR-01`, details `waited_sec`, `action`). Reader timeout cannot write while the store is busy, so it is **counted in memory and flushed as one `knowledge_reader_timeout` event (rule `KNW-FAIR-02`, `count`, `max_wait_sec`) in the next successful store write or pin**. A kill before the flush loses the count (stated limit; Lean bar). Event kinds/rule ids match `MSG-AUD-01/02` patterns.
- **Surfacing:** the refusal is a `StoreRefusedError` carrying the id as today; UI/admin pages already show it. G3 tests asserting 39 for sqlite contention (`:1045`, `:1073` x3 actions, `:1114` x10 calls) are **changed to the new ids in the same commit** (declared test change; `test_g3_store.py` hash in `G3-EVIDENCE.md` is re-stamped by the evidence refresh, PM to confirm, open question 2).

## 3. (c) LEGITIMATE RESTORE vs ROLLBACK ATTACK
Scope split: copying a whole backup into place and the Alembic migration restore (`PUB-MIG-009`) are **G5** (`REUSE_MAP.md` row "Knowledge store migrations"); this WO adds only what the store needs to recognise and audit a restore. Builder first reads `g5-build` for an existing restore/backup helper and reuses it (open question 4).
### 3.1 Today's gap
`meta.sqlite` holds generations, active pointer **and** the audit chain, so a file-copy of an older `meta.sqlite` (plus older `vNNN` folders) is internally consistent and the chain verifies: nothing detects that the store went backwards, and `_next_gen_id` could hand out a reused number if the copy predates it.
### 3.2 Continuity record outside the database (reuse: `auth_store.py` revocation ledger pattern)
- New `meta.ledger.jsonl` in the store root (layout constant in the marked block; new small module `engine/store_ledger.py`, copy-pattern of `auth_store._append_ledger/_record_hash/_check_rollback`; **no change to `auth_store.py`**). One hash-chained line (`prev_sha256`, `sha256`, fsync) per state change, appended **after** the meta commit and before the commit lock is released: `store_epoch`, `max_gen` (highest number ever recorded, deleted rows included), `active_gen`, `audit_head` (last `event_hash`), `kind` (`publish|rollback|activate|restore_accepted|resync`), `admin_id` (`system` for builds), `timestamp`. Crash between commit and append leaves the ledger **behind** meta, the safe direction; `recover()` appends a `resync` entry and audits it. `store_epoch` is a counter in `store_info` bumped in every writing txn (schema stays version 1: a missing key reads as 0 and is created lazily, so G3 stores open unchanged).
- **Rollback check** (new `_check_continuity()`, run in `__init__` after `_init_meta`, in `recover()`, and before every writer action): meta older than the last ledger line (lower `store_epoch`, or lower `max_gen`, or the ledger's `audit_head` not found in the audit chain) = **STALE**. STALE: writers refuse `MSG-KNW-60`; readers refuse `MSG-KNW-60` (fail closed, same as the access ledger, `G9-SEC-CONTRACT.md:16`; open question 3); audited `knowledge_store_stale` (`KNW-RESTORE-01`) once per detection into the **ledger folder file**, not the old chain (the chain is the rolled-back one).
### 3.3 What makes a restore legitimate
- `accept_restored_copy(admin_id, reason)` (new store entry; `StoreRefusedError` 59 when refused). Requires: (1) STALE state **or** an explicit older active generation request; (2) a named admin: store takes `admin_id` plus an injected `admin_check(admin_id) -> bool` from the app layer (default refuses, fail closed; real wiring to `AuthStore` roles is the caller's job and is tested with a fake); (3) the restored copy verifies: every generation folder `_verify_folder` against the restored meta's manifest hashes, `verify_audit_chain()` true, schema version current; (4) a **signed ledger entry**: HMAC-SHA256 (stdlib `hmac`) over the record with the OS-vault signing key, loaded by the existing `load_signing_key` pattern (`auth_session.py:73`; fail closed `MSG-ACC-04` when the vault is unreadable, no fallback). The entry holds `admin_id`, `reason`, old ledger head (epoch, max_gen, audit_head), new baseline from the restored meta, and `older_by` (epochs, generations lost). Then the baseline resets to the restored meta, the commit step bumps `store_epoch` **above the old ledger value** (so a later copy of the pre-restore file is STALE again), `_next_gen_id` uses `max(recorded, ledger.max_gen, on disk)` (numbers are never reused after a restore), and one audit event `knowledge_restore_accepted` (`KNW-RESTORE-02`, admin, reason, from/to epoch, from/to active gen) goes into the restored chain.
- **Why this is not confusable with an attack:** an attack (or a mistaken copy) produces the same STALE file state but **no signed `restore_accepted` entry**, so it stays refused and logged; only a named admin through the app can clear it, and the clearing is itself an append-only, signed, audited fact (who, why, how far back). The one remaining hole (same Windows user with vault access forges an entry) is outside the POC threat model (`single_pc`, `OWN-19`) and is stated in the manual and BACKLOG.
- **Rollback/activate inside the live store** (older generation, no file copy): already audited (`knowledge_rollback` `KNW-ROLLBACK-01`, `knowledge_activate` `KNW-ROLLFWD-01`), never STALE (epoch only goes up). Change: both take an optional named `admin_id` recorded in the audit event and the ledger entry; `rollback`/`activate` stay callable without it by internal code (startup fallback keeps `system`).
### 3.4 What readers see during a restore
- `accept_restored_copy` runs under the commit lock and the writer gate (same window as §1, a few ms for the baseline swap, verification before it). Pins in flight finish on their generation. New readers get `MSG-KNW-58` only if a restore marker is set in `store_info` (`restore_state=running`, written in the same txn and cleared in the final txn; a crash leaves it set and `recover()` clears or refuses by re-running the verification). Otherwise they simply read the old state and, after commit, the restored one. A reader never mixes generations (pin rules unchanged; `_generation_view` check in the tests). During STALE (before acceptance) readers see `MSG-KNW-60`.

## 4. Tests first (new files `test_g9_sb_fairness.py`, `test_g9_sb_timeouts.py`, `test_g9_sb_restore.py`; fail -> pass plan)
Order: write every test first, run, show **red for the right reason** (no gate, ids 56-61 absent, no ledger), then implement, then show green. Each protection also gets a mutation run (remove it, test must go red).
| Test | Red before because | Protection removed in mutation |
|---|---|---|
| `fairness::test_gate_blocks_new_pins_until_writer_commits` (8 reader threads) | no gate | `_raise_gate` / probe |
| `fairness::test_writer_txn_does_not_wait_for_relooping_readers` (pin_hook) | no hook, no gate | gate probe in `_pin` |
| `fairness::test_gate_released_after_kill_and_after_child_death` | no gate | OS byte release / `finally` |
| `fairness::test_unpin_never_waits_at_gate_no_deadlock` | n/a new | ungated unpin |
| `fairness::test_light_load_ceiling`, `::test_heavy_8_readers_ceiling` (17.33 / 9.59 / light 2.0), `::test_combined_load_20_of_20` | G3 baseline worst 10.3 s, unfair; ceiling asserts + report | `writer_priority=false` (comparison only, not a pass/fail mutation) |
| `fairness::test_reader_gate_wait_times_out_with_msg_57`, `::test_writer_txn_wait_times_out_with_msg_56` (small waits, `holder.execute("BEGIN IMMEDIATE")`) | ids absent | role routing |
| `timeouts::test_message_ids_exist_and_text_is_plain` (56-61, `{seconds}`/`{admin_id}` filled, no raw error text) | ids absent | strings entry |
| `timeouts::test_writer_timeout_is_audited_and_chain_verifies`, `::test_reader_timeouts_are_counted_and_flushed_once`, `::test_reader_timeout_audit_never_blocks_or_hides_refusal` | no events | flush / writer audit |
| `timeouts::test_msg_39_still_used_for_commit_lock_held_by_another_writer` | guards G3 `:561` | routing |
| `restore::test_older_meta_copy_is_stale_and_refused_msg_60` (copy `meta.sqlite` + folders after 2 publishes, publish 2 more, put the old copy back) | no ledger | `_check_continuity` |
| `restore::test_unsigned_or_edited_ledger_entry_does_not_clear_stale` (bad hmac, broken chain, wrong admin) | no ledger | hmac check / chain check |
| `restore::test_named_admin_accepts_restored_copy_signed_audited_and_gen_numbers_not_reused` | none of it | acceptance path |
| `restore::test_non_admin_or_missing_admin_check_refused_msg_59`, `::test_vault_unreadable_fails_closed` | none | `admin_check`, key loader |
| `restore::test_restored_copy_failing_verify_or_audit_chain_is_refused` | none | step (3) |
| `restore::test_pre_restore_copy_is_stale_again_after_acceptance` | none | epoch bump |
| `restore::test_readers_during_restore_get_msg_58_never_mixed_generation` (marker + `_generation_view`) | none | marker/gate |
| `restore::test_crash_between_commit_and_ledger_append_resyncs_not_stale` (kill hook after meta commit) | none | resync path |
| `restore::test_rollback_and_activate_record_admin_id_in_audit_and_ledger`, `::test_g3_stores_without_epoch_key_open_and_get_epoch_lazily` | none | admin kwarg / lazy key |
| Updated G3: `test_g3_store.py` lines for 39 -> 56/57 (see §2); `TestLayoutConstantsBlock._NAMES` adds the ledger name; `test_every_new_message_id_exists_in_the_strings_file` list extended | change declared | - |
Gates that must stay green: all existing `test_g3_store.py` (130-test module, incl. kill points 1-6, `TestKernelLockR1`, `TestSqliteBusyRefusal` after the declared id change), `test_literal_scan`, `test_core_purity`, `test_check_kit`, `test_manifest`, `test_g9_*`. Run by GPT Luna / agy Hydrogen (reviewers do not run; `OWN` read-only review rule); CI full suite on the private Windows runner; no `build_golden.py`, `run_core_harness.py`, or non-`--check` bundle build.

## 5. Risks
| Risk | Mitigation |
|---|---|
| Gate probe adds a syscall pair per read | measured in the light tier; reader latency delta reported in `G9-SB-FAIRNESS.md`; no ceiling change |
| Byte-range lock semantics differ Windows (`msvcrt`) / POSIX (`flock`, whole-file on Linux CI) | `flock` has no byte offset, so POSIX uses a second lock file `meta.gate.lock`; same helper, both covered by a unit test; Windows is the product target |
| False STALE locks the app after an innocent crash | ledger is appended **after** commit so a crash leaves it behind, never ahead; `resync` test; STALE message names the fix; one admin action clears it |
| Ledger deleted by hand | missing ledger with a non-empty store = `resync` baseline + audited `knowledge_ledger_missing`, not STALE (cannot prove rollback; stated limit) |
| Vault key unavailable on a legit restore | fail closed with `MSG-ACC-04`; admin fixes the vault first; no unsigned bypass |
| Reader refusal on STALE takes the app down | deliberate fail-closed; open question 3 |
| Deferred reader-timeout audit lost on kill | stated limit, counted not silent |
| Statistical load tests flaky on CI | ceilings are far above expected; deterministic tests carry the red/green proof; 20-run repeat as G3 |
| G3 test churn (~14 assertions) | single declared commit, evidence re-stamp via PM |

## 6. Rollback
- Code: revert the S-B commits on `g9-build` (settings and strings are additive; unused keys are harmless). `writer_priority=false` restores today's behaviour without code change.
- Data: `store_epoch` key, `meta.ledger.jsonl` and `restore_state` are additive; schema version stays 1 so G3 builds open an S-B store and vice versa (a G3 build ignores the ledger and the STALE check, which is the pre-S-B behaviour). Deleting the ledger returns to today's behaviour (audited `ledger_missing` once).
- Kit: restore `config.schema.yaml`, `default.yaml`, `strings.en.yaml` from `_backup_before_G9/`; `build_v64_bundle.py --check`.

## 7. Files touched
- New: `autorag/engine/store_ledger.py`; `autorag/tests/test_g9_sb_{fairness,timeouts,restore}.py`; `autorag/testsupport/g9_sb_load.py` (load/measure helper); `PROJECT_HQ/WORK_ORDERS/G9-SB-FAIRNESS.md` (evidence); manual/glossary entries in `G9-MANUAL-DRAFT.md` (gate, restore, "store older than record").
- Change: `autorag/engine/knowledge_store.py` (gate, `_pin` probe + `pin_hook`, role-aware `_busy_refused`, `_check_continuity`, `accept_restored_copy`, `admin_id` on rollback/activate, `_next_gen_id` uses ledger max, reader-timeout counter); `autorag/tests/test_g3_store.py` (declared id/constants changes only).
- Kit (back up to `_backup_before_G9/` first, `--check` then restamp): `config/{config.schema.yaml,default.yaml,strings.en.yaml}` (2 settings, 6 messages), engine-settings file (`g9_store_fairness`).
- HQ: `07_DECISIONS_LOG.md` (`D-G9-SB`), `BACKLOG.md` (forgery by same-user malware; writer-vs-writer fairness if measured; G5 backup helper link).
- Not touched: `auth_store.py`, `audit.py`, `appcontainer_worker.py`, model/egress code.

## 8. Reuse-first (`REUSE_MAP.md` + code)
| Need | Reused | New glue |
|---|---|---|
| OS lock + death release | `_os_lock/_os_unlock`, R-S3-1 | second byte/file |
| Fair ordering | Downey turnstile pattern (public, no code) | `_raise_gate`, probe |
| SQL contention handling | stdlib `sqlite3` busy timeout, `BEGIN IMMEDIATE` as today | role routing |
| Hash-chained ledger + rollback check | `auth_store.py` pattern | `store_ledger.py` (copy-pattern) |
| Signature + vault key | stdlib `hmac`, `auth_session.load_signing_key` / `keyring` (already pinned, MIT/PSF) | HMAC over ledger record |
| Audit chain | `AuditStore.append_event` in the same txn | 5 new kinds / rule ids |
| Restore/backup copy, migration restore | **G5** (`PUB-MIG-009`, Alembic): not rebuilt here | acceptance only |
| Load/timing | G7 harness (named in stamp), G3 `_reader_loop`, `TestKernelLockR1` subprocess pattern | `g9_sb_load.py` |
Must-be-written components: none of the six; this is glue. No new dependency (stdlib only); nothing to vendor; offline.

## 9. Size tier and review
**Big / risky -> Tier-F** (store integrity, audit chain, restore, tamper). `OWN-20`: plan -> Tier-F review (different family from this Claude author) -> PM stamp `WO-G9-SB-STAMP.md` + commit -> team card -> worker. `OWN-23` reuse scout (Luna/Sonnet/Hydrogen) before build for the lock/ledger patterns, suggestions only. Builder not Claude Sonnet author of this plan if the PM wants independence; result challenger from a different family than the builder.

## 10. Open questions for the PM
1. Keep 17.33 s / 9.59 s as pass/fail ceilings, or tighten after the first measured run (expected far lower)? Light ceiling 2.0 s OK?
2. Re-run/re-stamp G3 evidence for the changed `test_g3_store.py` lines, or keep G3 untouched by leaving MSG-KNW-39 for sqlite-busy paths and adding 56/57 only to the new gate timeouts?
3. STALE store: readers refuse (fail closed, default here) or read-only with a banner?
4. What does `g5-build` already provide for backup/restore (`PUB-MIG-009`)? S-B must reuse it and only add acceptance; builder reads it first.
5. Is `admin_check` injection acceptable until the admin UI/role wiring exists, or should S-B wait for it?
6. `writer_priority` as an admin setting (default on) or fixed on with no switch?
7. Reader-timeout audit deferred (counted, flushed on next write): acceptable under the Lean bar?
