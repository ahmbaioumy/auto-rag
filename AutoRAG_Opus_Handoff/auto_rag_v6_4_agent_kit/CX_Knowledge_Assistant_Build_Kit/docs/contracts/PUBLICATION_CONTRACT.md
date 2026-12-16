# Publication, Refresh & Operations Contract (`B3`, `M5`, `M11`)

**Status:** Frozen pre-G1 design contract (WO-K2, Fix Round 2).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `sqlite3` FTS5, `lancedb 0.42.1`, `APScheduler 3.11.3`, `Alembic`, `D-REUSE-03`, `D-REUSE-05`; §2 must-write #4)
- `docs/KNOWLEDGE_LAYER_SPEC.md` (`ALLOWED` — §3 on-disk layout per knowledge version, K8 admin-owned edits)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — P3 scheduled per-source refresh, P4 rollout stages, Q26b atomic refresh & freshness)
- `docs/PRD.md` (`ALLOWED` — future benchmark goal figures at line 790)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — B3, M5, M11)
- `docs/contracts/FIXTURES.md` (`ALLOWED` — canonical synthetic fixtures `F1`, `F2`, `F3`)
- `AutoRAG_Knowledge_Layer_Refresh_Research.md` (`ALLOWED` — refresh lifecycle & numerical gate proposals)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `refresh.*`, `knowledge.versions_to_keep`, `backup.*` keys)

---

## 0. Config Key Map (`OWN-10` Admin-UI Settings) — Normative

Per `OWNER_DECISIONS.md` `OWN-10`, zero operational values may be hard-coded; every key below is exposed on the in-app Settings page with current value, default, recommended value, plain hover help, and validated safe range (locked safety floors are shown read-only with explanation).

| Config Key | Status | Admin Label | Plain Description (Hover Help) | Type | Default | Recommended | Safe Range | Settings-Page Group |
|---|---|---|---|---|---|---|---|---|
| `knowledge.versions_to_keep` | Existing (`config/config.schema.yaml:1157`) | Past versions to keep | Number of committed knowledge versions retained on disk for one-click rollback. | `int` | `10` | `10` | `[2, 60]` | Knowledge > Versions |
| `refresh.mode` | Existing (`config/config.schema.yaml:1444`) | Refresh trigger mode | How knowledge refreshes start (`scheduled` per source is mandatory default per P3). | `enum` | `scheduled` | `scheduled` | `[scheduled, manual, freshness_triggered]` | Refresh |
| `refresh.daily_time` | Existing (`config/config.schema.yaml:1458`) | Fallback daily refresh time | Start time (24-hour clock) used by any source without its own schedule. | `time` | `"02:00"` | `"02:00"` | `"00:00"`–`"23:59"` | Refresh |
| `refresh.sql_schedule` | Existing (`config/config.schema.yaml:1468`) | Default SQL refresh schedule | Cron-like expression or `daily_time` applied to SQL sources unless overridden. | `string` | `daily_time` | `daily_time` | Valid cron or `daily_time` | Refresh > Sources |
| `refresh.sql_max_age_hours` | Existing (`config/config.schema.yaml:1478`) | Max SQL data age before answers are blocked (hours) | How old this source's data may be. Within this age, if a refresh fails, answers still show and are marked out of date. After this age, answers from the source are blocked until a successful refresh. | `int` | `24` | `24` | `[1, 8760]` | Refresh > Sources |
| `refresh.sql_retries` | Existing (`config/config.schema.yaml:1491`) | SQL refresh retries | Number of automatic retries after a failed SQL source refresh. | `int` | `3` | `3` | `[0, 10]` | Refresh > Sources |
| `refresh.sql_retry_delay_min` | Existing (`config/config.schema.yaml:1504`) | SQL retry wait (minutes) | Minutes to wait between consecutive SQL source retry attempts. | `int` | `15` | `15` | `[1, 240]` | Refresh > Sources |
| `refresh.sql_stale_behavior` | Existing (`config/config.schema.yaml:1517`) | Stale SQL safety policy | Within `max_age` keeps the last verified version labelled stale; past `max_age` (or age unknown) blocks all answers from the source until a successful refresh (`OD-05`); `"latest"` is always refused. | `enum` | `fail_closed` | `fail_closed` | Read-only (locked safety floor: P3 stale refusal) | Refresh > Sources |
| `refresh.documents_schedule` | Existing (`config/config.schema.yaml:1530`) | Default document refresh schedule | Cron-like expression or `daily_time` applied to document folders unless overridden. | `string` | `daily_time` | `daily_time` | Valid cron or `daily_time` | Refresh > Sources |
| `refresh.documents_max_age_hours` | Existing (`config/config.schema.yaml:1540`) | Max document data age before answers are blocked (hours) | How old this source's data may be. Within this age, if a refresh fails, answers still show and are marked out of date. After this age, answers from the source are blocked until a successful refresh. | `int` | `24` | `24` | `[1, 8760]` | Refresh > Sources |
| `refresh.documents_retries` | Existing (`config/config.schema.yaml:1553`) | Document refresh retries | Number of automatic retries after a failed document refresh. | `int` | `3` | `3` | `[0, 10]` | Refresh > Sources |
| `refresh.documents_retry_delay_min` | Existing (`config/config.schema.yaml:1566`) | Document retry wait (minutes) | Minutes to wait between consecutive document refresh retry attempts. | `int` | `15` | `15` | `[1, 240]` | Refresh > Sources |
| `refresh.documents_stale_behavior` | Existing (`config/config.schema.yaml:1579`) | Stale document safety policy | Within `max_age` keeps the last verified index labelled stale; past `max_age` (or age unknown) blocks all answers from the source until a successful refresh (`OD-05`); `"latest"` is always refused. | `enum` | `fail_closed` | `fail_closed` | Read-only (locked safety floor: P3 stale refusal) | Refresh > Sources |
| `refresh.per_source_overrides` | Existing (`config/config.schema.yaml:1592`) | Per-source refresh overrides | Custom schedule, max age, retries, and retry delay for individual named sources. | `list[source_refresh]` | `[]` | `[]` | Valid `source_refresh` list (`fail_closed` only) | Refresh > Sources > Advanced |
| `refresh.retry_count` | Existing (`config/config.schema.yaml:1602`) | Fallback retry count | Default retry count for any source without a source-type or per-source setting. | `int` | `3` | `3` | `[0, 10]` | Refresh |
| `refresh.retry_wait_min` | Existing (`config/config.schema.yaml:1615`) | Fallback retry wait (minutes) | Default minutes between retries for sources without a more specific setting. | `int` | `15` | `15` | `[1, 240]` | Refresh |
| `refresh.incremental` | Existing (`config/config.schema.yaml:1628`) | Incremental cursor loading | Reads only new or changed rows since the last committed checkpoint cursor. | `bool` | `true` | `true` | `[false, true]` | Refresh |
| `backup.folder` | Existing (`config/config.schema.yaml:2889`) | Backup destination folder | Folder where coordinated database, generation, and ledger backups are written (`OD-06`). | `path` | `"backups"` | `"backups"` | Writable local or approved off-box path | Settings > Backup |
| `backup.daily_time` | Existing (`config/config.schema.yaml:2899`) | Daily backup time | Time of day (24-hour clock) to capture an automated coordinated backup. | `time` | `"03:30"` | `"03:30"` | `"00:00"`–`"23:59"` | Settings > Backup |
| `backup.keep_count` | Existing (`config/config.schema.yaml:2909`) | Backups kept | Number of historical backup bundles retained before oldest bundles are rotated out. | `int` | `14` | `14` | `[1, 365]` | Settings > Backup |
| `refresh.lease_ttl_sec` | Existing (`config/config.schema.yaml:1658`) | Refresh worker lease timeout (sec) | Seconds without a worker heartbeat before a stalled refresh lock is reclaimed. | `int` | `300` | `300` | `[60, 3600]` | Refresh > Advanced |
| `refresh.heartbeat_interval_sec` | Existing (`config/config.schema.yaml:1671`) | Worker heartbeat interval (sec) | Seconds between worker lease heartbeats during an active refresh run. | `int` | `30` | `30` | `[10, 300]`; must be <= `refresh.lease_ttl_sec` / 3 (cross-key rule: the settings page rejects a larger value) | Refresh > Advanced |
| `refresh.host_mode` | Existing (`config/config.schema.yaml:1684`) | Refresh host | Where scheduled refreshes run (`OWN-11`, `OWN-15`): `"Catch up on wake"` (`catch_up_on_wake`, default for `single_pc`) refreshes while signed in/awake and catches up missed runs; `"Always-on host"` (`always_on_host`, recommended when `app.deployment_mode` is shared PC) runs on schedule on the shared PC. | `enum` | `catch_up_on_wake` | `catch_up_on_wake` (`single_pc`) / `always_on_host` (shared PC) | `[catch_up_on_wake, always_on_host]` | Refresh |

---

## 1. Staged Generations, Global Commit Mutex & Reader Pinning (`B3`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #4 (**Transactional Staged Refresh & Atomic Generation Promotion**).

1. **Aligned Directory Naming & Phasing (`D-REUSE-03`):**
   - Uncommitted staging directory: `knowledge/<company>/staging/<run_id>/` (holds only the refreshing source's validated delta artifacts).
   - Committed generation directory: `knowledge/<company>/v<NNN>/` (zero-padded monotonic integer `NNN`, e.g., `v001`, `v002`), containing complete versioned semantic files (`semantic_model.yaml`, `ext/*.yaml`, `verified_queries.yaml`, `rules.md`, `glossary.yaml`), `registry.sqlite` (rows keyed by `source_id`), `index/fts5_<source_id>.sqlite` (one SQLite FTS5 file per source), `index/lancedb/` (G6-gated per `D-REUSE-03`), `build_report.json`, and `manifest.json` (SHA-256 of every file).
   - SQLite FTS5 is active from G1; `lancedb 0.42.1` vector generation stays disabled until G6 entry checks pass.
2. **Global Commit Mutex, Rebase & Exact Fsync Order (`B3`, `M5`):**
   - Multiple sources may extract/stage deltas concurrently into distinct `staging/<run_id>/` folders, **never** writing directly to `v<NNN>/`.
   - Promotion acquires **one global commit mutex** (`meta.commit.lock` OS file lock + `BEGIN IMMEDIATE` transaction on `meta.sqlite`). *(Design trade-off: holding the commit mutex during `v<NNN>` assembly serializes concurrent promotions, keeping heavy extraction/embedding outside the mutex; acceptable for POC and departmental refresh cadences.)*
     1. Read current `active_generation` (`G_curr`) inside the mutex and allocate monotonic `NNN = G_curr + 1`. **G3 refinement (section 1A):** the number is never reused after a rollback; `G_curr + 1` is only the starting point.
     2. **Rebase Merge Rule (`N-3`):** Assemble `v<NNN>/` as `rebase(v<G_curr> + staging/<run_id>/ delta)`:
        - Hard-link (copy when linking fails) the `index/fts5_<source_id>.sqlite` file of every unrefreshed source from `v<G_curr>` unchanged and replace only the refreshed source's file; copy `registry.sqlite` and, in one SQLite transaction, delete the refreshed source's rows and insert the validated delta rows (all other sources' rows stay unchanged).
        - **Cross-source registry edges:** Re-validate every cross-source join edge touching `source_id` against `v<G_curr>`'s latest schema/columns; if any cross-source conflict or drift is detected, **abort commit, discard `v<NNN>/`, and trigger re-extraction** against `v<G_curr>`.
        - **Carry-forward watermarks:** Copy all unrefreshed sources' `generation_watermarks` rows from `G_curr` verbatim into `NNN` alongside `source_id`'s newly committed watermark.
     3. Validate deterministic checks and write `v<NNN>/manifest.json`.
     4. **Windows-safe durability order (final challenge #1c; no POSIX directory `fsync`, which raises `PermissionError` on Windows):** write each file under a temporary name, flush it and call `os.fsync()` on the open file handle (Windows `FlushFileBuffers`), then `os.replace()` it to its final name; SQLite files use `PRAGMA synchronous=FULL` and a closed, checkpointed WAL; write `v<NNN>/manifest.json` last the same way. The atomic `meta.sqlite` commit below is the only commit point. At startup an **orphan sweep** deletes any `v<NNN>/` folder, temporary file or `staging/` folder that has no committed `generations` row.
     5. **Single Durable Commit Transaction (`meta.sqlite`):** Inside one atomic SQLite `COMMIT`, update: (a) `generations` (`NNN`, `manifest_sha256`, `committed_at`), (b) `active_generation = NNN`, (c) `generation_watermarks` (carried-forward rows for unrefreshed sources + updated row for `source_id`), (d) `refresh_checkpoints` (`source_id`, `last_cursor`, `source_watermark`, `complete_snapshot`, `updated_at` — advancing incremental cursor atomically with the watermark per `refresh.incremental`), and (e) `refresh_runs.status = 'succeeded'`. Storing all five in `meta.sqlite` eliminates cross-DB crash windows between publication, cursor advancement, and watermark updates.
3. **Atomic Generation Selection, Reader Pinning & GC:**
   - Every query/export acquires its target generation inside a single `meta.sqlite` transaction that reads `active_generation` AND inserts `(gen_id, session_id, pid, pinned_at)` into `reader_pins`.
   - Garbage collection runs under the `meta.sqlite` lock and removes `v<NNN>/` directories older than `knowledge.versions_to_keep` (`10`) **only** when `SELECT COUNT(*) FROM reader_pins WHERE gen_id = NNN` equals `0`.

---

## 1A. G3 Knowledge Store: Build/Rollback Part, Commit Order & Stale Detection (WO-G3-KNOW S0) — Normative

**G3 / G5 split (decision D1 of WO-G3-KNOW, amended A2 and C6):** G3 builds and proves the knowledge store for a single local builder: atomic publish, crash recovery, one-call rollback, pin-aware cleanup, orphan deletion, watermark carry-forward and the schema version check. Refresh from live sources, partial-failure handling, concurrent refresh, access-revocation behaviour and the `max_age` blocking messages (`PUB-PART-006`, `PUB-CONC-016`, `PUB-REV-012`, `PUB-STALE-*`, `MSG-PUB-*`) stay in G5. Two items move from G3 to G5 with the reason "WO-G3-KNOW A2": the **rebase and merge rule of section 1 item 2 step 2** (it needs concurrent refresh, `PUB-CONC-016`) and **migration machinery** (`Alembic`, the pre-migration backup and atomic restore of section 2 item 2, `PUB-MIG-009`), because G3 creates schema version 1 only and has nothing to migrate. G3 keeps a `schema_version` of 1 stamped in `meta.sqlite` and a refusal with `MSG-KNW-07` for an unknown or newer version (`KNW-VER-001`). `Alembic` stays the G5 choice (`REUSE_MAP.md`). G3 stores the generation number, `committed_at` and the per-source watermark fields that G5 needs, so G5 adds behaviour and not schema.

**G3 commit order (normative; one injected kill after each numbered step, `KNW-ATOM-001`):**
1. Take `meta.commit.lock` by exclusive create (`os.open` with `O_CREAT | O_EXCL`); its content is the process id, the process create time and the boot time. Wait at most `knowledge.commit_lock_wait_sec`.
2. Write every generation file into `staging/<run_id>/` (temporary name, flush, `os.fsync`, `os.replace` per file).
3. Write `staging/<run_id>/manifest.json` (SHA-256 of every file) last, fsync it, and fsync the directory where Windows allows (best effort, recorded).
4. Rename `staging/<run_id>/` to `v<NNN>/` with `os.replace`, retrying on `PermissionError` up to `knowledge.rename_retry_count` times with `knowledge.rename_retry_wait_ms` between tries; every SQLite handle inside staging is closed first.
5. One `BEGIN IMMEDIATE` transaction in `meta.sqlite`: insert the `generations` row (`manifest_sha256`, `committed_at`), carry the watermarks forward, set `active_generation`, append the audit event, commit.
6. Release the lock.

**Generation numbering (refines section 1 item 2 step 1):** inside the lock, `NNN` is one more than the highest number ever recorded in `generations`, including deleted and rolled-back rows, and one more than the highest `v<NNN>` folder on disk. A number recorded in `generations` is never reused. An orphan folder deleted at startup was never recorded, so its number may be reallocated only if it is above every recorded number. Example (`KNW-ROLLFWD-001`): v001 and v002 built, rollback to v001, the next build is v003; v002 stays intact as a roll-forward target until cleanup.

**Stale lock and stale reader pin (`B2`/`C3` of the plan; standard-user calls only):** the lock file and every `reader_pins` row store the process id, the process create time (`psutil.Process(pid).create_time()`) and the boot time (`psutil.boot_time()`). A marker is stale when the boot time differs by more than `knowledge.process_time_tolerance_sec`, or the process id is not running, or the process id is running with a create time that differs by more than the tolerance (a reused process id). Differences inside the tolerance are not stale (`KNW-PIN-005`). Vectors `KNW-PIN-002` (dead process), `KNW-PIN-003` (reused process id) and `KNW-PIN-004` (boot time mismatch) each cover the lock and a reader pin. **Takeover of a stale lock is atomic:** rename the lock file with `os.replace` to a unique name `meta.commit.lock.stale-<uuid>`, re-read it and re-check staleness, then create the new lock by exclusive create. A starter that loses the race waits (`KNW-LOCK-002`).

**Orphans (section 2 item 1):** a `v<NNN>/` folder that has no row in `generations` is **deleted** at startup, and the deletion is recorded in the audit chain with its number and file count. There is no quarantine. Staging folders are deleted. The active generation's manifest is re-verified at startup and the generation is refused if the hash does not verify (`KNW-ORPH-001`).

**Pins and rollback:** a reader pins a generation in one `BEGIN IMMEDIATE` transaction that also reads `active_generation`. Rollback flips `active_generation` in its own `BEGIN IMMEDIATE` transaction to the newest older generation whose manifest verifies; corrupt generations are skipped and listed; if none verifies, the rollback is refused with `MSG-KNW-06` and the active generation is unchanged. Cleanup keeps `knowledge.versions_to_keep` generations and never deletes the active generation, the rollback target or a pinned generation (`KNW-GC-001`); after a rollback, a generation still pinned by a reader is kept until the pin is released and that reader keeps getting its own answers (`KNW-GC-002`). Rollback is `KNW-RB-001`; watermark carry-forward is `KNW-WM-001`. The G3 vectors are defined in `SEMANTIC_CONTRACT.md` section 10.7.

---

## 2. Crash Recovery, Migrations & Non-Rollbackable Revocation State (`B3`) — Normative

1. **Startup Crash & Orphan Recovery:**
   - Clear dead `reader_pins` (non-existent PID or prior OS boot ID).
   - Scan `knowledge/<company>/staging/`: delete any directory whose `run_id` is not an active unexpired lease.
   - Scan `knowledge/<company>/v*/`: any `v<NNN>/` directory absent from committed `generations` (e.g., crash after directory assembly but before `meta.sqlite` commit) is deleted as an **orphan generation** (G3: deleted and recorded, section 1A); `active_generation` remains untouched.
2. **Pre-Migration Backup & `Alembic` Migrations:**
   - *G3 note:* this item moves to G5 (reason: WO-G3-KNOW A2). G3 stamps schema version 1 and refuses an unknown or newer version (`KNW-VER-001`).
   - `Alembic` manages schema upgrades for `meta.sqlite`, `auth_acl.sqlite`, and `audit.sqlite`.
   - Before any migration runs, a verified pre-migration copy of the SQLite file is created and `fsync`ed. Migrations are forward-only; if any migration step fails, the engine **restores the pre-migration backup copy atomically** so the previous schema and generation remain operational.
   - FTS5 and LanceDB (when G6-enabled) indexes rebuild per generation whenever `knowledge.format_version` or the embedding contract changes (`Q24`).
3. **Revocation State Outside Rollback (`B3`, `M6`):**
   - `auth_acl.sqlite` and the separately maintained append-only `revocation_ledger.jsonl` reside **outside** `knowledge/<company>/v<NNN>/`.
   - Rolling back `active_generation` from `v005` to `v004` never decrements `acl_epoch` and never resurrects any revoked/disabled/deleted principal.

---

## 3. Refresh Job Lifecycle (`M5`, `P3`) — Normative

1. **Dual Scheduler Host & Durable Tables (`D-REUSE-05`, `N-3`):**
   - `meta.sqlite` is the **sole durable source of truth** persisting `refresh_jobs`, `refresh_runs`, and `refresh_checkpoints (source_id, last_cursor, source_watermark, complete_snapshot, updated_at)`. In-app `APScheduler 3.11.3` uses an in-memory job store synchronized from `refresh_jobs` at startup and on config save (zero duplicate pickled job state).
   - **Refresh host mode (`refresh.host_mode`, owner decision `OWN-11`, 2026-12-14; replaces `OD-03`):** both modes exist as an admin setting. **Default `catch_up_on_wake`:** refresh runs while the user is signed in or the PC is awake (in-app `APScheduler`; per-user `schtasks` only as a convenience launcher); a run missed while the PC was off or asleep is detected at start/wake (`PUB-WAKE-004`), marks the source as past its maximum age (answers from it are blocked, `OD-05`) when past its max age and enqueues one coalesced catch-up run; the main screen always shows the data age (`MSG-PUB-04`). A locked screen or sleeping PC never fails silently: when DPAPI/the vault is unavailable in a headless run, that run ends `refresh_failed: vault_locked` with `MSG-PUB-02`, publishes nothing, and the catch-up runs after sign-in. **Option `always_on_host`:** a dedicated always-on computer with a service account runs schedules on time; the settings page explains it with hover help and the Enable Scheduled Refresh wizard checks the prerequisites. Windows feasibility proof at G0, repeated at G5: `PUB-FEAS-023`.
2. **Configuration Precedence & Persisted Policy:**
   - For every source, resolved policy follows exact precedence:
     1. `refresh.per_source_overrides` entry matching `source_id`
     2. Source-type defaults (`refresh.sql_schedule`, `refresh.sql_max_age_hours`, `refresh.sql_retries`, `refresh.sql_retry_delay_min`, `refresh.sql_stale_behavior` OR `refresh.documents_schedule`, `refresh.documents_max_age_hours`, `refresh.documents_retries`, `refresh.documents_retry_delay_min`, `refresh.documents_stale_behavior`)
     3. Global fallbacks (`refresh.daily_time`, `refresh.retry_count`, `refresh.retry_wait_min`)
   - Resolved `(schedule, max_age_hours, retries, retry_delay_min, stale_behavior='fail_closed')` are persisted on `refresh_jobs`.
3. **Per-Source Lock, Heartbeat Lease, Cancellation & Catch-Up:**
   - **Per-Source Lock & Lease:** Only one `running` row per `source_id` is allowed (`UNIQUE` partial index on `refresh_runs(source_id) WHERE status = 'running'`). Active workers update `lease_expires_at = now + refresh.lease_ttl_sec` (`300s`) every `refresh.heartbeat_interval_sec` (`30s`).
   - **Stale-Run Reclaim:** If `now > lease_expires_at` (worker crash/SIGKILL), the scheduler atomically marks the stale run `failed (lease_expired)`, deletes `staging/<run_id>/`, and frees the lock for retry.
   - **Cancellation:** Cooperative cancel flag halts extraction/embedding between batches, marks `refresh_runs.status = 'cancelled'`, deletes `staging/<run_id>/`, and preserves `active_generation` and `source_watermark`.
   - **Sleep / Wake / Restart Catch-Up:** On startup or wake from sleep, if `now > next_run_at`, the scheduler immediately marks the source as **past its maximum age**, so answers from it are blocked (`OD-05`) (whenever `now - last_success_at > max_age_hours`) **and** enqueues one coalesced catch-up run (bounded by resolved `retries` and `retry_delay_min`).
4. **Complete-Snapshot Delete Reconciliation, No-Prune & Freshness (`P3`, `Q26b`):**
   - Deletes reconcile **only** when the connector emits `complete_snapshot = true`. Partial/truncated reads (`complete_snapshot = false`) abort staging, **never prune** active records, and preserve `source_watermark`.
   - `fail_closed` applies: `"latest"` queries always refuse (`MSG-PUB-01`). While `now - last_success_at` is within `max_age_hours` but the last run failed, historical answers display a stale badge with `last_verified_at`. Once the age exceeds `max_age_hours`, or the age is unknown, **all answers from that source are blocked** until a successful refresh (Owner Decision `OD-05`; `ACCESS_CONTRACT.md` §4).
5. **No-Code Admin Controls for Refresh (`OWN-10`, final challenge #3a/#3c):**
   - **(a) Visual schedule picker:** the admin chooses "Every day", "Selected weekdays" or "Every N hours" and a time from a clock picker; the app compiles it to the stored schedule string and shows the next 3 run times in plain words. Admins never type cron (the compiled text is read-only under Advanced).
   - **(b) Per-source overrides:** edited as a table of named sources with the same picker.
   - **(c) Enable Scheduled Refresh wizard:** step 1 choose the host mode (catch up on wake, default, or always-on host); step 2 pick the schedule; step 3 the app registers the per-user Windows task itself, runs a test refresh and reports success or the plain reason. If registration is impossible the wizard keeps `catch_up_on_wake` and shows `MSG-PUB-05`.

---

## 4. Coordinated Backup & Secure Disaster Restore (`M11`) — Normative

1. **Coordinated Backup, Key Custody & Authoritative Revocation Ledger (`backup.folder`, `OD-06`, `N-1`, `B3`):**
   - **Resolved (`OD-06`, owner decision + PM ruling, 2026-12-14):** Backups and `revocation_ledger.jsonl` go to a **company network folder** (`backup.folder`) with **application-level AEAD encryption** (active key stored in Windows Credential Manager / DPAPI via `keyring 25.7.0`, tagged with `key_id`). The share host is placed on the **LAN egress allow-list** (`network.allowed_hosts`).
   - **Offline Recovery-Key Provisioning & Rotation (`B3`):** At first backup setup (and on admin-triggered key rotation), the wizard generates a separate-custody **offline recovery key** (printable recovery phrase / passphrase-wrapped key) and requires the admin to confirm saving it outside the backup share (never stored unencrypted on the backup share or in `meta.sqlite`). Key rotation issues a new `key_id` while retaining prior `key_id`s in the local vault.
   - **Unreachable Share Handling:** If the company network share is unreachable, **enqueue the backup in a pending job queue and warn the admin; NEVER fall back to an unencrypted local copy**.
   - **Authoritative Revocation Ledger:** Every user disable, user delete, role-binding removal, and policy revocation appends an entry `{principal_id, action, acl_epoch, timestamp, sha256}` to `revocation_ledger.jsonl` stored locally alongside `auth_acl.sqlite` **and** written synchronously to the AEAD-encrypted `OD-06` company network share destination whenever reachable.
   - Backup acquires a read pin on `active_generation` (`v<NNN>`) and the commit mutex briefly to capture a consistent snapshot: SQLite `.backup()` of `meta.sqlite`, `auth_acl.sqlite`, and `audit.sqlite`, plus a copy of `v<NNN>/`, a point-in-time snapshot of `revocation_ledger.jsonl`, and `backup_manifest.json` (SHA-256 of every artifact), encrypted with AEAD (`key_id`) before transfer to the `OD-06` network folder.
2. **Secure Restore, Recovery-Key Import & Mandatory `QUARANTINE_RECONFIRM` Protocol (`M11`, `M6`, `N-1`, `B3`):**
   - On **any** restore (in-place or clean replacement host without the original Windows profile/DPAPI):
     1. If the target host's vault lacks `key_id`, the **no-code Restore Wizard** prompts the admin for the separate-custody **offline recovery key**, unwraps the AEAD key into the new host's `keyring` / DPAPI, and decrypts both the backup bundle and the off-box `revocation_ledger.jsonl` (missing or wrong recovery key fails closed before restore).
     2. Verify all SHA-256 hashes in `backup_manifest.json` and the `audit_events` hash chain; abort on mismatch.
     3. Set `acl_epoch = max(backup_acl_epoch, live_or_ledger_acl_epoch) + 1`.
     4. Replay the decrypted authoritative `revocation_ledger.jsonl` (if available from the `OD-06` off-box store or live host) so every revoked, disabled, or deleted principal remains **denied**.
     5. Invalidate **all** existing sessions (`session_generation += 1` for every principal).
     6. **Unconditional `QUARANTINE_RECONFIRM` Rule (`N-1`):** Enter `QUARANTINE_RECONFIRM` (denying all non-admin principals until an admin explicitly re-confirms grants with `admin_reconfirmed = true`) on **EVERY** restore **unless** the live local `auth_acl.sqlite` is already present on the host with `live_acl_epoch >= backup_acl_epoch` (knowledge-only restore). A backup-time copy of `revocation_ledger.jsonl` on a clean host is **never** sufficient to bypass `QUARANTINE_RECONFIRM`.

---

## 5. P4 Staged Rollout Exit Criteria Template (`M11`, `P4`) — Normative

Before advancing to any P4 rollout stage (`docs/OWNER_DECISIONS.md` P4), the owner must approve a populated stage record (`OD-02`: resolved 2026-12-14 — pilot users and exit criteria are decided at G10, with PM-proposed measurable criteria for answer accuracy, correct refusals, and admin tasks done without help submitted for owner sign-off):

- **Shared-PC Run-from-Share Publication Rule (`post-POC`, `OWN-15` Mode B, `OWN-19`):** Designed-for `post-POC` only (built after POC approval with IT). Refresh and atomic generation publication run **ONLY on the shared PC**. When `app.deployment_mode` is `shared_pc_run_from_share`, the publisher writes immutable role-scoped generation snapshots into each role's IT-managed NTFS folder; user PCs open those SQLite files strictly read-only/immutable (`?mode=ro&immutable=1`), never write over SMB, and never query SQL Server live.

| Field | Stage 1: Pilot Team (POC) | Stage 2: Department / Unit (`post-POC`) | Stage 3: Whole Company (`post-POC`) |
|---|---|---|---|
| **Named pilot users** | Decided at G10 (`OD-02`) | Decided at G10 (`OD-02`) | Decided at G10 (`OD-02`) |
| **Topology** | `single_pc` only (`127.0.0.1`, standard Windows user, `catch_up_on_wake` default, **zero IT / PC-admin requirements per `OWN-19`**) | (`post-POC`) ONE shared PC (`127.0.0.1` only, NO LAN web hosting per `OWN-15`; `always_on_host` recommended): Mode A `shared_pc_remote_desktop` (preferred) or Mode B `shared_pc_run_from_share` (IT-set per-role NTFS folders) — decided with IT (`OD-08`) | (`post-POC`) Dedicated always-on shared PC(s) (`127.0.0.1` only, NO LAN web hosting per `OWN-15`; `always_on_host`): Mode A Remote Desktop or Mode B Run-from-share with IT-set per-role NTFS folders (`OD-08`) |
| **Capacity target** | 1–10 users `[provisional — pending owner sign-off]` | 10–100 users `[provisional — pending owner sign-off]` | 3,000–4,000 staff / 300–700 concurrent (future benchmark goal per `docs/PRD.md:790`, never a current capacity claim) |
| **Support & runbook owner** | Named IT/product support contact | Named IT + domain admin | Dedicated ops rotation + backup/restore drill sign-off |
| **Exit criteria (owner)** | Decided at G10: PM proposes measurable criteria (answer accuracy, correct refusals, admin tasks done without help) for owner sign-off (`OD-02`) | Decided at G10 (`OD-02`) | Decided at G10 (`OD-02`) |

---

## 6. Plain User-Facing Messages — Normative

| Msg ID | Condition | Plain User-Facing Message |
|---|---|---|
| `MSG-PUB-01` | `"Latest" question while the source is within max_age (fail_closed)` | `"I cannot answer 'latest' because the <source> data could not be confirmed as current (last verified <timestamp>). Run Refresh or ask an administrator to check the connection."` |
| `MSG-PUB-02` | Refresh failed / partial run | `"The <source> refresh did not finish (<reason>). Your previous verified knowledge from <timestamp> is still active and unchanged."` |
| `MSG-PUB-03` | Refresh cancelled | `"The <source> refresh was cancelled. No partial changes were published."` |
| `MSG-PUB-04` | Data age shown on the main screen / catch-up pending | `"Data updated <age> ago. If this computer was off or asleep, the app catches up as soon as it is on and you are signed in."` |
| `MSG-PUB-05` | Scheduled refresh could not be registered | `"Automatic refresh could not be set up on this computer (<reason>). The app will refresh while you are signed in and catch up after sleep. Ask IT for an always-on computer if you need refreshes while nobody is signed in."` |
| `MSG-PUB-06` | Source past `max_age`: all answers blocked (`fail_closed`, `OD-05`) | `"I cannot answer from <source> right now because its data is older than the <max_age> limit (last verified <timestamp>). Answers come back after the next successful refresh. Ask an administrator to check the connection."` |

Precedence: past `max_age` (or age unknown) -> `MSG-PUB-06` for every question, "latest" included; within `max_age`, a "latest" question -> `MSG-PUB-01`.

---

## 7. Acceptance Test Vectors (`PUB-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial. All fixtures defined in `docs/contracts/FIXTURES.md`.

| ID | Category | Gap IDs | Fixture & Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `PUB-ATOM-001` | positive | B3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Stage `staging/run_02` delta, acquire global commit mutex, rebase `v001 -> v002`, `fsync`, commit `meta.sqlite`. | Pointer & watermark advance in one transaction; `reader_pins` on `v001` finish on `v001`, new reads pin `v002` — Source: hand |
| `PUB-DEL-002` | positive | M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Corpus starts with `5` docs; `doc_t2_2` & `doc_t2_3` deleted; connector emits `complete_snapshot=true` with `3` docs. | `v003` indexes `3` docs (`1` in `runbooks/tier2`); `2` deleted docs removed from FTS5 — Source: reference SQL (`SELECT COUNT(*) FROM fts_docs` = `3`) |
| `PUB-LOCK-003` | positive | M5 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `APScheduler` triggers `sales_db` while manual `sales_db` run holds unexpired lease. | Overlapping trigger coalesces (`1` active `running` row); zero duplicate staging folders — Source: hand |
| `PUB-WAKE-004` | positive | M5 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | PC sleeps `6h` past `sql_max_age_hours=4` override; wakes and launches app. | Missed schedule immediately marks the source past its maximum age, so answers from it are blocked (`OD-05`), AND enqueues 1 coalesced catch-up run — Source: hand |
| `PUB-REST-005` | positive | M11 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | Coordinated backup of pinned `v002` + SQLite DBs restored to clean folder; admin re-confirms grants; query global `SUM(revenue)`. | All `backup_manifest.json` SHA-256s match; `SUM(revenue) = 45000.00`; `acl_epoch` incremented by `+1` — Source: reference SQL (`SELECT SUM(revenue) FROM fact_sales_daily` = `45000.00`) |
| `PUB-CONC-016` | positive | B3, M5 | `F1.fact_sales_daily`, `F2.doc_corpus_helpdesk` — Example (domain: Retail Sales) | `sales_db` (`run_A`) and `helpdesk_docs` (`run_B`) refresh concurrently from `v002`. | `run_A` commits `v003`; `run_B` rebases under global commit mutex onto `v003 -> v004`; **both** updates preserved — Source: hand |
| `PUB-PART-006` | negative | B3, M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Connector truncates doc fetch (`complete_snapshot=false`, `2` of `5` docs). | Staging aborted; `v002` (`5` docs) stays active; `0` pruned; watermark unchanged; `MSG-PUB-02` shown — Source: hand |
| `PUB-STALE-007` | negative | M5, P3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `sales_db` last succeeded `30h` ago (`refresh.sql_max_age_hours=24`); user asks `"latest revenue today"`. | Blocked (`fail_closed`, `OD-05`) with `MSG-PUB-06` (past `max_age` wins over the "latest" refusal) — Source: hand |
| `PUB-STALE-024` | negative | M5, P3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `sales_db` last succeeded `30h` ago (`refresh.sql_max_age_hours=24`); user asks a historical question `"revenue last month"`. | Blocked (`fail_closed`, `OD-05`) with `MSG-PUB-06`; no answer from the old generation — Source: hand |
| `PUB-STALE-025` | positive | M5, P3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `sales_db` last succeeded `10h` ago (`refresh.sql_max_age_hours=24`) but the last run failed; user asks a historical question `"revenue last month"`. | Answered from the last verified generation with the stale badge and `last_verified_at`; `MSG-PUB-02` shown — Source: hand |
| `PUB-CANC-008` | negative | M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Admin cancels active `staging/run_04` during embedding batch. | Run marked `cancelled`; `staging/run_04` deleted; `v003` & watermark unchanged; `MSG-PUB-03` shown — Source: hand |
| `PUB-MIG-009` | negative | B3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Simulated `Alembic` migration error on `meta.sqlite` upgrade. | Pre-migration backup copy restored atomically; previous schema & `v003` remain operational — Source: hand |
| `PUB-P4-010` | negative | M11, P4 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Attempt to activate P4 Stage 2 with empty pilot user list and unapproved exit criteria (`OD-02`). | Rejected at startup/admin gate: named pilot users and owner exit criteria required — Source: hand |
| `PUB-CRASH-011` | adversarial | B3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Kill process after assembling `v005/` directory but **before** `meta.sqlite` commit transaction. | Startup recovery deletes uncommitted orphan `v005/`; `active_generation=v004` & watermarks intact — Source: hand |
| `PUB-REV-012` | adversarial | B3, M6 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | Revoke `t2_lead` at `acl_epoch=9` on `v005`, then roll back `active_generation` `v005 -> v004`. | `v004` active, `acl_epoch` stays `9`, `t2_lead` remains denied — Source: hand |
| `PUB-DRILL-013` | adversarial | M11, M6 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | Restore knowledge snapshot from `acl_epoch=4` onto host where `north_mgr` was revoked at `acl_epoch=7`. | `acl_epoch = max(4, 7) + 1 = 8`; all sessions invalidated; `north_mgr` remains denied — Source: hand |
| `PUB-RACE-014` | adversarial | M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Concurrent `schtasks` and `APScheduler` triggers fire while source truncates (`complete_snapshot=false`). | Per-source lock permits `1` run; partial read aborts with `0` pruned, watermark unchanged, `MSG-PUB-02` shown — Source: hand |
| `PUB-DR-015` | adversarial | M11, M6 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | **Clean-host disaster recovery without original Windows profile (`OD-06`, `B3`):** restore AEAD-encrypted backup (`key_id=k1`, `acl_epoch=4`, before `north_mgr` revocation at `epoch=7`) onto brand-new PC lacking original DPAPI vault, importing offline recovery key via Restore Wizard: (a) with encrypted off-box `revocation_ledger.jsonl` (`epoch=7`) and (b) with backup-time ledger copy only (`epoch=4`). | Recovery key unwraps `k1` into new host vault and decrypts backup + ledger; both (a) and (b) verify SHA-256, enter `QUARANTINE_RECONFIRM`, and invalidate all sessions; (a) replays off-box ledger (`acl_epoch=8`, `north_mgr` stays denied even after admin re-confirmation); (b) denies all non-admins (`north_mgr` blocked) until admin explicitly re-confirms grants; wrong recovery key aborts restore — Source: hand |
| `PUB-LEASE-017` | adversarial | B3, M5 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Worker holding `sales_db` lock receives `SIGKILL`, leaving `status='running'` past `refresh.lease_ttl_sec=300s`. | Scheduler reclaims expired lease (`status='failed: lease_expired'`), sweeps `staging/<run_id>/`, and succeeds on retry — Source: hand |
| `PUB-CRSR-018` | adversarial | B3, M5 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Incremental refresh (`refresh.incremental: true`) crashes mid-batch after reading `date_id=20261202` before `meta.sqlite` commit. | `refresh_checkpoints.last_cursor` and `generation_watermarks` stay at prior committed `20261201`; retry replays `20261202..20261203` idempotently with exact `SUM(revenue) = 45000.00` — Source: reference SQL (`SELECT SUM(revenue) FROM fact_sales_daily` = `45000.00`) |
| `PUB-MODE-019` | positive | M5, P3, OWN-11, OWN-15 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | New `single_pc` install uses default `refresh.host_mode: catch_up_on_wake`; PC is off at `02:00`, user signs in at `08:30`; shared-PC deployment recommends `always_on_host`. | `single_pc` defaults to `catch_up_on_wake`, runs 1 coalesced catch-up run at sign-in and shows data age with `MSG-PUB-04`; shared-PC deployment recommends `always_on_host` — Source: hand |
| `PUB-ALWAYS-020` | positive | M5, P3, OWN-11 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Admin switches `refresh.host_mode` to `always_on_host` using the Enable Scheduled Refresh wizard on the dedicated host; nobody is signed in at `02:00`. | The wizard checks the prerequisites and its test refresh passes; the `02:00` run succeeds on time and a new version is committed — Source: hand |
| `PUB-SLEEP-021` | adversarial | M5, P3 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Default mode; screen locked and PC asleep at `02:00`; the headless task cannot read DPAPI/the vault; the user wakes and signs in later. | The headless run ends `refresh_failed: vault_locked` with `MSG-PUB-02` and publishes nothing; after sign-in exactly 1 catch-up run succeeds; no duplicate run — Source: hand |
| `PUB-DUR-022` | adversarial | B3, M5 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Crash after every file of `v004/` was flushed but before the `meta.sqlite` commit, on Windows (no directory `fsync` is called). | On restart the orphan sweep deletes `v004/` and its temporary files; `active_generation` stays `v003`; queries return `v003` data — Source: hand |
| `PUB-FEAS-023` | positive | M5, P3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | G0/G5 Windows feasibility proof on the target standard-user PC: per-user scheduled task plus `keyring` read in 4 states (signed in, locked screen, sleep then wake, signed out). | A 4-row result table is stored in the G0/G5 evidence packet; every failing state maps to the documented behaviour (catch-up on sign-in); if task registration is impossible the wizard shows `MSG-PUB-05` — Source: hand |
