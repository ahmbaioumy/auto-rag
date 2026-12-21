# WO-G5-REFRESH — Gate Evidence (Gate Fix Round 4)

- **Worktree / Branch / Code Commit:** `C:\Users\lenovo\Desktop\Auto_RAG-g5` · `g5-build` · `d4d06d8` (`wo-g5-fix4c`, test-only; product code is as reviewed at `7f0b28e`, `wo-g5-fix4b`)
- **Prior Commits:** `7f0b28e` (`wo-g5-fix4b`), `a659658` (`wo-g5-evidence-5`), `37399a8` (`wo-g5-fix4`), `e246f8e` (`wo-g5-evidence-4`), `58ff3d0` (`wo-g5-fix3`), `80dd13f` (`wo-g5-fix2`), `99cc12c` (`wo-g5-evidence-3`), `fe17b9a` (`wo-g5-evidence-2`), `0c47b1b` (`wo-g5-fix1`), `28764eb` (`wo-g5-s2`), `ba7280e` (`wo-g5-s1`)
- **Kit Restamp:** `MANIFEST.sha256` = `28b30af7a285e7f3f7d68646dd1e8734f91bd1a6df9045524bdbc2694e58775c`, `AutoRAG_v6.4_Agent_Kit.zip` = `13328f9679c5ce7b05b7f50cff49e4b6527337468cf628ea14197d758e6e1bca` (`249` members)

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

## Verify 4 and Current Test State

- **Verify 4 (agy Neon) PASS** on `7f0b28e` (A, B, C closed; no gate-blocking issue): `PROJECT_HQ/WORK_ORDERS/run-G5-verify4/attempt-1/result.json` (main repo).
- **`d4d06d8` (after verify4, test-only):** the customer-field refusal test now warms the cache before the hide-list is removed. With the refusal check temporarily disabled it failed (`1 failed`); restored it passed (`1 passed`) (console output only; no log file was saved). With the check disabled the leak came from a fresh answer, because the cache key includes a hidden-names digest.
- **Counts below:** run on the `d4d06d8` tree, one file per call, all exit `0`. Logs: `PROJECT_HQ/WORK_ORDERS/run-G5-evidence7/` (the Windows account name in temp paths is replaced by `<user>`).
- **Load flakes (PC busy):** the proof failed once on the child-ready wait (`prove_g5_refresh.py:482`) and passed on the first rerun (BL-G5-06 in the `master` backlog; see Proof reruns). Two earlier full runs of `test_g5_refresh.py` had child-process wait timeouts (`3 failed, 55 passed`; `1 failed, 57 passed`; logs `test_g5_refresh_loaded_run1_failed.log`, `test_g5_refresh_loaded_run2_failed.log`) before the clean `58 passed` run.

- **Value check (script):** `PROJECT_HQ/WORK_ORDERS/run-G5-evidence7/evidence_value_check.txt` lists each current value next to the file it was read from.

## Proof reruns

- **Ready-wait limit:** `10.0` seconds, hard-coded at `autorag/proofs/prove_g5_refresh.py:479` (`deadline = time.monotonic() + 10.0`); polled every `0.05` s (`:480-481`), asserted at `:482`.
- **Run 1 failed** (slow child start-up). Full log: `PROJECT_HQ/WORK_ORDERS/run-G5-evidence7/proof_run1_failed.log`.

```text
Traceback (most recent call last):
  File "<frozen runpy>", line 198, in _run_module_as_main
  File "<frozen runpy>", line 88, in _run_code
  File "C:\Users\lenovo\Desktop\Auto_RAG-g5\autorag\proofs\prove_g5_refresh.py", line 632, in <module>
    raise SystemExit(main())
                     ^^^^^^
  File "C:\Users\lenovo\Desktop\Auto_RAG-g5\autorag\proofs\prove_g5_refresh.py", line 617, in main
    report = run_proof(args.out)
             ^^^^^^^^^^^^^^^^^^^
  File "C:\Users\lenovo\Desktop\Auto_RAG-g5\autorag\proofs\prove_g5_refresh.py", line 570, in run_proof
    comp_crash_res = _run_completeness_and_crash(tmp_path)
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\lenovo\Desktop\Auto_RAG-g5\autorag\proofs\prove_g5_refresh.py", line 482, in _run_completeness_and_crash
    assert ready.exists()
           ^^^^^^^^^^^^^^
AssertionError
```

Late child, after the parent's temp store had been removed (error lines from the same log):

```text
FileNotFoundError: [Errno 2] No such file or directory: 'C:\\Users\\lenovo\\AppData\\Local\\Temp\\tmp7bdqay7b\\crash_store_4\\meta.commit.lock'
autorag.engine.knowledge_store.StoreRefusedError: The saved knowledge could not finish this action, so nothing was changed. Try again; if it happens again, ask your support contact.
sqlite3.OperationalError: unable to open database file
```

- **Run 2 passed** (`run-G5-evidence7/proof_run2_pass.log`):

```text
G5_REFRESH_PROOF_PASS sql_steps=7 freshness=6 acl_checks=3 completeness=4 crash_replays=3 scheduler_runs=3 leakscan=clean
```

## Gate Fix Round 4

- **A (Fail-closed by field classification):** `knowledge_refresh.py` (`_source_has_customer_fields`, `_resolve_hidden_names`) now loads `sensitive.build_policy` (`autorag/engine/sensitive.py` + `autorag/config/g1_config.yaml` `sensitive_floor` + `discovery.ColumnInfo.sensitive` / `knowledge_import.hidden_names`) and checks whether the answer's source has any field classified as customer/personal data. When `privacy.mask_customer_data` is ON and any customer/personal field is present, a missing, unreadable, or empty hide-list refuses `MSG-PRV-01` (including on the cache-hit path), whether or not `hidden_names.json` was listed in `manifest.json` before. A source with zero customer/personal fields may answer without a hide-list. Unreadable classification refuses `MSG-PRV-01`. Tests: `test_new_source_with_customer_field_no_hidelist_refused_incl_cache_hit`, `test_source_with_zero_customer_fields_no_hidelist_answers`, `test_classification_unreadable_refused`.
- **B (Publish must not drop privacy files):** `knowledge_store.py` (`_read_active_file`) + `knowledge_refresh.py` (`_merge_under_lock`, `RefreshCoordinator.publish`) + `refresh_contract.py` (`PublicationResult.message_id`) fail closed when the active generation's `manifest.json` lists `hidden_names.json` or `snapshot.json` and the file is missing or unreadable: no new generation is published, prior generation stays active, `refresh_runs` records `failed`, and `PublicationResult` returns `published=False` with `message_id="MSG-PRV-01"`. Test: `test_publish_fails_closed_when_privacy_file_missing_from_active_gen`.
- **C (`bind_named_params` literal `%` escaping):** `sql_connector.py` (`bind_named_params`) escapes literal `%` as `%%` in copied SQL segments so `pytds` dict formatting (`operation % params`) preserves `LIKE '%a%'`, modulo `%`, and literal `'%(v)s'`. Tests: `test_bind_named_params_escapes_percent_in_code_and_literals`, `test_bind_named_params_like_and_literal_percent_sqlexpress` (live SQLEXPRESS dummy DB).
- **Affected suites & proof (all exit 0):**
  - `test_g5_acl.py`: `9 passed in 36.06s`
  - `test_g5_refresh.py`: `58 passed in 322.20s (0:05:22)`
  - `test_sql_connector.py`: `18 passed, 5 subtests passed in 41.86s`
  - `test_sql_guard.py`: `21 passed, 87 subtests passed in 108.22s (0:01:48)`
  - `test_g3_store.py`: `129 passed, 56 subtests passed in 230.51s (0:03:50)`
  - `test_literal_scan.py`: `4 passed in 3.60s`
  - `test_config.py`: `32 passed in 32.25s`
  - `test_check_kit.py`: `13 passed, 5 subtests passed in 0.71s`
  - `-m autorag.proofs.prove_g5_refresh`: `G5_REFRESH_PROOF_PASS sql_steps=7 freshness=6 acl_checks=3 completeness=4 crash_replays=3 scheduler_runs=3 leakscan=clean`
- **No kit files changed:** no restamp required.

## Gate Fix Round 3 Closure (F5 hide-list, SQL binding)

> Earlier round (rev `58ff3d0`): counts and line numbers below are superseded by "Verify 4 and Current Test State" and the Round 4 counts.

- **F5 (OWN-17 fail-closed hide-list):** the refresh publish merge (`knowledge_refresh.py`, `_merge_under_lock`) now copies `snapshot.json` and `hidden_names.json` from the active generation into every new generation. `_resolve_hidden_names` refuses (`MSG-PRV-01`) when the generation manifest lists either file and it is missing or unreadable, on the miss and cache-hit paths. A generation with no hide-list file in its manifest has no pack names (unchanged behaviour). Tests: `test_pack_only_hidden_name_stays_masked_after_refresh`, `test_missing_hidden_names_file_refuses_incl_cache_hit` (both failed on `99cc12c`).
- **SQL binding (security):** `sql_connector.bind_named_params` replaces the regex. It copies quoted literals, `"..."`/`[...]` identifiers, `--` and nested `/* */` comments byte for byte and rewrites `:name` only in code text; values are never put into SQL text. Tests: `test_bind_named_params_leaves_literals_comments_brackets_unchanged` (8 cases), `test_bind_named_params_binds_code_text_only`, `test_sql_injection_value_returns_no_extra_rows_sqlexpress` (live dummy DB, injection value `' OR 1=1--` returns no rows); all failed on `99cc12c`. The 125-row keyset paging test still passes.
- **Affected suites (exit 0):** `test_g5_acl` 9 passed; `test_g5_refresh` 50 passed; `test_sql_connector` 18 passed; `test_sql_guard` 21 passed; `test_g3_store` 129 passed; `test_literal_scan` 4 passed; `test_config` 32 passed; `test_check_kit` 13 passed. No kit file changed, so no restamp.

## Gate Fix Round 2 Closure (F5, F6, OWN-10)

> Earlier round (rev `80dd13f`): line numbers below refer to that revision, not to the current files.

- **F5 (Privacy / OWN-17 fail-closed):** `AnswerOrchestrator._resolve_hidden_names` (`knowledge_refresh.py:579`) always loads configured/pack hidden names when `privacy.mask_customer_data=true`, regardless of caller `hidden_names`, and refuses with `MSG-PRV-01` on any load failure (`knowledge_refresh.py:637`). `AnswerOrchestrator._mask_outputs` (`knowledge_refresh.py:743`) no longer short-circuits when `hidden_names` is empty. `test_masking_all_outputs_and_cache_policy_isolation` and `test_masking_load_failure_fails_closed` verify both masking-by-default and fail-closed refusal.
- **F6 (SQL capture truncation):** `RefreshCoordinator.capture_sql_keyset` (`knowledge_refresh.py:362`) clamps `eff_page_size` to `sources.max_rows_per_query - lookahead_rows`, fails closed as `INCOMPLETE` if `max_uncapped_page < 1` or if `len(rows) >= connector_cap` without a lookahead row, and `TdsReadOnlyExecutor._execute` (`sql_connector.py:400`) binds `:param` placeholders for `pytds`. `test_sql_keyset_pagination_clamps_to_connector_cap_sqlexpress` verifies 125 rows on live SQLEXPRESS with `max_rows_per_query=100` and `default_sql_page_size=100` completes via 2-page keyset pagination.
- **OWN-10 (Single source of truth for capture limits):** `refresh_capture.{default_max_pages,default_max_records,default_sql_page_size,lookahead_rows}` removed from `g1_config.yaml`, `default_sql_page_size` and `lookahead_rows` added to `config.schema.yaml`, `default.yaml`, and `G5-MANUAL-DRAFT.md`, and `RefreshCoordinator` reads all four limits at runtime from `ConfigService.load()`. Verified by `test_capture_limits_own10_schema_metadata`, `test_capture_limits_no_g1_config_duplicate`, and `test_capture_limits_admin_setting_controls_runtime`.

## Gate Fix Round 1 Coverage (F1–F17)

> Earlier round (rev `0c47b1b`): later rounds supersede it where they differ.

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

- **Affected suites (tree `d4d06d8`, one file per call):** `284` tests passed across the 8 files listed under Gate Fix Round 4 (sum of the per-file logs; no combined run at this revision).
- **Kit gates, run at `wo-g5-evidence-7` (read-only):**
  - `check_kit.py`: `KIT_CHECK_OK schema_keys=252 locked_keys=22 profiles=2 map_rows=115 doc_refs=415 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"`
  - `build_v64_bundle.py --check`: `V64_CHECK_OK members=249 local_links=99 sha256=13328f9679c5ce7b05b7f50cff49e4b6527337468cf628ea14197d758e6e1bca`
- **Earlier round (rev `80dd13f`, last kit change; `restamp_kit.py` not rerun), superseded by the two lines above:** `RESTAMP_OK members=249 zip_sha256=13328f9679c5ce7b05b7f50cff49e4b6527337468cf628ea14197d758e6e1bca`; combined six-file run `225 passed in 375.23s (0:06:15)`.

## Offline Guard, Hidden-Name Scan & Dependencies

- **Per-Process Offline Guard:** Active for full lifetime of parent and every product child process; external IP connect observed blocked (`EgressBlockedError`). `sqlcmd` is a test-harness tool only.
- **Hidden-Name Scan (`g3_leakscan`):** `selftest()` `all_planted_found=True`, `clean_control_hits=0`; `g5_evidence/**` scan `total_hits=0`.
- **Dependency Inventory:** `PROJECT_HQ/WORK_ORDERS/g5_evidence/pip_freeze.txt` (LF, SHA-256 recorded in `SHA256SUMS`).
