# WO-G9-SB1 plan: knowledge-store waiting times and fair access (split of S-B; restore moves to S-B2)

Base: `g9-build` (G3 store, read via `git show HEAD:autorag/engine/knowledge_store.py`). Replaces `WO-G9-SB-plan-v1/v2` (kept). Plan only; no product code, no runs. Tier-F (store integrity, locking, gate exit). Standard user (`OWN-19`), offline, `OWN-10`, no new dependency. Sub-item of `WO-G9-SEC` S-B (starts after G4+G5+G6 merged). Needs its own PM approval + stamp (`OWN-20`) before any worker edits.
Inputs: PM/top-PM direction (split, root cause first, Option C vs turnstile, one deadline, measured acceptance); reviews `g9-sb-v2-neon.md`, `g9-sb-v2-sol.md` (all blockers accepted; mapped in §9).

## 0. Verdict
**Option C (one pin per process + generation, in-memory counter, held until the generation is superseded) reaches the targets on paper (§4), removes the cause instead of managing it, and needs no new lock code. By the PM rule the turnstile goes.** C is additive to the meta format (`reader_pins` rows, columns, `KNW-PIN-002..005` vectors unchanged). It is switched by a new `StoreSettings` field that defaults to today's behaviour, so every existing G3 test still runs unchanged; the same G3 invariants are re-run with C enabled (§7.2). The claim is on paper until measured: acceptance is measured (§5), and a miss stops the work and goes to the PM (no loosening, no automatic fallback to the turnstile).

## 1. Root cause (code facts, `knowledge_store.py` at HEAD)
- A read = `reader()` -> `_pin` (`BEGIN IMMEDIATE` + INSERT, a **write** on `meta.sqlite`) ... `_unpin` (DELETE, a second write). 8 tight-loop readers are 8 competing writers, two transactions per read.
- SQLite's busy handler (`sqlite3.connect(timeout=)`) is a retry lottery with backoff sleeps up to ~100 ms, not a queue. The publisher's `BEGIN IMMEDIATE` (`_txn`) plays the same lottery: no ordering, no bound (G3 saw 10.3 s).
- Reading the pin is only needed so `gc` never deletes a generation folder that someone is reading and so a crashed reader's pin can be cleaned. Neither needs a write **per read**.
- Facts about the POC: one app process on one PC; question handlers are threads of that process; a refresh task is a second process (a publisher). So steady-state reads are thread reads of the active generation.

## 2. Option C in detail
**What:** module-level registry `{(resolved meta path, gen_id): Entry(session, count, state)}` guarded by one `threading.Lock` + `Condition`. Held only for in-memory steps, **never across SQLite or file I/O**. First reader of a generation in a process runs today's pin transaction (`_pin(wanted=gen)`: committed-state check kept); later readers only `count += 1`. A reader never touches the write lock in steady state: per read, one plain `SELECT active_generation` (shared read, brief) + dictionary lookup. Entry states: `pinning` (one thread doing the INSERT; others wait on the condition, bounded by their own deadline) -> `held` (row exists).
**Release:** on reader exit `count -= 1`. An entry with `count == 0` whose generation is **not the active one** is detached from the registry under the lock, then its row is deleted **outside** the lock and off the reader's wait path (after the body, in `__exit__`). The entry of the active generation stays held at `count == 0` (this is what removes the per-read writes). `atexit` releases all held entries best effort. A superseded idle entry is also released by the next reader exit, `gc`, publish or rollback commit in that process (all call `_release_superseded()`).
**Safety invariant (the proof sketch the tests check):** a generation being read always has a pin row. Count-up requires the entry to be in the map; detach requires `count == 0`; both happen under the same lock, so they exclude each other. A stale "is it superseded?" answer only costs one extra re-pin (answer was "superseded" but it is active again) or leaves one extra idle pin until the next release trigger (safe direction).
Answers asked for:
1. **Process crash.** The row carries this process's `pid`, `create_time`, `boot_time` (today's `_own_record`), so `_clear_stale_pins` in `gc`/`recover` clears it exactly as today (`KNW-PIN-002..005`, `TestStaleMarkers`, `TestPinLivenessR2` unchanged). Difference: a crash leaves at most one row per generation the process touched, not one per read. A thread crash is covered by `finally` in `reader()`; a failed unpin keeps today's behaviour (audited `KNW-PIN-02`, row stays) and is added to a retry list tried at the next release trigger (new, small).
2. **Last-out / next-in race.** There is no wait for a releasing entry: the last-out detaches the entry under the lock, then unpins outside it; a next-in that arrives after the detach finds no entry and creates a **new entry with its own session and INSERT** (the old row is deleted concurrently; both rows may exist for a moment, which is safe: `reader_pins.session_id` is the primary key, rows for one generation may repeat). A next-in that arrives before the detach found the entry still in the map and counted up, so `count > 0` and nothing is detached. No reader ever uses a generation without a row.
3. **GC waiting on a held pin.** `gc` never waits: it keeps every pinned generation (`keep |= _pinned_generations()`), and re-checks the pin inside its mark transaction (unchanged `TestGcRaceF2F10`). Cost: an idle process that has not read since a publish keeps its old generation's folder on disk until its next release trigger or exit: at most one extra generation per live process (named limit; `versions_to_keep` otherwise unaffected). Tests: `gc` skips a held pin and deletes the generation after release.
4. **8 separate processes (G3 tests).** Each process holds its own pin per generation, so the cross-process path is today's path, done once per generation per process instead of once per read. In the G3 shape (8 reader processes, 1 thread each) readers stop writing per read too: each process does 1 pin + 1 unpin per **generation change**. Per publish the write traffic is at most 8 pins + 8 unpins + the publisher's own transaction, a finite burst that cannot saturate the lock (today: continuous, unbounded).
5. **Thread safety of the counter.** All counter and state changes are under the single registry lock; `Condition.wait` always carries the remaining deadline; no lock is held while calling SQLite, the file system, `time.sleep` or a hook. Different `KnowledgeStore` objects on one root share the registry (key is the resolved meta path), so G3's many `new_store()` calls behave like one process. Fork/`multiprocessing` children get an empty registry (pid check at entry; the store is not used across fork). Async callers: critical sections are microseconds.
**Correctness of the active pointer:** every open re-reads the active generation (no cached "current"), so a reader opened after a commit always gets the new generation; a reader pinned earlier keeps its generation for all its files (`Reader.read_file` already resolves through its own `gen_id`, never the active pointer). This is what the step-5 hold test proves (§7.1).

## 3. Turnstile compared (v2 plus every Neon/Sol fix)
What the fixed turnstile would need: a **shared** gate probe (Windows `LockFileEx` via new ctypes code, POSIX `flock LOCK_SH`) with the writer taking the exclusive lock in a bounded loop (Neon 1); cross-process cooldown stored in the lock file or `store_info`, strictly longer than poll plus timer jitter (Neon 5); **real admission**, not only an open interval (a reader paused after its probe, alternating publishers across processes) (Sol 1); one monotonic deadline across gate + SQLite (Neon 6, Sol 2); drop the in-process mutex lever (Neon 7, Sol 8).
| | Option C | Fixed turnstile |
|---|---|---|
| Removes the cause (2 writes per read) | **yes** (0 per read in steady state) | no (still 2 per read; manages the queue) |
| Reader-vs-reader lottery | gone (bursts only at generation change) | unchanged; tail 1-3 s at 8 tight-loop readers by v2's own estimate |
| Reader wait guarantee | no formula needed; measured | gate window + polls: Sol 1 says it is not a bound either |
| New lock/OS code | none (stdlib `threading`) | shared `LockFileEx` ctypes, second lock byte/file, cooldown record |
| Crash / hang | OS-free: rows cleaned by existing C3 logic | gate drops on death, hung publisher needs reader-side cap |
| Meta format, `KNW-PIN` vectors | unchanged | unchanged |
| Blast radius | one registry + `reader()`/`_pin`/`_unpin` | gate in every writer, probe in `_pin`, cooldown, G3 `_txn` |
| Misses | helps nothing for N readers that each re-pin explicit **older** generations (`reader_for`, rare, history views) | helps only the publisher |
Rule applied: C reaches the targets on paper, so C is the plan; the turnstile and Design B (shared lock per generation) are dropped. If C is measured to miss, the worker stops and the PM decides (B or a re-plan).

## 4. Targets, reasoning, expected numbers (on paper; not measured)
Targets (binding): reader wait (time to enter `reader()`; a refusal counts as a failure, never as a fast success) **p95 <= 2 s, worst <= 5 s** with 8 readers + a publisher at normal load. Publish (no user waiting): **<= 10 s** (`publish_wait_sec`, below `commit_lock_wait_sec` 30 s). Normal load: standard user, ordinary antivirus on, **no artificial CPU or fsync load**, no other lane on the PC, idle desktop (PM to confirm this as "normal", §10). Heavy tier (4 CPU + 4 fsync procs): report-only with the same numbers as reference lines; a corruption, mixed-generation or crash-safety failure blocks in every tier.
Assumption (confirmed in S0 by timing one pin): one meta write transaction **t = 10-20 ms** (SSD NTFS, journal + db fsync). N = 8.
| Shape / tier | Writes by readers per publish cycle | Reader wait expected | Publish expected |
|---|---|---|---|
| **P1 (POC shape): 8 threads in one process, publisher in another**, T2 tight loop | 1 pin (+1 unpin after the body) per generation change | steady reads: `SELECT` + counter, < 5 ms; first read after a switch: one pin txn + lottery vs at most the publisher, **0.05-0.3 s**; p95 < 10 ms; worst expected **< 0.5 s** | contends with <= 2 txns per cycle: **0.3-0.8 s** whole call, worst < 1.5 s |
| **P2 (G3 shape): 8 reader processes** | 8 pins + 8 unpins per change (finite burst) | p95 < 20 ms (only the first read per process per change is slow: ~8 of several hundred reads per cycle at 1 ms pause); worst = burst queue 8t + backoff tails: **0.3-1.5 s** | queue of <= 17 txns: **0.4-1.2 s**, worst < 2.5 s |
| T1 everyday (pause 500 ms, publish every 1 s) | as above; about half the reads are first-after-switch in P2 | p95 **0.2-0.6 s**, worst < 1.5 s | 0.4-1 s |
| T3 heavy (t 3-10x slower) | same traffic | P1 worst 0.5-2 s; P2 worst 1-5 s (a miss is possible at the edge, reported) | 1-4 s, inside 10 s |
Why this reaches the targets: the only things left that can wait are (1) a finite burst of at most 17 write transactions per publish, which cannot keep the lock busy (the old traffic never stopped), and (2) one SELECT that waits only while the publisher is inside its commit (ms). Nothing scales with the reader's loop speed.
**What I cannot promise:** a hard worst-case number. A burst of 17 contenders under SQLite's unfair retry could in principle push one reader to its sleep-backoff tail (about 17 x 100 ms = 1.7 s at 100 ms steps), and the heavy tier may reach the 5 s line at the edge (P2, T3). That is why acceptance is measured (§5) and why no formula is used as a bound. Prototype `G9-SB1-PROTO` (§8) checks the shape of these numbers before anything is built.

## 5. Acceptance: measured, one deadline per operation, no formula is a bound
**One overall monotonic deadline per operation** (Sol 2, Neon 6):
- **Reader open** (`reader()` / `reader_for()`): `deadline = monotonic() + reader_wait_sec` taken at entry. The active-pointer SELECT, the wait on another thread's `pinning` entry, and the pin transaction each get `remaining = deadline - monotonic()` as their SQLite `timeout` / `Condition.wait`; no new wait starts with `remaining <= 0`. Expiry -> `MSG-KNW-57`. The deadline bounds **waiting for locks**; it does not claim to bound disk I/O (a hung disk is not a store wait; measured worst is reported).
- **Publish / activate / rollback** (held mode): `deadline = monotonic() + min(publish_wait_sec, commit_lock_wait_sec - 1)` taken at call entry; commit-lock polling, the SQLite meta-transaction wait and the post-lock steps share it. It covers **waiting**, not staging or build time (`max_build_hours` keeps that). Expiry -> `MSG-KNW-56`. In test the whole call on the small payload must also finish within `publish_max_sec`.
- Maintenance (`gc`, `recover`) and every old-mode path keep `commit_lock_wait_sec` and `MSG-KNW-39` (Q2: G3 tests and evidence untouched).
**Tiers and exact load** (standard user, temp folders, `g3_netguard`, no admin tools; payload 3 files, 20 items per generation; each run >= `run_sec` = 30 s):
| Tier | Readers | Publisher (separate process) | Extra load | Counts as |
|---|---|---|---|---|
| T1 everyday | 8, pause 500 ms | 20 publishes 1 s apart + 2 rollback + 2 activate | none | **blocking** |
| T2 busy readers | 8, pause 1 ms | back to back for the run + 1 rollback + 1 activate | none | **blocking** |
| T3 heavy | as T2 | as T2 | 4 CPU busy-loop + 4 fsync-writer child procs | **report only** (integrity failures still block) |
Each of T1, T2, T3 is run in **both shapes**: P1 (8 threads, 1 reader process) and P2 (8 reader processes). Repeats: T1 5 runs, T2 20 runs, T3 20 runs (named settings).
**Pass rule (T1, T2, both shapes):** **every single run** has p95 <= 2 s and worst <= 5 s, **and** the pooled values too (no dilution, Sol 6); publish <= 10 s in every run; zero failures/timeouts (a refusal is a failure, counted at its full waited time); zero mixed-generation views; `verify_audit_chain()` and `verify_generation` true. The stop trigger applies to T1 and T2.
**Measurement hygiene:** barrier start (all workers wait for one wall-clock start); per-reader completed and attempted reads reported; a reader below `min_reads_per_reader` (named) counts as starved = failure; outstanding reads drained after the stop flag; sampling: `psutil.cpu_percent(interval=1.0)` before launch and after all children exit, plus one controller sample per second during the run; a run is **invalid** (kept in the report, not dropped) if the mean exceeds `idle_cpu_max_pct` (30) or 3 consecutive samples exceed `idle_burst_pct` (60); at most `max_invalid_retries` (3) per run, then the tier fails with "host busy". Dev PC and the private Windows CI runner reported separately. Child readers run `g3_netguard`.
**Evidence:** `PROJECT_HQ/WORK_ORDERS/G9-SB1-MEASURED.md` + JSON/junit: per run and pooled p50/p95/worst, publish p50/worst, pin transaction counts (C should show ~1 per generation per process), failures, invalid runs, plus the G3 "before" values from the brief (publish 17.33 s, reader 9.59 s, measured worst values, **not limits**) beside the new ones. Proof parameters live in `autorag/config/g1_config.yaml` section `g9_store_fairness` (not a kit file): `reader_p95_sec: 2`, `reader_max_sec: 5`, `publish_max_sec: 10`, `run_sec`, repeats, `min_reads_per_reader`, `idle_cpu_max_pct`, `idle_burst_pct`, `max_invalid_retries`, background proc counts, `deadline_slack_sec` (test tolerance on the deadline checks). No literals in code or tests.
**Stop rule:** any blocking tier miss -> the worker stops and reports numbers (with the S0 baseline and the pin counts); PM decides. **S0 early exit:** if the baseline of today's code already passes T1+T2 (both shapes) with a wide margin, the PM decides whether to build anything at all; the publisher-only G3 issue then needs the measured publish numbers first.

## 6. Settings and messages (OWN-10; added in the **single G9 kit step**; this WO edits no kit file)
| Key | Default | Range | Admin wording |
|---|---|---|---|
| `knowledge.reader_wait_sec` (new int) | **5**, recommended 5 | 1-600 | "Longest wait to open the knowledge (seconds)": how long a question waits for a save in progress before it stops with a message. |
| `knowledge.publish_wait_sec` (new int) | **10**, recommended 10 | 1-600 | "Longest wait for a save to go through (seconds)": how long a save waits before it stops and keeps the current version. Must be less than "Wait for another save". |
| `knowledge.reader_pin_mode` (new enum) | `"held"` | `allowed: ["held"]`, `locked: true` (read-only on the page, same `locked: true` mechanism as the existing locked keys; value quoted so YAML does not read it as a boolean) | "How questions pin a version": shown for information, cannot be changed in the POC. |
| `knowledge.commit_lock_wait_sec` (existing 30) | unchanged | 1-600 | writer-vs-writer and maintenance wait; keeps `MSG-KNW-39` |
- `ConfigService` has `locked` but no cross-field rule. Strictly-less-than is enforced at `StoreSettings.from_config`: the runtime uses `min(publish_wait_sec, commit_lock_wait_sec - 1)` and writes one audit line `knowledge_setting_clamped` when it clamps; help text says "must be less than". (Open question 3: or the kit step adds a validator.)
- `StoreSettings` gains `reader_wait_sec: int | None = None`, `publish_wait_sec: int | None = None`, `pin_mode: str = "per_read"` (dataclass defaults = today). `from_config` fills them from config (`held`). G3 tests build `StoreSettings` without them: no behaviour change.
- **Messages (new ids only for the new timeouts; 56 and 57 are free, last used is 55):**
  - `MSG-KNW-56`: "This update was not saved because the knowledge store stayed busy for {seconds} seconds. Your current version is unchanged. Try again in a minute; if it keeps happening, ask your admin."
  - `MSG-KNW-57`: "The knowledge could not be opened in time because the store was busy. Nothing was changed. Try your question again in a moment."
  - `{seconds}` is the configured wait. `MSG-KNW-39` stays on existing paths.
- **Audit:** writer expiry `knowledge_writer_timeout` (`KNW-FAIR-01`: `waited_sec`, `action`), written after the locks are released. Reader expiry cannot write while the store is busy: counted in memory, flushed as one `knowledge_reader_timeout` (`KNW-FAIR-02`: `count`, `max_wait_sec`) at the next successful store write or pin. **Named limit (accepted):** a kill before the flush loses the count.
- Sequence (Neon 11): S0 (harness + baseline, no product code) -> **G9 kit step lands** -> S1. `from_config` reads the new keys only after they exist, so `test_settings_come_from_the_config_schema_not_from_code` never goes red.

## 7. Tests first
Order: S0 harness first (no product change) -> write every test -> run -> show **red for the right reason** -> implement -> green -> mutation run per protection (remove it, the test must go red). Runs are done by GPT Luna / agy Hydrogen (reviewers do not run); full suite on the private Windows CI runner; never `build_golden.py`, `run_core_harness.py`, non-`--check` bundle build. Inline helper scripts: project Python `-B`, `timeout 60`, nothing in the background.
### 7.1 New tests (`test_g9_sb1_pins.py`, `test_g9_sb1_deadlines.py`, `test_g9_sb1_measure.py`)
| Test | Red before because | Mutation (protection removed) |
|---|---|---|
| `pins::test_many_reads_one_generation_cost_one_pin_transaction` (counter `pin_txn_count`) | every read pins | held entry |
| `pins::test_8_threads_one_generation_one_pin_row`, `::test_8_reader_processes_one_row_each` | one row per read | registry / process scope |
| `pins::test_generation_change_pins_new_and_releases_old_after_the_body` | n/a | release path |
| `pins::test_last_out_next_in_race` (hook between detach and unpin; next-in creates a new entry; row exists for every reader at every moment) | no registry | detach-under-lock |
| `pins::test_count_up_and_detach_exclude_each_other` (stress 8 threads, random exits, gen flips) | no registry | single lock |
| `pins::test_pinning_waiters_follow_the_one_pinner_and_retry_if_it_fails` | no registry | condition |
| `pins::test_process_kill_leaves_one_row_and_gc_recover_clear_it` (real child process killed; `KNW-PIN-002`) | one row per read | - |
| `pins::test_gc_skips_a_held_pin_never_waits_and_deletes_after_release`, `::test_idle_process_pin_keeps_one_old_generation_only` | n/a | keep set |
| `pins::test_failed_unpin_is_audited_and_retried_at_the_next_release_trigger` | new | retry list |
| `pins::test_stale_active_answer_costs_a_repin_never_a_missing_pin` | new | safe direction |
| `pins::test_registry_shared_by_two_store_objects_and_not_inherited_after_fork` | new | key / pid check |
| **`pins::test_step5_hold_after_commit_readers_see_one_complete_generation`** (G3 kill point 5 made a **hold**: `kill_hook` blocks the publisher after the meta commit, lock still held; 8 reader threads and 8 reader processes loop through `_generation_view`): (a) every view has exactly one marker and all hashes match; (b) every reader opened **after** the commit reports `gen_id == 2` and marker `two` (a cached pin never serves an older active generation); (c) a reader opened **before** the publish keeps gen 1 for all files during and after the hold; run in per-read and held mode | no stale-cache check | **(1)** `Reader.read_file` mutated to resolve through the active pointer per file -> must go red (mixed view); **(2)** publish steps mutated so meta commits **before** the folder rename -> must go red (active = 2 with a missing/incomplete folder) |
| `pins::test_holds_at_steps_3_and_4_readers_only_ever_see_generation_1` (no `v002` readable, none visible as active) | n/a | step order |
| `deadlines::test_reader_open_refuses_with_msg_57_inside_one_deadline` (holder keeps `BEGIN IMMEDIATE`; 8 threads incl. waiters on one pinner; elapsed <= `reader_wait_sec + deadline_slack_sec` for **every** thread) | two stacked waits | single deadline |
| `deadlines::test_publish_deadline_covers_commit_lock_wait_and_meta_wait_msg_56` (lock held by another process, then DB held) | stacked waits | single deadline |
| `deadlines::test_old_mode_keeps_msg_39_and_commit_lock_wait` (G3 behaviour pinned) | guard | routing |
| `deadlines::test_writer_timeout_audited_after_release`, `::test_reader_timeouts_counted_flushed_once_and_never_hide_the_refusal` | no events | audit |
| `deadlines::test_settings_defaults_ranges_locked_enum_and_clamp` (5, 10, 1-600, locked "held", clamp audit; defaults equal `reader_max_sec` / `publish_max_sec`) | keys absent (after kit step) | - |
| `deadlines::test_refusal_is_a_failure_in_the_measurement_not_a_fast_success` | new | harness |
| `measure::test_T1_both_shapes`, `::test_T2_both_shapes` (blocking, per-run + pooled, §5), `::test_T3_report_only_integrity_blocking` | baseline report | - |
| `measure::test_invalid_runs_are_kept_retry_capped_and_fail_with_host_busy`, `::test_starved_reader_fails_min_reads` | new | harness |
### 7.2 G3 invariants re-run with C enabled (Sol 8)
`test_g9_sb1_g3_held.py` imports the G3 test classes and re-runs them as subclasses whose `settings` have `pin_mode="held"` and the S-B waits: `TestSettingsAndLayout`, `TestKillPointsKNWATOM001` (all six kill points, readers running), `TestNumbering`, `TestOrphans`, `TestStaleMarkers`, `TestPinsAndGC`, `TestRollbackKNWRB001`, `TestTamper`, `TestAuditChain`, `TestGcRaceF2F10`, `TestSqliteBusyRefusal`, `TestAuditSameTransactionF3`, `TestKernelLockR1`, `TestPinLivenessR2`, `TestOwnerBoundaryStoreR9`. Explicit, listed exceptions with held-mode equivalents (the tests assert zero pin rows after a reader on the **active** generation exits, which C deliberately keeps): `test_pin_is_taken_in_one_transaction_that_reads_active_and_released_on_close`, `test_pin_is_released_even_if_the_reader_body_raises`, the two `reader_pins` counts in the refused-unpin tests. Equivalent held-mode assertions: a pin row exists while held; it is gone after the generation is superseded and a reader exits, or after `atexit`/`release_all()`. The unchanged `test_g3_store.py` also still runs as is (old mode default).
Must stay green: all of `test_g3_store.py` (130 tests, including `TestLayoutConstantsBlock`), `test_literal_scan`, `test_core_purity`, `test_check_kit`, `test_manifest`, `test_g9_*`.

## 8. Prototype (throwaway, outside every repo, NOT run)
`C:\Users\lenovo\Desktop\G9-SB1-PROTO\proto_pins.py` (stdlib + optional `psutil`; syntax-checked with `ast.parse` only). Simulates `meta.sqlite` (`active_generation`, `reader_pins`), a publisher process (file write + fsync + `BEGIN IMMEDIATE` update, every 0.5 s), and 8 readers as threads (P1) or processes (P2), mode `per_read` (today) or `held` (the §2 registry), one reader deadline (`--wait 5`). Prints per run: reads, failures, p50, p95, worst, min reads per reader, total pin transactions, publish median/worst, and the two target lines. Below-normal priority in every process; hard cap: runs refused if they pass 290 s, a watchdog `os._exit` at 290 s, per-run seconds capped at 120; temp folder removed at the end; nothing left behind. **Waits for a test slot** (suggested: `python -B proto_pins.py --compare --shape threads --seconds 30`, then `--shape processes`, then `--pause-ms 500` for T1). Its numbers are indicative only (no integrity checks, no step hold); they only tell the PM whether to expect the §4 shape. It is not evidence for the gate.

## 9. Review fixes mapped
| Finding | Where |
|---|---|
| Neon 1, 5; Sol 1 (gate probe, cooldown, admission) | §3: not needed with C; listed as what the turnstile would have required |
| Neon 6; Sol 2 (one deadline) | §5 |
| Neon 7; Sol 8 (in-process mutex lever; enabled-path coverage) | lever dropped; §7.2 |
| Neon 11 (kit step before S1) | §6 sequence |
| Neon 13, 14 (path, YAML bool, locked precedent) | `autorag/config/g1_config.yaml`; quoted `"held"`; `locked: true` is the real precedent (e.g. `schema.yaml:145`) |
| Neon 15; Sol 6 (idle sampling, retries, per-run pass, starvation, drain) | §5 hygiene |
| Sol 7 (settings contradictions) | §6: strictly-less clamp + audit; no poll interval any more |
| Neon 2, 3, 4, 8, 9, 10, 12; Sol 3, 4, 5 (vault key per store, reader continuity check, post-commit vault write, ledger append locking, restore marker/gate, reseed rule, fallback epoch, epoch-aware baselines, multi-resource crash protocol, entry path, quiesce) | **S-B2** (§11); none of it is in S-B1 |
| Neon 16 (`MSG-ACC-04` wording) | S-B2 |

## 10. Risks, rollback, files, reuse, tier
| Risk | Mitigation |
|---|---|
| A held pin hides a generation change | every open re-reads the active pointer; step-5 hold test + two mutations |
| Idle process keeps one old generation on disk | named limit; release triggers; tested |
| Unfair SQLite retry still hits a 17-contender burst | measured; stop rule; prototype first |
| `pin_mode="held"` changes pin-row expectations | explicit G3 exception list with held equivalents (§7.2) |
| Kit step slips | S1 waits for it (sequence) |
| Statistical tests flaky | pass rule is per run + pooled with margin; deterministic tests carry red/green; invalid runs retried and kept |
- **Rollback:** revert S-B1 commits; `pin_mode` default is the old behaviour, so removing the setting reverts without code change; no meta/schema change; rows written by C are ordinary `reader_pins` rows a G3 build clears. Kit: the G9 kit step's own backup in `_backup_before_G9/`.
- **Files:** new `autorag/tests/test_g9_sb1_{pins,deadlines,measure,g3_held}.py`, `autorag/testsupport/g9_sb1_load.py`, `G9-SB1-MEASURED.md`, manual/glossary lines in `G9-MANUAL-DRAFT.md`; change `autorag/engine/knowledge_store.py` (registry, `_release_superseded`, deadlines, `StoreSettings` fields, 56/57 routing, `pin_txn_count`), `autorag/config/g1_config.yaml`; HQ `07_DECISIONS_LOG.md` (`D-G9-SB1`), `BACKLOG.md` (idle-pin limit, reader-timeout audit limit). **Not touched:** `test_g3_store.py`, `audit.py`, `auth_store.py`, kit files (the single G9 kit step carries `MSG-KNW-56/57` + 3 keys).
- **Reuse (`REUSE_MAP.md`):** stdlib `threading` / `sqlite3`; existing `_pin/_unpin/_clear_stale_pins/_own_record` (C3 logic); `TestKernelLockR1` subprocess pattern and G3 `_reader_loop` / `_generation_view`; G7 timing harness named in the stamp. No must-be-written component; glue only; no dependency.
- **Tier:** Big / risky, Tier-F. `OWN-20`: Tier-F plan review by a non-Claude family -> PM stamp `WO-G9-SB1-STAMP.md` -> team card -> worker; `OWN-23` reuse scout (nothing new expected). Builder and result challenger from different families.

## 11. S-B2 (later, listed only): restore + continuity
Needs: per-store vault anchor with the **store id in the key name**, injected in tests (real vault never touched by `test_g3_store.py`; production fails closed); epoch-aware baselines (counters compared within an epoch; generation allocation high-water mark kept apart); reader continuity check on open with a bounded cost; defined multi-resource commit protocol (DB, ledger, vault) with truthful post-commit messages (`MSG-KNW-55` vs vault errors); ledger append only under the commit lock; restore marker as separate visible transactions, gate only around the short meta transactions, entry path from STALE startup, store quiesced during the file copy; verify only `committed` generations; non-empty store with lost vault anchor requires admin acceptance; recover fallback bumps the epoch; `admin_check` injection + G8 wiring item; ids `MSG-KNW-58..61` (text from v2 to be re-confirmed) in the same single G9 kit step. G5 has no store backup/restore code (checked read-only on `g5-build`).

## 12. Open questions for the PM
1. Is "idle desktop, antivirus on, no artificial load" accepted as "normal PC load" for the blocking tiers?
2. Reader open in held mode: both shapes P1 (8 threads) and P2 (8 processes) are blocking. P2 is not the POC shape; keep it blocking?
3. `publish_wait_sec < commit_lock_wait_sec`: clamp + audit in code (proposed), or add a validator to the kit step?
4. If C misses a blocking tier: stop and report (proposed). Confirm there is no automatic fallback to the turnstile or Design B.
5. Run slot for the prototype (about 3 x 35 s) and for S0.
