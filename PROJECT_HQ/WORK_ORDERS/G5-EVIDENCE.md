# WO-G5-REFRESH — Gate Evidence (Gate Fix Round 1)

- **Worktree / Branch / Code Commit:** `C:\Users\lenovo\Desktop\Auto_RAG-g5` · `g5-build` · `0c47b1b` (`wo-g5-fix1`)
- **Prior Commits:** `28764eb` (`wo-g5-s2`), `ba7280e` (`wo-g5-s1`)
- **Kit Restamp:** `MANIFEST.sha256` = `d64ef1ca9f5637f5a3f0473c987905a0370b8639ca35f05f3606f54a14b799b`, `AutoRAG_v6.4_Agent_Kit.zip` = `4950d6ac767f4a157cb77fc07cbb090c88a46a2bfa2becb73913bdd980a2dd84` (`249` members)

## Database Roles & Boundary (No Credentials Stored)

- **Harness Writer (TEST HARNESS ONLY):** `sqlcmd -S lpc:.\SQLEXPRESS -E` (Windows integrated auth). It is an external test-harness tool (not product code and not wrapped by product `socket_guard`). It creates dedicated dummy database `AutoRAG_G5_Test`, `dbo.g5_synthetic_facts`, and `dbo.g5_synthetic_acl`, executes synthetic mutations (`INSERT`/`UPDATE`/`DELETE`/above-cap rows/ACL `GRANT`/`REVOKE`/`DENY SELECT`), and drops `AutoRAG_G5_Test` in `finally:`.
- **Production Read-Only Connector:** `ReadOnlySqlConnector.for_sql_server(...)` authenticating as `autorag_ro` (`db_datareader` + `SELECT` on `dbo.g5_synthetic_facts` and `dbo.g5_synthetic_acl`, password read at runtime from OS keyring `autorag-sql`) over TLS-in-TDS via `LoopbackForwarder` and `EgressGuard`.

## Exact Proof Command & Verbatim Final Line

```powershell
$env:PYTHONPATH="C:\Users\lenovo\Desktop\Auto_RAG-g5"; C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\python.exe -B -m autorag.proofs.prove_g5_refresh
```

Verbatim final line (exit code `0`):

```text
G5_REFRESH_PROOF_PASS sql_steps=7 freshness=6 acl_checks=3 completeness=4 crash_replays=3 scheduler_runs=3 leakscan=clean
```

## Gate Fix Round 1 Coverage (F1–F17)

- **F1 (Empty/all-optional-blocked source selection):** `AclStore.check` denies empty `resource_ids`; `AnswerOrchestrator` refuses empty or all-optional-blocked sets without retrieval.
- **F2 (Cache re-validation & binding):** `CacheIdentity` binds `mode`, `approved_sources`, `mask_enabled`, and `hidden_names_key`; cache hits re-validate current freshness for every contributing source.
- **F3 (`latest` refused per OD-05):** `DefaultFreshnessPolicy.evaluate` always refuses `FreshnessMode.LATEST` with `MSG-REF-01`; `live_confirmed` caller boolean removed; `G5-REFRESH-CONTRACT.md` updated.
- **F4 (Post-check revoke race):** `AclStore.coordination_lock()` serializes ACL mutations with `AnswerOrchestrator` release/cache-commit compare-and-verify (`on_after_final_check` hook tested).
- **F5 (Masking):** `privacy.mask_customer_data` (default `true`) masks answer text, `evidence_ids`, and `historical_label` on both miss and cache-hit paths; weaker-policy cache hits are prevented.
- **F6 (SQL capture truncation):** `RefreshCoordinator.capture_sql_keyset` uses keyset pagination with `lookahead_rows=1` (`limit+1`); live SQLEXPRESS dataset above cap returns `INCOMPLETE` with zero publication/prune and unchanged watermark.
- **F7 (Whole-capture validation):** `RefreshCoordinator._validate_capture` checks pages, `source_id` match, record types, limits, and terminal markers before publication.
- **F8 (Concurrent source refreshes):** `RefreshCoordinator.publish` performs read-merge-commit inside `KnowledgeStore.publish`'s `commit_lock()`, preserving concurrent multi-process source updates.
- **F9 (Immutable capture time):** `SourceCapture.snapshot_at` is persisted with the capture; `None` stays unknown (`MSG-REF-02`).
- **F10 (Single generation pin):** `AnswerOrchestrator` holds one `KnowledgeStore.reader_for(...)` pin across preparation, freshness, cache, and retrieval.
- **F11 (Idempotent replay & kills):** `KnowledgeStore.publish` deduplicates succeeded `run_id` durably via `refresh_run_generations`; real `proc.kill()` verified BEFORE (step 3), AROUND (step 4), and AFTER (step 5) metadata commit.
- **F12 (Production startup/wake entrypoint):** `refresh_scheduler.run_startup_or_wake` wired and tested in fresh processes with persisted missed work and real keyring credential failure (`MSG-ACC-04`) then recovery.
- **F13 (Scheduler pre-run status):** `RefreshScheduler.on_startup_or_wake` persists `stale` (or keeps `blocked`) BEFORE invoking due runners and retains it until success.
- **F14 (Per-source max age & historical label):** `AnswerOrchestrator._resolve_max_age_hours` resolves `refresh.per_source_overrides`, `documents_max_age_hours`, and `sql_max_age_hours`; historical label renders snapshot time AND age (`age=...h`) on every response.
- **F15 (Offline guard):** `EgressGuard.socket_guard.intercept_sockets()` held for full lifetime of parent and every product child process; external connect to `198.51.100.1:443` observed blocked (`EgressBlockedError`).
- **F16 (ACL source propagation):** `dbo.g5_synthetic_acl` mutated via harness and synced via `kr.sync_acl_from_sql` -> warm cache denied (`MSG-ACL-01`); SQL `DENY SELECT` asserts specific permission error.
- **F17 (OWN-10 capture limits):** `refresh_capture.default_max_pages` and `refresh_capture.default_max_records` added to `config.schema.yaml`, `default.yaml`, and `G5-MANUAL-DRAFT.md` with full OWN-10 metadata.

## Affected Tests & Kit Gates

- **`test_g5_acl.py`, `test_g5_refresh.py`:** `42 passed in 108.80s (0:01:48)` (exit code `0`)
- **`test_literal_scan.py`, `test_config.py`, `test_check_kit.py`:** `49 passed, 5 subtests passed in 49.87s` (exit code `0`)
- **`test_g3_store.py`:** `129 passed, 56 subtests passed in 264.38s (0:04:24)` (exit code `0`)
- **Kit Gates:**
  - `restamp_kit.py`: `RESTAMP_OK members=249 zip_sha256=4950d6ac767f4a157cb77fc07cbb090c88a46a2bfa2becb73913bdd980a2dd84`
  - `check_kit.py`: `KIT_CHECK_OK schema_keys=250 locked_keys=22 profiles=2 map_rows=115 doc_refs=415 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"`
  - `build_v64_bundle.py --check`: `V64_CHECK_OK members=249 local_links=99 sha256=4950d6ac767f4a157cb77fc07cbb090c88a46a2bfa2becb73913bdd980a2dd84`

## Offline Guard, Hidden-Name Scan & Dependencies

- **Per-Process Offline Guard:** Active for full lifetime of parent and every product child process; external IP connect observed blocked (`EgressBlockedError`). `sqlcmd` is a test-harness tool only.
- **Hidden-Name Scan (`g3_leakscan`):** `selftest()` `all_planted_found=True`, `clean_control_hits=0`; `g5_evidence/**` scan `total_hits=0`.
- **Dependency Inventory:** `PROJECT_HQ/WORK_ORDERS/g5_evidence/pip_freeze.txt` (LF, SHA-256 recorded in `SHA256SUMS`).
