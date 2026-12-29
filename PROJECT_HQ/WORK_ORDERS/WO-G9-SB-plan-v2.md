# WO-G9-SB plan v2: knowledge-store "writer item" (fair publisher access, clear timeout messages, legitimate restore)

Base: `g9-build` (G3 store, `autorag/engine/knowledge_store.py`). Supersedes v1 (`da0da51`, kept). Plan only; no code, no runs. Tier-F (data integrity, audit, restore/tamper). Standard user only (`OWN-19`), offline, `OWN-10`, no new dependency. Sub-item of `WO-G9-SEC` S-B (starts after G4+G5+G6 are merged, per `WO-G9-SEC-STAMP.md`; the builder rebases on the G5 store, which adds a `source_cursors` table and `MSG-PRV-01`; nothing here depends on those). Needs its own PM approval + stamp (`OWN-20`) before any worker edits.

## 0. What changed vs v1
1. **Targets replaced** by user-acceptance targets (§2). 17.33 s / 9.59 s are no longer limits; they are only the G3 "before" numbers in the report.
2. **Simpler design compared first** (§1): pin without the meta write lock vs turnstile; turnstile kept, with a measured trigger to switch (§1.4).
3. **Honest numbers** (§2.4): publisher target reached with large margin; reader max-wait target is **expected but not guaranteed** because the turnstile does not remove reader-vs-reader contention. Stated, with the trigger.
4. Publisher dies / hangs holding the gate, and writers starving readers: answered (§1.3), with a cooldown rule.
5. Settings realigned: `reader_wait_sec` default **5** (not 15), new `publish_wait_sec` 10, `writer_priority` **locked on** (§3).
6. **G3 tests and G3 evidence are not touched** (Q2): `MSG-KNW-39` stays on all existing sqlite-busy paths; `MSG-KNW-56/57` only on the new gate timeouts (§4). New settings fields default to "old behaviour" in `StoreSettings`, so every existing G3 test runs unchanged.
7. Restore: **third anchor in the OS vault** so ledger + database rolled back together are noticed (§5); G5 read-only check done: no store backup/restore code exists on `g5-build` (§5.1).
8. All new kit ids and settings go into **one G9 kit step** (§4.3); this WO edits no kit file.
9. `audit.py` is not touched (ledger stores an audit event **count**, not a hash head).

## 1. (a) FAIR WRITER ACCESS
### 1.1 Cause (code facts)
A reader does two meta write transactions per read: `_pin` (`BEGIN IMMEDIATE` + INSERT) and `_unpin` (DELETE). SQLite's busy handler (`sqlite3_busy_timeout`, Python `timeout=`) is a retry lottery, not a queue: losers sleep a backoff step (up to ~100 ms) and retry. So a publisher competes with every reader, and readers also compete with each other.

### 1.2 Simpler design compared first: pin WITHOUT the meta write lock
Design B: a reader pins by taking a **shared byte-range lock** on a per-generation byte (`pins.lock`, byte = gen_id; Windows `LockFileEx` shared via ctypes, POSIX `flock LOCK_SH`), after a plain read of the active generation, then re-checks the row is `committed`. gc takes the **exclusive** lock on that byte (non-blocking) before marking a row deleted and holds it until the folder is gone; a failed exclusive = pinned = skip. Windows releases byte locks when a process dies, so there are no stale pins and no `reader_pins` table.
| | Design B (shared lock per generation) | Design A (turnstile, chosen) |
|---|---|---|
| Publisher competes with | only other publishers | in-flight readers only for a bounded moment |
| Reader vs reader | no contention at all | still contend for the meta write lock (lottery) |
| Crash safety | OS releases locks; no stale-pin logic | OS releases gate on death; stale pins keep today's C3 logic |
| Reaches targets | by construction | publisher yes with large margin; reader max-wait expected, not guaranteed (§2.4) |
| Blast radius | removes `reader_pins` semantics: ~15 G3 tests (`TestPinsAndGC`, PIN-002..005 stale-pin vectors, `TestGcRaceF2F10` `_pin/_unpin` API, `TestPinLivenessR2`, `TestOwnerBoundaryStoreR9` mocks) and contract vectors `KNW-PIN-002..005` change; shared locks need new ctypes `LockFileEx` code (`msvcrt` only has exclusive) | additive: new byte + probe; no G3 test or contract vector changes |
| Ruling fit | conflicts with "do not reopen G3 tests/evidence" | fits |
**Choice: Design A first**, because it fits the no-reopen ruling and is additive and reversible, and it reaches the publisher target with a wide margin. Design B is the **named contingency** (§1.4): it is the better design if measurement shows the reader targets cannot be met with A. It needs a PM go (kit contract change for `KNW-PIN-*`).

### 1.3 Design A: writer-intent gate (turnstile)
- **Source (pattern only, no code copied):** "no-starve readers-writers" turnstile, A. Downey, *The Little Book of Semaphores* §5.2 (free book); SQLite docs "File Locking And Concurrency" / `sqlite3_busy_timeout`; stdlib only.
- **Gate:** a second OS lock byte in `meta.commit.lock` at a new offset (reuse `_os_lock/_os_unlock`); POSIX (no byte ranges with `flock`) uses a second file `meta.gate.lock`. Both names go into the one marked layout-constants block.
- **Writer:** after taking the commit lock, a user-facing writer (`publish`, `activate`, `rollback`, restore acceptance) locks the gate **only around its one meta transaction** (not during staging/file writes, so readers keep reading the old generation while a build runs), runs the txn with busy timeout `publish_wait_sec`, unlocks. `gc`, orphan cleanup and `recover` do **not** use the gate (maintenance may wait for readers; it has its own timeout and retries).
- **Reader:** `_pin` probes the gate byte (try-lock + unlock, never held) before `BEGIN IMMEDIATE`; closed = sleep `rename_retry_wait_ms` and retry until `reader_wait_sec`, then `MSG-KNW-57`. `_unpin` is never gated (no reader-holds-pin-while-waiting-at-gate deadlock; each reader has at most one unpin ahead of the writer).
- **Publisher dies while holding the gate:** the OS drops the byte lock with the process; the next reader probe succeeds at its next poll (<= `rename_retry_wait_ms`); the dead commit lock is taken over as today (C3 liveness). Tests: `SimulatedKill` inside the gate window, and a **real child process killed** with the gate held. **Publisher alive but hung inside the window:** the window is bounded by `publish_wait_sec` for the txn; a truly stuck process is covered by the reader side: no reader waits more than `reader_wait_sec` and gets `MSG-KNW-57` (never a hang). Test with `txn_hook` that sleeps.
- **Can writers starve readers? Yes, in principle** (back-to-back publishes keep the gate closed ~100%; a reader polling every 200 ms can miss a short open gap repeatedly). Rule: **cooldown** - after releasing the gate, the same store object waits `rename_retry_wait_ms` before it may raise the gate again, so a polling reader always sees at least one full open poll interval between windows. Reader wait is then bounded by `W + 2 x poll` (W = window), independent of the publish rate. Cost: back-to-back publishes within one poll interval are delayed by at most one interval. Tests: 20 back-to-back publishes with 8 readers; assert no read waits more than `W_measured + 2 x rename_retry_wait_ms` (derived from settings, no literals) and the gate was observed open between windows.
- **Not changed:** rollback-journal mode. WAL rejected: it changes the on-disk file set (`-wal/-shm`, breaks "meta.sqlite only" copy/restore and G3 tests), still one writer at a time and the same unfair busy handler.
- Writer-vs-writer (3+ pollers on the OS lock) is not changed; measured only (BACKLOG if a test shows it).

### 1.4 Decision rule after measurement (no silent loosening)
S0 measures today's code with the new harness and also **readers only, no publisher** (shows how much of any wait is reader-vs-reader). After S1 (gate), re-measure. If tier T2 (§2.2) reader p95 > 2 s or max > 5 s, or publish > 10 s: stop and report numbers to the PM. Pre-agreed levers in order: (1) in-process pin mutex (removes same-process lottery); (2) Design B. PM decides; nothing is loosened by the worker.

## 2. Targets and measurement
### 2.1 User-acceptance targets (binding, from PM)
- **Reader wait** (time to enter `store.reader()`, includes gate polling and meta lock wait): **p95 <= 2 s, worst case <= 5 s**, 8 readers, normal PC load.
- **Publish** (no user waiting): one upper limit **`publish_wait_sec` = 10 s** for the lock/meta window and, in tests, for the whole `publish` call on the small test payload (20 items). Below the 30 s `commit_lock_wait_sec`, so a publisher gets its own clear message (`MSG-KNW-56`) before the writer-vs-writer wait could end. Reasoning in §2.4: expected 0.5-2 s, so 10 s keeps 5x margin and still catches real trouble.
- **"Normal PC load" defined:** the owner-type desktop: standard user, ordinary antivirus on, **no artificial CPU or fsync load**, no other lane running on the test PC, machine idle apart from the test (psutil CPU sample before and after each run must be <= 30 %, else the run is marked invalid and repeated; threshold is a named setting `idle_cpu_max_pct`). Dev PC and the private Windows CI runner are both reported separately.

### 2.2 Exact test load per tier (standard user, temp folders, no sockets via `g3_netguard`, no admin tools)
Payload: 3 files, 20 items per generation. Readers are real processes (`subprocess`, same pattern as `TestKernelLockR1`) plus a same-process thread case. A read = `with store.reader(): read manifest + all files`, then pause. Reader wait is logged per read.
| Tier | Readers | Publisher | Extra load | Counts as |
|---|---|---|---|---|
| T1 Everyday | 8, pause 500 ms (about 16 reads/s, harsher than 8 people typing questions) | 20 publishes, 1 s apart, plus 2 `rollback`, 2 `activate` | none | **user target** (5 runs) |
| T2 Busy readers (G3's tight loop) | 8, pause 1 ms | 10 publishes back to back, 1 `rollback`, 1 `activate` | none | **user target** (20 runs, 20/20 as G3) |
| T3 Heavy | as T2 | as T2 | 4 CPU busy-loop + 4 fsync-writer child processes (plain `python -c`, as G3 proof) | **report only**, own limit: same numbers as the user target (reader p95 <= 2 s, max <= 5 s, publish <= 10 s); a miss is reported with numbers and the PM decides. Not gate-blocking. |
Measured per tier: reader wait p50/p95/max over all reads of all runs (nearest-rank p95), publish wall time p50/max, gate window W (raise to commit), reads count, zero mixed-generation views (`_generation_view`), `verify_audit_chain()` true, `verify_generation` true. Evidence: `PROJECT_HQ/WORK_ORDERS/G9-SB-FAIRNESS.md` + junit/JSON, with the G3 "before" values (publish 17.33 s, reader 9.59 s, from the brief; `G3-EVIDENCE.md` §6 records 10.3 s worst and 1.81 s) beside the new ones, on/off comparison via the test-only `StoreSettings.writer_priority`.

### 2.3 Why the deterministic tests carry the red/green proof
Starvation is probabilistic, so timing tests alone cannot prove the gate. Deterministic: (1) writer parked in the gate window (`txn_hook`); 8 reader threads attempting `_pin` stay out until it drops; (2) 8 readers parked **before** `BEGIN IMMEDIATE` (new `pin_hook`); writer txn completes without waiting for them to loop again; (3) gate released on `SimulatedKill` and on a killed child; (4) cooldown leaves an open interval; (5) with `writer_priority` off, (1)(2) go red.

### 2.4 How the design reaches the targets: reasoning and expected numbers
Assumption (to be confirmed in S0 by timing one pin on the test PC): one meta write transaction **t = 10-20 ms** on SSD NTFS (journal + db fsync); N = 8 readers; poll p = `rename_retry_wait_ms` = 200 ms.
- **Writer window W** (gate raised -> commit): drain of pins already past the probe, at most 2N transactions (N pins + N unpins) = 160-320 ms, plus at most one busy backoff step (<= 100 ms), plus its own txn with the audit append (about 2t = 40 ms): **W expected 0.3-0.5 s, bounded about 0.6 s**, independent of reader speed (today: unbounded; G3 measured 10.3 s).
- **Publish wall (T2):** staging 0.1-0.2 s + W + cooldown <= 0.2 s = **expected 0.5-1 s, worst about 2 s** vs limit 10 s: **reached with 5x or more margin.** T3 (t 3-10x slower): expected 2-5 s, still inside 10 s.
- **Reader wait, writer's part:** a read that starts in a window waits <= W + 2p (cooldown guarantee) = **<= about 1 s**.
- **Reader wait, reader-vs-reader part (not changed by A):** 8 tight-loop readers each want about 2t of every 2t + 5 ms, demand about 6 x capacity, so the meta lock is saturated; a reader's turn comes about every 8t = 0.1-0.2 s, but losers sleep up to 100 ms per retry, so the **tail is heavy**: expected p95 0.4-0.8 s, max 1-3 s (estimates, not measured).
- **Result in T2:** reader **p95 expected 0.5-1 s vs target 2 s (about 2x margin), max expected 2-4 s vs target 5 s (margin thin, 1.2-2.5x).** T1 (lock load about 0.5): p95 < 0.3 s, max < 1.2 s: comfortable. T3: reader p95 likely 1.5-4 s, max 4-9 s: **I expect T3 to miss the user numbers** because the slowed fsync inflates the reader-vs-reader lottery; reported, PM decides.
- **What I cannot promise:** reader max <= 5 s in T2 and the T3 numbers. The gate fixes the publisher and the writer's effect on readers; it does not fix reader-vs-reader. §1.4 gives the trigger and the next lever (in-process mutex, then Design B, which removes reader write transactions altogether). Numbers above are reasoning, not measurements of the new design; S0 and S1 supply the real ones.

## 3. Settings (OWN-10; `config.schema.yaml` + `default.yaml`; each key: type, default, range, admin_label, description, help, recommended, screen `Knowledge > Versions`, group `knowledge`, tier Advanced; **added in the single G9 kit step, §4.3**)
| Key | Default | Range | Admin wording |
|---|---|---|---|
| `knowledge.reader_wait_sec` (new, int) | **5** (recommended 5) | 1-600 | label "Longest wait to open the knowledge (seconds)"; "How long a question waits while a save is going through before it gives up and shows a message. Lower than 5 gives up too early on a busy PC; higher only delays the message." |
| `knowledge.publish_wait_sec` (new, int) | **10** (recommended 10) | 1-600; runtime uses `min(publish_wait_sec, commit_lock_wait_sec)` | label "Longest wait for a save to go through (seconds)"; "How long a save waits for people reading the knowledge before it stops and keeps the current version. Keep it below 'Wait for another save'." |
| `knowledge.writer_priority` (new, enum) | `on` | `allowed: [on]`, **locked read-only**, no switch in POC | label "Saves go first"; "A save is let through ahead of new questions so it is not held up for long. Shown for information; it cannot be turned off." (same locked-enum pattern as `model.local_isolation`) |
| `knowledge.commit_lock_wait_sec` (existing, 30) | unchanged | 1-600 | writer-vs-writer wait; keeps `MSG-KNW-39` |
| `knowledge.rename_retry_wait_ms` (existing, 200) | unchanged | 50-5000 | its help text gains "and between checks of the save gate" (same kit step) |
- `StoreSettings` gets `reader_wait_sec: int | None = None`, `publish_wait_sec: int | None = None`, `writer_priority: bool = False` (dataclass defaults = old behaviour; `from_config` fills them from config, priority `True`). The G3 tests build `StoreSettings` without them, so they keep exact old behaviour and the old `MSG-KNW-39` paths (no G3 test edit).
- Proof parameters (not admin-facing, no literals in code or tests) go in `config/g1_config.yaml` (not a kit file) section `g9_store_fairness`: `reader_p95_sec: 2`, `reader_max_sec: 5`, `publish_max_sec: 10`, tier definitions of §2.2, `repeat_runs_t1: 5`, `repeat_runs_t2: 20`, `repeat_runs_t3: 20`, `idle_cpu_max_pct: 30`, `background_cpu_procs: 4`, `background_fsync_procs: 4`. A test asserts the config defaults of `reader_wait_sec` and `publish_wait_sec` equal `reader_max_sec` / `publish_max_sec`, so settings and targets cannot drift apart.

## 4. (b) CLEAR TIMEOUT MESSAGES
### 4.1 Routing (Q2 ruling)
`MSG-KNW-39` ("The knowledge store is busy right now. Please try again in a moment.") **stays** on every existing sqlite-busy and commit-lock path (G3 tests `:561`, `:1045`, `:1073`, `:1114` untouched). New ids only for the new gate timeouts: reader waits `reader_wait_sec` at the gate -> `MSG-KNW-57`; writer's meta txn waits `publish_wait_sec` (gate on) -> `MSG-KNW-56`. A reader that loses the plain sqlite lottery after `reader_wait_sec` still gets 39 (plain English, accepted). Fixed text only; `_store_boundary` unchanged.
### 4.2 Audit
Writer timeout: `knowledge_writer_timeout` (`KNW-FAIR-01`, details `waited_sec`, `action`), written after the gate and commit lock are released. Reader timeout: counted in memory and flushed as one `knowledge_reader_timeout` (`KNW-FAIR-02`, `count`, `max_wait_sec`) at the next successful store write or pin. **Named limit (accepted, Q7):** a kill before the flush loses the count. Ids match `MSG-AUD-01/02` patterns.
### 4.3 One kit step for all of G9 (top PM D)
This WO edits **no** kit file. It supplies the entries below to a single **"G9 kit step"** that also carries the other G9 plans' ids and settings (for example `WO-G9-S1N` `MSG-MOD-11..13` and its model settings; PM aligns that plan, which today lists its own kit edit). That step: back up `config/{config.schema.yaml,default.yaml,strings.en.yaml}` to `_backup_before_G9/`, edit once, `build_v64_bundle.py --check` only, restamp once. S-B tests that read strings/settings run after that step (S-B build starts after it).
Proposed exact English (ids 56-61 are free in `strings.en.yaml`; last used is 55):
- `MSG-KNW-56`: "This update was not saved because it waited {seconds} seconds for people reading the knowledge and the store stayed busy. Your current version is unchanged. Try again in a minute; if it keeps happening, ask your admin to raise 'Longest wait for a save to go through'."
- `MSG-KNW-57`: "The knowledge could not be opened because a save was taking too long to finish. Nothing was changed. Try your question again in a moment."
- `MSG-KNW-58`: "The knowledge is being restored by an administrator. Try again in a few minutes."
- `MSG-KNW-59`: "The restore was not done because {reason}. Your current version is unchanged."
- `MSG-KNW-60`: "The saved knowledge is older than the app's record of it, so it was not used. Ask your administrator to restore the newest copy, or to confirm a restored copy in Knowledge > Versions."
- `MSG-KNW-61`: "The restored copy was accepted by {admin_id}. It is now in use and the change is in the audit log."
`{seconds}` is the configured wait. Vault failure on a write reuses `MSG-ACC-04`.

## 5. (c) LEGITIMATE RESTORE vs ROLLBACK ATTACK
### 5.1 G5 check (Q4, read-only)
`git ls-tree` / `git grep` on `g5-build` (`autorag/engine`, incl. `knowledge_refresh.py`, `refresh_scheduler.py`, `refresh_contract.py`): **no backup or restore code exists** (zero hits for backup/restore); `PUB-MIG-009` (Alembic migration restore) is not built there. So there is nothing to reuse; S-B adds **only the acceptance step**. Copying a backup folder back stays an admin file action outside the app (`OD-06` company backup folder); a G5/G10 backup helper is a BACKLOG link. If G5 merges a helper before S-B starts, the builder reuses it and drops nothing here.
### 5.2 Three anchors, so a combined rollback is noticed (top PM C)
`meta.sqlite` holds generations, active pointer and the audit chain, so an older copy is internally consistent. Continuity record, written after each writing commit (before the commit lock is released; a crash leaves the record **behind** the store, the safe direction):
1. **Ledger** `meta.ledger.jsonl` (new module `engine/store_ledger.py`, copy-pattern of `auth_store._append_ledger/_check_rollback`; `auth_store.py` unchanged): hash-chained, fsync; `store_epoch`, `max_gen` (highest number ever recorded), `active_gen`, `audit_count`, `kind` (`publish|rollback|activate|restore_accepted|resync`), `admin_id` (`system` for builds), `timestamp`.
2. **Database** counters: `store_epoch` in `store_info` (bumped in every writing txn, created lazily, schema stays version 1).
3. **Vault anchor:** one secret `knowledge_store_anchor` in the OS vault (same getter/setter seam as `auth_session.load_signing_key`; `keyring` is already pinned, MIT/PSF): `{store_epoch, max_gen, audit_count, ledger_head_sha256}`, written after the ledger append.
| Event | Ledger | DB | Vault | Result |
|---|---|---|---|---|
| old `meta.sqlite` copied back | ahead | old | ahead | STALE |
| old DB **and** old ledger copied back together | old | old | **ahead** | STALE (the new part) |
| all three rolled back (whole-PC image or profile restore) | old | old | old | **not detectable** - named limit; needs an off-box witness (BACKLOG, G10 company backup) |
| new profile / vault wiped, store non-empty | - | - | missing | cannot prove: audited `knowledge_anchor_missing` (`KNW-RESTORE-03`), anchor re-initialised from the store; named limit |
| ledger deleted, vault present | missing | - | ahead or equal | vault decides (STALE if older); else audited `knowledge_ledger_missing`, ledger re-seeded |
| crash between commit and ledger/vault write | behind | ahead | behind | not STALE; `recover()` appends `resync`, audited |
| vault unreadable | - | - | error | **writers refuse** (`MSG-ACC-04`, fail closed, no bypass); readers continue and the audit notes `knowledge_continuity_unverified` once per start (named limit) |
**STALE** = meta lower than the ledger or the vault in `store_epoch`, `max_gen` or `audit_count`. Checked in `__init__`, `recover()` and before every writer action. STALE: **readers refuse** with `MSG-KNW-60` (Q3, fail closed, same as the access ledger, `G9-SEC-CONTRACT.md:16`), writers refuse `MSG-KNW-60`; one audit record `knowledge_store_stale` (`KNW-RESTORE-01`) goes to the ledger file (the rolled-back chain is not trusted).
### 5.3 What makes a restore legitimate
`accept_restored_copy(admin_id, reason)`: (1) store is STALE (or the admin names an older active generation, see below); (2) a **named admin**: store takes `admin_id` plus an injected `admin_check(admin_id) -> bool` (default **refuses**, fail closed; real wiring to `AuthStore` roles is a named **G8 item**, `BACKLOG: G8-KNW-RESTORE-ADMIN-WIRING`; tested with a fake and the refusing default, Q5); (3) the restored copy verifies: every generation folder against the restored meta manifests, `verify_audit_chain()` true, schema version current; (4) a **signed ledger entry**: stdlib `hmac` SHA-256 with the vault signing key (`load_signing_key` pattern, fail closed `MSG-ACC-04`), holding `admin_id`, `reason`, old record (epoch, max_gen, audit_count), new baseline, `older_by`. Then: baseline reset to the restored meta, `store_epoch` bumped **above** the old record (so a later copy of the pre-restore state is STALE again), ledger and **vault anchor** rewritten, `_next_gen_id` uses `max(recorded, ledger.max_gen, on disk)` (numbers never reused), audit `knowledge_restore_accepted` (`KNW-RESTORE-02`), result `MSG-KNW-61`.
**Not confusable with an attack:** an attack or mistaken copy gives the same STALE state but no signed entry from a named admin, so it stays refused and logged; clearing is itself an append-only, signed, audited fact (who, why, how far back). Remaining hole: same Windows user with vault access forges an entry (outside the POC threat model, `single_pc`, `OWN-19`), plus the two named limits in the table; all three go in the manual and BACKLOG.
**Inside the live store** (older generation, no file copy): `rollback` and `activate` already audit (`KNW-ROLLBACK-01`, `KNW-ROLLFWD-01`) and the epoch only rises, so never STALE. Change: optional named `admin_id` is recorded in the audit event and ledger; startup fallback keeps `system`.
### 5.4 What readers see during a restore
Acceptance runs under the commit lock and the gate; pins in flight finish on their generation. A marker `restore_state=running` in `store_info` (set and cleared in the same txns; a crash leaves it and `recover()` re-verifies) makes new readers get `MSG-KNW-58`. Before acceptance (STALE) they get `MSG-KNW-60`. After commit they read the restored state. No reader ever sees a mixed generation (pin rules unchanged; `_generation_view` in the tests).

## 6. Tests first (new `test_g9_sb_fairness.py`, `test_g9_sb_timeouts.py`, `test_g9_sb_restore.py`; `test_g3_store.py` and its evidence untouched)
Order: **S0** harness + baseline on unchanged code (no product edit; also readers-only run and one-pin timing t); write all tests; run; show **red for the right reason**; implement; show green; mutation run for each protection (remove it, test must go red). Gates after S0, S1 (gate + settings), S2 (messages + audit, after the G9 kit step), S3 (ledger + vault + acceptance). Each ends with the §1.4 check where relevant.
| Test | Red before because | Protection removed |
|---|---|---|
| `fairness::test_gate_blocks_new_pins_until_writer_commits` (8 threads) | no gate | gate / probe |
| `fairness::test_writer_txn_does_not_wait_for_relooping_readers` (`pin_hook`) | no hook/gate | probe in `_pin` |
| `fairness::test_gate_released_after_simulated_kill_and_after_killed_child_process` | no gate | `finally` / OS release |
| `fairness::test_hung_publisher_gives_readers_msg_57_not_a_hang` (`txn_hook` sleeps) | no 57 | reader bound |
| `fairness::test_unpin_never_waits_at_gate_no_deadlock` | new | ungated unpin |
| `fairness::test_cooldown_leaves_an_open_interval_and_bounds_reader_wait` (20 back-to-back publishes, 8 readers) | readers can starve | cooldown |
| `fairness::test_maintenance_gc_does_not_raise_the_gate` | new | scope of gate |
| `fairness::test_T1_everyday`, `::test_T2_busy_readers_20_of_20` (user targets 2 s p95 / 5 s max / publish 10 s) | baseline report | `writer_priority` off (comparison, not pass/fail) |
| `fairness::test_T3_heavy_report_only` (writes numbers, fails nothing) | - | - |
| `fairness::test_invalid_run_when_cpu_not_idle` | new | idle check |
| `fairness::test_settings_defaults_match_targets_and_ranges_and_locked_enum` | keys absent (after kit step) | - |
| `timeouts::test_ids_56_61_exist_with_the_exact_text_of_section_4_3` | absent | kit step |
| `timeouts::test_writer_gate_timeout_is_msg_56_and_audited_after_release`, `::test_reader_gate_timeout_is_msg_57`, `::test_reader_timeouts_counted_flushed_once` | absent | routing |
| `timeouts::test_old_settings_objects_keep_msg_39_everywhere` (G3 behaviour pinned) | guard | routing |
| `restore::test_old_meta_copy_is_stale_msg_60_for_readers_and_writers` | no ledger | `_check_continuity` |
| `restore::test_old_db_and_old_ledger_together_are_stale_via_vault_anchor` | no vault | anchor check |
| `restore::test_all_three_rolled_back_is_the_documented_undetected_limit` (asserts the limit text) | - | - |
| `restore::test_anchor_missing_audited_and_reseeded`, `::test_ledger_missing_audited`, `::test_vault_unreadable_writers_refuse_readers_continue` | none | - |
| `restore::test_unsigned_edited_or_chain_broken_entry_does_not_clear_stale` | none | hmac / chain |
| `restore::test_named_admin_acceptance_signed_audited_vault_updated_gen_numbers_not_reused` | none | acceptance |
| `restore::test_default_admin_check_refuses`, `::test_fake_admin_check_accepts_only_admins` (Q5) | none | `admin_check` |
| `restore::test_failed_verify_refused_msg_59`, `::test_pre_restore_copy_stale_again_after_acceptance` | none | verify / epoch bump |
| `restore::test_readers_during_restore_get_msg_58_never_mixed` | none | marker |
| `restore::test_crash_between_commit_and_ledger_resyncs_not_stale` | none | resync |
| `restore::test_rollback_activate_record_admin_id`, `::test_g3_store_opens_and_gets_epoch_lazily` | none | - |
Must stay green unchanged: whole `test_g3_store.py` (130 tests, incl. `TestLayoutConstantsBlock`: new constants go inside the marked block; `test_the_audit_chain_is_the_existing_audit_store_not_a_second_one`: ledger code lives in `store_ledger.py`), `test_literal_scan`, `test_core_purity`, `test_check_kit`, `test_manifest`, `test_g9_*`. Run by GPT Luna / agy Hydrogen (reviewers do not run); full suite on the private Windows CI runner. Never `build_golden.py`, `run_core_harness.py`, or non-`--check` bundle build. Inline helper scripts, if any: project Python `-B`, `timeout 60`, nothing left in the background.

## 7. Risks
| Risk | Mitigation |
|---|---|
| Reader max-wait target (5 s) missed in T2 because reader-vs-reader contention is unchanged | §1.4 trigger, numbers to PM, levers: in-process mutex, then Design B |
| Gate cooldown delays back-to-back publishes by up to one poll interval | accepted; publish has no user waiting; limit 10 s |
| Gate probe adds syscalls per read | measured (S0 vs S1) and reported |
| POSIX `flock` has no byte ranges | second file `meta.gate.lock`; Windows is the product target |
| False STALE after an innocent crash | records written after commit (behind, never ahead); `resync` test; message names the fix |
| Vault down blocks all saves | fail closed on purpose; `MSG-ACC-04`; readers keep working |
| Statistical tests flaky on CI | targets sit above expected values; deterministic tests carry the red/green; T2 repeated 20 times; invalid-load runs retried |
| Reader-timeout audit lost on kill | named limit (Q7) |
| S1N plan edits the kit separately | PM aligns both into the one G9 kit step (§4.3) |

## 8. Rollback
Revert the S-B commits on `g9-build`. `StoreSettings` defaults are the old behaviour, so removing the config values reverts behaviour without code change. `store_epoch`, `meta.ledger.jsonl`, the vault secret and `restore_state` are additive and schema stays version 1, so a G3-only build opens an S-B store (it ignores them = pre-S-B behaviour). Kit: restore the three files from `_backup_before_G9/` (the G9 kit step's own rollback).

## 9. Files touched
- New: `autorag/engine/store_ledger.py`; `autorag/tests/test_g9_sb_{fairness,timeouts,restore}.py`; `autorag/testsupport/g9_sb_load.py`; `PROJECT_HQ/WORK_ORDERS/G9-SB-FAIRNESS.md`; manual/glossary entries in `G9-MANUAL-DRAFT.md` (save gate, restore, "older than the app's record", named limits).
- Change: `autorag/engine/knowledge_store.py` (gate, cooldown, `_pin` probe + `pin_hook`, `StoreSettings` fields, 56/57 routing, `_check_continuity`, `accept_restored_copy`, `admin_id` on rollback/activate, `_next_gen_id`, reader-timeout counter); `config/g1_config.yaml` (`g9_store_fairness`).
- Kit: none in this WO; entries supplied to the **single G9 kit step** (§3, §4.3).
- HQ: `07_DECISIONS_LOG.md` (`D-G9-SB`), `BACKLOG.md` (`G8-KNW-RESTORE-ADMIN-WIRING`; off-box witness for all-three rollback; same-user vault forgery; writer-vs-writer fairness if measured; G5/G10 backup helper).
- Not touched: `test_g3_store.py`, `auth_store.py`, `audit.py`, model/egress code.

## 10. Reuse-first (`REUSE_MAP.md` + code)
| Need | Reused | New glue |
|---|---|---|
| OS lock, death release | `_os_lock/_os_unlock`, R-S3-1 | second byte/file |
| Fair ordering | Downey turnstile (pattern only) | gate, probe, cooldown |
| Ledger + rollback check | `auth_store.py` pattern | `store_ledger.py` |
| Signing, vault | stdlib `hmac`, `auth_session.load_signing_key`, `keyring` (pinned) | HMAC entry, anchor secret |
| Audit chain | `AuditStore.append_event` in the same txn | 6 audit kinds, rule ids |
| Backup/restore copy, migrations | **none exists on `g5-build`**; Alembic stays G5 | acceptance only |
| Timing, load | G7 harness named in the stamp, G3 `_reader_loop`, `TestKernelLockR1` subprocess pattern | `g9_sb_load.py` |
None of the six must-be-written components; glue only; no new dependency; offline.

## 11. Size tier and review
**Big / risky, Tier-F** (store integrity, audit, restore/tamper, gate exit). `OWN-20`: plan -> Tier-F review by a non-Claude family -> PM stamp `WO-G9-SB-STAMP.md` + commit -> team card -> worker. `OWN-23` reuse scout (Luna/Sonnet/Hydrogen) before build, suggestions only. Builder and result challenger from different families.

## 12. Open questions for the PM (remaining)
1. Vault unreadable: writers refuse, readers continue (proposed). OK, or readers refuse too?
2. "All three rolled back" and "new profile/vault wiped" are named limits (§5.2). Acceptable for the POC?
3. T3 numbers are report-only with the user numbers as the stated limit; I expect a miss (§2.4). Confirm that a miss only goes to you and does not block the S-B exit.
4. Design B contingency (§1.4) needs a PM go and a kit contract change for `KNW-PIN-002..005`; confirm that trigger and order of levers.
