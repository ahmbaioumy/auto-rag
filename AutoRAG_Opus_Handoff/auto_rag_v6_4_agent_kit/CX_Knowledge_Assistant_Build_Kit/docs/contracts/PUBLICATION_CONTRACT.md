# Publication, Refresh & Operations Contract (`B3`, `M5`, `M11`)

**Status:** Frozen pre-G1 design contract (WO-K2).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `sqlite3` FTS5, `lancedb 0.42.1`, `APScheduler 3.11.3`, `Alembic`, `D-REUSE-03`, `D-REUSE-05`; §2 must-write #4)
- `docs/KNOWLEDGE_LAYER_SPEC.md` (`ALLOWED` — §3 on-disk layout per knowledge version, K8 admin-owned edits)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — P3 scheduled per-source refresh, P4 rollout stages, Q26b atomic refresh & freshness)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — B3, M5, M11)
- `AutoRAG_Knowledge_Layer_Refresh_Research.md` (`ALLOWED` — refresh lifecycle & numerical gate proposals)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `refresh.*`, `backup.*` keys)

---

## 1. Staged Generations, Commit Pointer & Reader Pinning (`B3`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #4 (**Transactional Staged Refresh & Atomic Generation Promotion**).

1. **Staged Generation Layout:**
   - Staging directory: `knowledge/<company>/staging/<gen_id>/`
   - Committed directory: `knowledge/<company>/v<NNN>/` containing versioned semantic files (`semantic_model.yaml`, `ext/*.yaml`, `verified_queries.yaml`, `rules.md`, `glossary.yaml`), `registry.sqlite`, `index/fts5.sqlite`, `index/lancedb/` (G6-gated per `D-REUSE-03`), `build_report.json`, and `manifest.json` (SHA-256 of every file).
   - **Phasing (`D-REUSE-03`):** SQLite FTS5 is active from G1; `lancedb 0.42.1` vector index generation is disabled until G6 entry checks (pre-filter ACL, delete/tombstone, crash recovery) pass.
2. **Single Atomic Commit Pointer:**
   - The active generation is identified by a single commit pointer (`active_generation` row in `meta.sqlite` updated in one `BEGIN IMMEDIATE ... COMMIT` transaction after `os.fsync` of all staged files and `manifest.json`).
   - `staging/<gen_id>/` is moved/renamed to `v<NNN>/` **before** the commit pointer advances.
3. **Reader Pinning & Garbage Collection:**
   - Every query or export acquires a read pin `(gen_id, session_id)` in an in-memory + SQLite `reader_pins` table at request start and releases it on completion.
   - Old generations are eligible for garbage collection only when `refcount(gen_id) == 0` and outside `knowledge.retain_generations`.

---

## 2. Crash Recovery, Migrations & Non-Rollbackable Revocation State (`B3`) — Normative

1. **Crash Recovery:**
   - On startup, the engine scans `knowledge/<company>/staging/`. Any incomplete staging directory without a matching committed pointer is quarantined/deleted; the active `v<NNN>` pointer remains untouched.
   - Stale `reader_pins` from a crashed process (identified by dead PID/boot ID) are cleared at startup.
2. **Schema & Index Migrations (`Alembic`):**
   - `Alembic` manages SQLite schema migrations for `meta.sqlite`, `auth_acl.sqlite`, `refresh_state.sqlite`, and `audit.sqlite`.
   - Every migration runs forward-only against a backup copy first; if migration fails, the previous generation and DB backup remain active.
   - FTS5 and LanceDB (when G6-enabled) indexes are rebuilt per generation (`v<NNN>`) whenever `knowledge.format_version` or the embedding contract changes (`Q24`).
3. **Revocation State Outside Rollback (`B3`, `M6`):**
   - `auth_acl.sqlite` (users, roles, `acl_epoch`, revocations) resides **outside** `knowledge/<company>/v<NNN>/`.
   - Rolling back the knowledge commit pointer from `v005` to `v004` restores semantic definitions and indexes to `v004` **without** reverting `acl_epoch` or resurrecting any revoked user/role permission.

---

## 3. Refresh Job Lifecycle (`M5`) — Normative

1. **Dual Scheduler Host (`D-REUSE-05`):**
   - In-app `APScheduler 3.11.3` executes scheduled per-source jobs while the application is running.
   - Per-user Windows Task Scheduler (`schtasks`) triggers headless background refresh runs when configured, using the user's non-interactive `keyring`/DPAPI context.
   - An always-on server host is deferred to P4 Stage 3 (whole company). A closed PC without an active OS task does not claim to refresh.
2. **Persisted Job, Run & Checkpoint State:**
   - `refresh_state.sqlite` persists `refresh_jobs` (`source_id`, `schedule`, `max_age_hours`, `enabled`), `refresh_runs` (`run_id`, `source_id`, `status: pending|running|succeeded|failed|cancelled`, `started_at`, `completed_at`, `attempt`, `error_summary`), and `refresh_checkpoints` (`source_id`, `last_cursor`, `source_watermark`, `complete_snapshot`).
3. **Locking, Cancellation, Retries & Catch-Up:**
   - **Single-active-run lock:** Only one `running` job per `source_id` is permitted (`UNIQUE` partial index / advisory lock); overlapping triggers coalesce into at most one pending follow-up.
   - **Cancellation:** A cooperative cancel flag stops extraction/embedding between batches, marks the run `cancelled`, discards `staging/<gen_id>/`, and preserves the active generation and watermark.
   - **Retries & Catch-Up:** Transient failures retry up to `refresh.retries` (default `3`) with `refresh.retry_delay_min` (default `15`). On wake from sleep, user login, or app restart, missed schedules are detected against `next_run_at`; if `now - last_success > max_age_hours`, the source is immediately marked **stale** until a fresh run commits.
4. **Complete-Snapshot Delete Reconciliation & No-Prune-on-Partial-Read:**
   - Deletes are reconciled **only** when the connector emits an explicit `complete_snapshot = true` marker covering the full authorized key set.
   - If a source read is truncated, partial, or errors mid-stream (`complete_snapshot = false`), the run aborts staging, **never prunes** existing documents/entities, and preserves the last verified generation.
5. **Watermark-After-Commit Invariant & Freshness (`P3`, `Q26b`):**
   - `source_watermark` advances **only after** staged build, deterministic checks, and atomic commit pointer swap succeed.
   - When `now - last_success_at > refresh.per_source.max_age_hours` (or last run failed), `stale_behavior: fail_closed` applies: `"latest"` queries are **refused**, and historical answers display a visible stale badge with `last_verified_at`.

---

## 4. Backup & Restore Drill (`M11`) — Normative

1. **Consistent Backup:**
   - Backups use SQLite's online `.backup()` API for `meta.sqlite`, `auth_acl.sqlite`, `refresh_state.sqlite`, and `audit.sqlite`, plus a verified copy of the active `v<NNN>/` directory and `manifest.json` SHA-256s, written to `backup.folder` (with optional off-box target path).
2. **Restore Drill Acceptance:**
   - A restore drill to a clean directory must: (a) verify all SHA-256 hashes in `manifest.json`, (b) confirm `auth_acl.sqlite` revocations/epochs applied after the backup are re-applied or preserved when restoring knowledge-only snapshots (never resurrecting revoked access), and (c) pass read-only query smoke checks.

---

## 5. P4 Staged Rollout Exit Criteria Template (`M11`, `P4`) — Normative

Before advancing to any P4 rollout stage (`docs/OWNER_DECISIONS.md` P4), the owner must approve a populated stage record with all fields below:

| Field | Stage 1: Pilot Team | Stage 2: Department / Unit | Stage 3: Whole Company |
|---|---|---|---|
| **Named pilot users** | Pending owner decision (explicit user list) | Pending owner decision (group/role list) | Pending owner decision (all active principals) |
| **Topology** | Single-PC portable (`127.0.0.1`, no admin) | Approved local/departmental host (`TLS` + sessions) | Dedicated always-on host (`TLS` + service account + OS scheduler) |
| **Capacity target** | 1–10 users, single local model | 10–100 users, measured p95 latency | 3,000–4,000 staff / 300–700 concurrent (benchmark target, not claim) |
| **Support & runbook owner** | Named IT/product support contact | Named IT + domain admin | Dedicated ops rotation + backup/restore drill sign-off |
| **Exit criteria (owner)** | Pending owner decision (accuracy, freshness, UX sign-off) | Pending owner decision (ACL isolation, load, restore drill) | Pending owner decision (security audit, SLO, DR sign-off) |

---

## 6. Plain User-Facing Messages — Normative

| Condition | Plain User-Facing Message |
|---|---|
| Stale-source refusal (`fail_closed`) | `"I cannot answer 'latest' because the <source> data has not refreshed since <timestamp> (past the <max_age> limit). Run Refresh or ask an administrator to check the connection."` |
| Refresh failed / partial run | `"The <source> refresh did not finish (<reason>). Your previous verified knowledge from <timestamp> is still active and unchanged."` |
| Refresh cancelled | `"The <source> refresh was cancelled. No partial changes were published."` |

---

## 7. Acceptance Test Vectors (`PUB-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial.

| ID | Category | Gap IDs | Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `PUB-ATOM-001` | positive | B3 | Example (domain: Retail Sales) | Stage `v002` for `fact_sales` (`120` rows), validate `manifest.json` SHA-256, commit pointer `v001 -> v002`. | Pointer swaps atomically; `reader_pins` on `v001` complete on `v001`, new queries read `v002` — Source: hand |
| `PUB-DEL-002` | positive | M5 | Example (domain: IT Helpdesk Tickets) | Runbook folder has `10` docs; `2` deleted; connector emits `complete_snapshot=true` with `8` docs. | Committed generation `v003` indexes `8` docs; `2` deleted docs removed from FTS5 — Source: reference SQL (`COUNT(*) = 8`) |
| `PUB-LOCK-003` | positive | M5 | Example (domain: Retail Sales) | `APScheduler` triggers `sales_db` refresh while a manual `sales_db` run is `running`. | Second trigger coalesces (`1` active run); no duplicate staging directory created — Source: hand |
| `PUB-WAKE-004` | positive | M5 | Example (domain: IT Helpdesk Tickets) | PC sleeps for 6 hours past `max_age=4h`; wakes and launches app. | Missed run detected; source marked `stale` immediately until catch-up run commits — Source: hand |
| `PUB-REST-005` | positive | M11 | Example (domain: Retail Sales) | Restore drill from `backup.folder` into clean directory; verify `manifest.json` SHA-256 and `SUM(revenue)` query. | All hashes match; `SUM(revenue)` equals pre-backup `$45,000` — Source: reference SQL |
| `PUB-PART-006` | negative | B3, M5 | Example (domain: IT Helpdesk Tickets) | Connector truncates runbook list mid-fetch (`complete_snapshot=false`, `3` of `10` docs). | Staging aborted; `v002` (`10` docs) remains active; `0` docs pruned; watermark unchanged — Source: hand |
| `PUB-STALE-007` | negative | M5, P3 | Example (domain: Retail Sales) | `sales_db` last succeeded `10h` ago (`max_age=4h`). User asks `"What are the latest store sales today?"`. | Refused (`fail_closed`) with plain stale-source message naming `<timestamp>` — Source: hand |
| `PUB-CANC-008` | negative | M5 | Example (domain: IT Helpdesk Tickets) | Admin clicks Cancel during embedding stage of `v004` refresh. | Run marked `cancelled`; `staging/v004` deleted; `v003` & `source_watermark` unchanged — Source: hand |
| `PUB-MIG-009` | negative | B3 | Example (domain: Retail Sales) | Simulated `Alembic` migration error on `meta.sqlite` upgrade. | Migration rolls back cleanly; previous generation & DB backup remain operational — Source: hand |
| `PUB-P4-010` | negative | M11, P4 | Example (domain: IT Helpdesk Tickets) | Attempt to flip deployment mode to `P4 Stage 2` with empty pilot user list and missing exit criteria. | Rejected by startup/admin gate: named pilot users and exit criteria required — Source: hand |
| `PUB-CRASH-011` | adversarial | B3 | Example (domain: Retail Sales) | Kill process (`SIGKILL` / terminate) after writing `80%` of `staging/v005` before commit pointer update. | On restart, `staging/v005` is swept; `v004` pointer & `source_watermark` are intact — Source: hand |
| `PUB-REV-012` | adversarial | B3, M6 | Example (domain: IT Helpdesk Tickets) | Revoke `t2_lead` at `acl_epoch=9` while `v005` is active; then execute knowledge rollback `v005 -> v004`. | `v004` is active, `acl_epoch` remains `9`, and `t2_lead` remains denied — Source: hand |
| `PUB-DRILL-013` | adversarial | M11, M6 | Example (domain: Retail Sales) | Restore knowledge snapshot taken at `acl_epoch=4` onto a system where `north_mgr` was revoked at `acl_epoch=7`. | Restore preserves `auth_acl.sqlite` at `epoch=7`; `north_mgr` cannot access data post-restore — Source: hand |
| `PUB-RACE-014` | adversarial | M5 | Example (domain: IT Helpdesk Tickets) | Concurrent `schtasks` and `APScheduler` triggers fire simultaneously while source truncates mid-read (`complete_snapshot=false`). | Single-active-run lock prevents race (`1` run); partial read aborts with `0` pruned and watermark unchanged — Source: hand |
