# Publication, Refresh & Operations Contract (`B3`, `M5`, `M11`)

**Status:** Frozen pre-G1 design contract (WO-K2, Fix Round 1).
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

## 0. Config Key Map — Normative

| Config Key | Status | Type / Range / Default | Purpose |
|---|---|---|---|
| `knowledge.versions_to_keep` | Existing (`config/config.schema.yaml:131`) | `int`, `[2, 60]`, default `10` | Retained committed generations `v<NNN>` eligible for rollback |
| `refresh.mode` | Existing (`config/config.schema.yaml:143`) | `enum`, `[scheduled, manual, freshness_triggered]`, default `scheduled` | Refresh trigger mode (`P3`: `scheduled` is mandatory default) |
| `refresh.daily_time` | Existing (`config/config.schema.yaml:144`) | `time`, default `"02:00"` | Global fallback schedule when a source has none |
| `refresh.sql_schedule` | Existing (`config/config.schema.yaml:145`) | `string`, default `daily_time` | Default schedule for SQL sources |
| `refresh.sql_max_age_hours` | Existing (`config/config.schema.yaml:146`) | `int`, `[1, 8760]`, default `24` | Default SQL freshness limit before stale |
| `refresh.sql_retries` | Existing (`config/config.schema.yaml:147`) | `int`, `[0, 10]`, default `3` | Default retry count for SQL sources |
| `refresh.sql_retry_delay_min` | Existing (`config/config.schema.yaml:148`) | `int`, `[1, 240]`, default `15` | Default retry wait for SQL sources |
| `refresh.sql_stale_behavior` | Existing (`config/config.schema.yaml:149`) | `enum`, `[fail_closed]`, locked `fail_closed` | Mandatory stale refusal policy for SQL sources |
| `refresh.documents_schedule` | Existing (`config/config.schema.yaml:150`) | `string`, default `daily_time` | Default schedule for document sources |
| `refresh.documents_max_age_hours` | Existing (`config/config.schema.yaml:151`) | `int`, `[1, 8760]`, default `24` | Default document freshness limit before stale |
| `refresh.documents_retries` | Existing (`config/config.schema.yaml:152`) | `int`, `[0, 10]`, default `3` | Default retry count for document sources |
| `refresh.documents_retry_delay_min` | Existing (`config/config.schema.yaml:153`) | `int`, `[1, 240]`, default `15` | Default retry wait for document sources |
| `refresh.documents_stale_behavior` | Existing (`config/config.schema.yaml:154`) | `enum`, `[fail_closed]`, locked `fail_closed` | Mandatory stale refusal policy for document sources |
| `refresh.per_source_overrides` | Existing (`config/config.schema.yaml:155`) | `list[source_refresh]`, default `[]` | Highest-precedence per-source schedule/max_age/retries/retry_delay_min |
| `refresh.retry_count` | Existing (`config/config.schema.yaml:156`) | `int`, `[0, 10]`, default `3` | Global fallback retry count |
| `refresh.retry_wait_min` | Existing (`config/config.schema.yaml:157`) | `int`, `[1, 240]`, default `15` | Global fallback retry wait minutes |
| `backup.folder` | Existing (`config/config.schema.yaml:280`) | `path`, default `"backups"` | Destination folder for coordinated backups (off-box/encryption in `OD-06`) |
| `backup.daily_time` | Existing (`config/config.schema.yaml:281`) | `time`, default `"03:30"` | Daily scheduled backup time |
| `backup.keep_count` | Existing (`config/config.schema.yaml:282`) | `int`, `[1, 365]`, default `14` | Number of backup bundles retained |
| `refresh.lease_ttl_sec` | New key (schema change at G1 work order) | `int`, `[60, 3600]`, default `300` | Heartbeat lease lifetime before a crashed run is reclaimed |
| `refresh.heartbeat_interval_sec` | New key (schema change at G1 work order) | `int`, `[10, 300]`, default `30` | Interval at which an active refresh worker extends its lease |

---

## 1. Staged Generations, Global Commit Mutex & Reader Pinning (`B3`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #4 (**Transactional Staged Refresh & Atomic Generation Promotion**).

1. **Aligned Directory Naming & Phasing (`D-REUSE-03`):**
   - Uncommitted staging directory: `knowledge/<company>/staging/<run_id>/` (holds only the refreshing source's validated delta artifacts).
   - Committed generation directory: `knowledge/<company>/v<NNN>/` (zero-padded monotonic integer `NNN`, e.g., `v001`, `v002`), containing complete versioned semantic files (`semantic_model.yaml`, `ext/*.yaml`, `verified_queries.yaml`, `rules.md`, `glossary.yaml`), `registry.sqlite`, `index/fts5.sqlite`, `index/lancedb/` (G6-gated per `D-REUSE-03`), `build_report.json`, and `manifest.json` (SHA-256 of every file).
   - SQLite FTS5 is active from G1; `lancedb 0.42.1` vector generation stays disabled until G6 entry checks pass.
2. **Global Commit Mutex, Rebase & Exact Fsync Order (`B3`, `M5`):**
   - Multiple sources may extract/stage deltas concurrently into distinct `staging/<run_id>/` folders, **never** writing directly to `v<NNN>/`.
   - Promotion acquires **one global commit mutex** (`meta.commit.lock` OS file lock + `BEGIN IMMEDIATE` transaction on `meta.sqlite`):
     1. Read current `active_generation` (`G_curr`) inside the mutex and allocate monotonic `NNN = G_curr + 1`.
     2. Assemble `v<NNN>/` as **rebase(`v<G_curr>` + `staging/<run_id>/` delta)** (copying/hard-linking unchanged source artifacts from `v<G_curr>` and merging this source's semantic/FTS5/vector delta, so concurrent refreshes of two different sources never overwrite each other).
     3. Validate deterministic checks and write `v<NNN>/manifest.json`.
     4. **Fsync order:** `os.fsync()` every written file inside `v<NNN>/`, then `os.fsync()` `v<NNN>/manifest.json`, then flush/sync the parent `v<NNN>/` and `knowledge/<company>/` directory metadata.
     5. **Single Durable Commit Transaction (`meta.sqlite`):** Inside one atomic SQLite `COMMIT`, update: (a) `generations` table (inserting `NNN`, `manifest_sha256`, `committed_at`), (b) `active_generation = NNN`, (c) `generation_watermarks` (`gen = NNN, source_id, source_watermark, complete_snapshot`), and (d) `refresh_runs.status = 'succeeded'`. Storing `active_generation`, `generation_watermarks`, and `refresh_runs` in `meta.sqlite` eliminates any cross-DB crash window between publication and watermark advancement.
3. **Atomic Generation Selection, Reader Pinning & GC:**
   - Every query/export acquires its target generation inside a single `meta.sqlite` transaction that reads `active_generation` AND inserts `(gen_id, session_id, pid, pinned_at)` into `reader_pins`.
   - Garbage collection runs under the `meta.sqlite` lock and removes `v<NNN>/` directories older than `knowledge.versions_to_keep` (`10`) **only** when `SELECT COUNT(*) FROM reader_pins WHERE gen_id = NNN` equals `0`.

---

## 2. Crash Recovery, Migrations & Non-Rollbackable Revocation State (`B3`) — Normative

1. **Startup Crash & Orphan Recovery:**
   - Clear dead `reader_pins` (non-existent PID or prior OS boot ID).
   - Scan `knowledge/<company>/staging/`: delete any directory whose `run_id` is not an active unexpired lease.
   - Scan `knowledge/<company>/v*/`: any `v<NNN>/` directory absent from committed `generations` (e.g., crash after directory assembly but before `meta.sqlite` commit) is quarantined/deleted as an **orphan generation**; `active_generation` remains untouched.
2. **Pre-Migration Backup & `Alembic` Migrations:**
   - `Alembic` manages schema upgrades for `meta.sqlite`, `auth_acl.sqlite`, and `audit.sqlite`.
   - Before any migration runs, a verified pre-migration copy of the SQLite file is created and `fsync`ed. Migrations are forward-only; if any migration step fails, the engine **restores the pre-migration backup copy atomically** so the previous schema and generation remain operational.
   - FTS5 and LanceDB (when G6-enabled) indexes rebuild per generation whenever `knowledge.format_version` or the embedding contract changes (`Q24`).
3. **Revocation State Outside Rollback (`B3`, `M6`):**
   - `auth_acl.sqlite` and the separately maintained append-only `revocation_ledger.jsonl` reside **outside** `knowledge/<company>/v<NNN>/`.
   - Rolling back `active_generation` from `v005` to `v004` never decrements `acl_epoch` and never resurrects any revoked/disabled/deleted principal.

---

## 3. Refresh Job Lifecycle (`M5`, `P3`) — Normative

1. **Dual Scheduler Host & Single Durable Job Table (`D-REUSE-05`):**
   - `refresh_jobs` in `meta.sqlite` is the **sole durable source of truth** for per-source schedules. In-app `APScheduler 3.11.3` uses an in-memory job store synchronized from `refresh_jobs` at startup and on config save (zero duplicate pickled job state).
   - Per-user Windows Task Scheduler (`schtasks`) invokes headless CLI refresh runs when configured, using the user's non-interactive `keyring`/DPAPI context. An always-on server host is deferred to P4 Stage 3 (`OD-03`).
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
   - **Sleep / Wake / Restart Catch-Up:** On startup or wake from sleep, if `now > next_run_at`, the scheduler immediately marks the source **stale** (whenever `now - last_success_at > max_age_hours`) **and** enqueues one coalesced catch-up run (bounded by resolved `retries` and `retry_delay_min`).
4. **Complete-Snapshot Delete Reconciliation, No-Prune & Freshness (`P3`, `Q26b`):**
   - Deletes reconcile **only** when the connector emits `complete_snapshot = true`. Partial/truncated reads (`complete_snapshot = false`) abort staging, **never prune** active records, and preserve `source_watermark`.
   - When `now - last_success_at > max_age_hours` or the last run failed, `fail_closed` applies: `"latest"` queries refuse (`MSG-PUB-01`), while historical answers display a stale badge with `last_verified_at`.

---

## 4. Coordinated Backup & Secure Disaster Restore (`M11`) — Normative

1. **Coordinated Backup (`backup.folder`, `OD-06`):**
   - Backup acquires a read pin on `active_generation` (`v<NNN>`) and the commit mutex briefly to capture a consistent snapshot: SQLite `.backup()` of `meta.sqlite`, `auth_acl.sqlite`, and `audit.sqlite`, plus a copy of `v<NNN>/`, `revocation_ledger.jsonl`, and a bundle `backup_manifest.json` (SHA-256 of every artifact). Off-box target and encryption at rest are governed by `OD-06`.
2. **Secure Restore & Disaster Recovery Protocol (`M11`, `M6`):**
   - On **any** restore (in-place or clean replacement host):
     1. Verify all SHA-256 hashes in `backup_manifest.json` and the `audit_events` hash chain; abort on mismatch.
     2. Set `acl_epoch = max(backup_acl_epoch, last_known_or_ledger_acl_epoch) + 1`.
     3. Replay the separately kept `revocation_ledger.jsonl` so every revoked, disabled, or deleted principal remains **denied**.
     4. Invalidate **all** existing sessions (`session_generation += 1` for every principal).
     5. Require an admin to **re-confirm grants** (`admin_reconfirmed = true`); if `revocation_ledger.jsonl` is unavailable on a clean replacement host, the engine enters `QUARANTINE_RECONFIRM` mode denying all non-admin principals until admin re-confirmation completes.

---

## 5. P4 Staged Rollout Exit Criteria Template (`M11`, `P4`) — Normative

Before advancing to any P4 rollout stage (`docs/OWNER_DECISIONS.md` P4), the owner must approve a populated stage record (`OD-02`):

| Field | Stage 1: Pilot Team | Stage 2: Department / Unit | Stage 3: Whole Company |
|---|---|---|---|
| **Named pilot users** | Pending owner decision (`OD-02`) | Pending owner decision (`OD-02`) | Pending owner decision (`OD-02`) |
| **Topology** | Single-PC portable (`127.0.0.1`, no admin) | Approved local/departmental host (`TLS` + sessions) `[provisional — pending owner sign-off]` | Dedicated always-on host (`TLS` + service account + OS scheduler; `OD-03`) |
| **Capacity target** | 1–10 users `[provisional — pending owner sign-off]` | 10–100 users `[provisional — pending owner sign-off]` | 3,000–4,000 staff / 300–700 concurrent (future benchmark goal per `docs/PRD.md:790`, never a current capacity claim) |
| **Support & runbook owner** | Named IT/product support contact | Named IT + domain admin | Dedicated ops rotation + backup/restore drill sign-off |
| **Exit criteria (owner)** | Pending owner decision (`OD-02`) | Pending owner decision (`OD-02`) | Pending owner decision (`OD-02`) |

---

## 6. Plain User-Facing Messages — Normative

| Msg ID | Condition | Plain User-Facing Message |
|---|---|---|
| `MSG-PUB-01` | Stale-source refusal (`fail_closed`) | `"I cannot answer 'latest' because the <source> data has not refreshed since <timestamp> (past the <max_age> limit). Run Refresh or ask an administrator to check the connection."` |
| `MSG-PUB-02` | Refresh failed / partial run | `"The <source> refresh did not finish (<reason>). Your previous verified knowledge from <timestamp> is still active and unchanged."` |
| `MSG-PUB-03` | Refresh cancelled | `"The <source> refresh was cancelled. No partial changes were published."` |

---

## 7. Acceptance Test Vectors (`PUB-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial. All fixtures defined in `docs/contracts/FIXTURES.md`.

| ID | Category | Gap IDs | Fixture & Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `PUB-ATOM-001` | positive | B3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Stage `staging/run_02` delta, acquire global commit mutex, rebase `v001 -> v002`, `fsync`, commit `meta.sqlite`. | Pointer & watermark advance in one transaction; `reader_pins` on `v001` finish on `v001`, new reads pin `v002` — Source: hand |
| `PUB-DEL-002` | positive | M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Corpus starts with `5` docs; `doc_t2_2` & `doc_t2_3` deleted; connector emits `complete_snapshot=true` with `3` docs. | `v003` indexes `3` docs (`1` in `runbooks/tier2`); `2` deleted docs removed from FTS5 — Source: reference SQL (`SELECT COUNT(*) FROM fts_docs` = `3`) |
| `PUB-LOCK-003` | positive | M5 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `APScheduler` triggers `sales_db` while manual `sales_db` run holds unexpired lease. | Overlapping trigger coalesces (`1` active `running` row); zero duplicate staging folders — Source: hand |
| `PUB-WAKE-004` | positive | M5 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | PC sleeps `6h` past `sql_max_age_hours=4` override; wakes and launches app. | Missed schedule immediately marks source `stale` AND enqueues 1 coalesced catch-up run — Source: hand |
| `PUB-REST-005` | positive | M11 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | Coordinated backup of pinned `v002` + SQLite DBs restored to clean folder; admin re-confirms grants; query global `SUM(revenue)`. | All `backup_manifest.json` SHA-256s match; `SUM(revenue) = 45000.00`; `acl_epoch` incremented by `+1` — Source: reference SQL (`SELECT SUM(revenue) FROM fact_sales_daily` = `45000.00`) |
| `PUB-CONC-016` | positive | B3, M5 | `F1.fact_sales_daily`, `F2.doc_corpus_helpdesk` — Example (domain: Retail Sales) | `sales_db` (`run_A`) and `helpdesk_docs` (`run_B`) refresh concurrently from `v002`. | `run_A` commits `v003`; `run_B` rebases under global commit mutex onto `v003 -> v004`; **both** updates preserved — Source: hand |
| `PUB-PART-006` | negative | B3, M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Connector truncates doc fetch (`complete_snapshot=false`, `2` of `5` docs). | Staging aborted; `v002` (`5` docs) stays active; `0` pruned; watermark unchanged; `MSG-PUB-02` shown — Source: hand |
| `PUB-STALE-007` | negative | M5, P3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `sales_db` last succeeded `30h` ago (`refresh.sql_max_age_hours=24`); user asks `"latest revenue today"`. | Refused (`fail_closed`) with `MSG-PUB-01` — Source: hand |
| `PUB-CANC-008` | negative | M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Admin cancels active `staging/run_04` during embedding batch. | Run marked `cancelled`; `staging/run_04` deleted; `v003` & watermark unchanged; `MSG-PUB-03` shown — Source: hand |
| `PUB-MIG-009` | negative | B3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Simulated `Alembic` migration error on `meta.sqlite` upgrade. | Pre-migration backup copy restored atomically; previous schema & `v003` remain operational — Source: hand |
| `PUB-P4-010` | negative | M11, P4 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Attempt to activate P4 Stage 2 with empty pilot user list and unapproved exit criteria (`OD-02`). | Rejected at startup/admin gate: named pilot users and owner exit criteria required — Source: hand |
| `PUB-CRASH-011` | adversarial | B3 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Kill process after assembling `v005/` directory but **before** `meta.sqlite` commit transaction. | Startup recovery deletes uncommitted orphan `v005/`; `active_generation=v004` & watermarks intact — Source: hand |
| `PUB-REV-012` | adversarial | B3, M6 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | Revoke `t2_lead` at `acl_epoch=9` on `v005`, then roll back `active_generation` `v005 -> v004`. | `v004` active, `acl_epoch` stays `9`, `t2_lead` remains denied — Source: hand |
| `PUB-DRILL-013` | adversarial | M11, M6 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | Restore knowledge snapshot from `acl_epoch=4` onto host where `north_mgr` was revoked at `acl_epoch=7`. | `acl_epoch = max(4, 7) + 1 = 8`; all sessions invalidated; `north_mgr` remains denied — Source: hand |
| `PUB-RACE-014` | adversarial | M5 | `F2.doc_corpus_helpdesk` — Example (domain: IT Helpdesk Tickets) | Concurrent `schtasks` and `APScheduler` triggers fire while source truncates (`complete_snapshot=false`). | Per-source lock permits `1` run; partial read aborts with `0` pruned, watermark unchanged, `MSG-PUB-02` shown — Source: hand |
| `PUB-DR-015` | adversarial | M11, M6 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | **Clean-host disaster recovery:** restore full backup (`acl_epoch=4`, before `north_mgr` revocation at `epoch=7`) onto brand-new PC (a) with `revocation_ledger.jsonl` and (b) without ledger. | (a) Ledger replayed, `acl_epoch=8`, `north_mgr` denied, sessions invalidated; (b) missing ledger triggers `QUARANTINE_RECONFIRM` denying all non-admins until admin re-confirmation — Source: hand |
| `PUB-LEASE-017` | adversarial | B3, M5 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Worker holding `sales_db` lock receives `SIGKILL`, leaving `status='running'` past `refresh.lease_ttl_sec=300s`. | Scheduler reclaims expired lease (`status='failed: lease_expired'`), sweeps `staging/<run_id>/`, and succeeds on retry — Source: hand |
