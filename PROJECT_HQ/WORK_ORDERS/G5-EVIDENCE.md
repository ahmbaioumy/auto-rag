# WO-G5-REFRESH — Gate Evidence (S2 Closure Proof)

- **Worktree / Branch / Code Commit:** `C:\Users\lenovo\Desktop\Auto_RAG-g5` · `g5-build` · `28764eb` (`wo-g5-s2`)
- **Prior S1 Commit:** `ba7280e` (`wo-g5-s1`)
- **Plan / Stamp:** `PROJECT_HQ/WORK_ORDERS/WO-G5-REFRESH-plan-v2.md` (SHA-256 `7034452510f7587beada33304ed7cdf483e367fb8cc2577457a02683cbd29587`), `PROJECT_HQ/WORK_ORDERS/WO-G5-REFRESH-STAMP.md`
- **Kit Restamp:** `MANIFEST.sha256` = `c3e77e3321546ccfe6b8c5355b5d47d526be7d2107d66749d54bd97ae1bf86c1`, `AutoRAG_v6.4_Agent_Kit.zip` = `a5585418bb1ff098f5ccee8c3c2c31af57f763f7adfedf4c5d6069c945e9cacc` (`249` members)

## Database Roles & Boundary (No Credentials Stored)

- **Harness Writer:** `sqlcmd -S lpc:.\SQLEXPRESS -E` (Windows integrated auth, test harness only). Creates dedicated dummy database `AutoRAG_G5_Test` and synthetic table `dbo.g5_synthetic_facts`, executes synthetic `INSERT`/`UPDATE`/`DELETE`/`GRANT`/`DENY`, and drops `AutoRAG_G5_Test` in `finally:`. Never touches company data or `AutoRAG_G1_Test`.
- **Production Read-Only Connector:** `ReadOnlySqlConnector.for_sql_server(...)` authenticating as `autorag_ro` (`db_datareader` + `SELECT` on `dbo.g5_synthetic_facts`, password read at runtime from OS keyring `autorag-sql`) over TLS-in-TDS via `LoopbackForwarder` and `EgressGuard`.

## Exact Proof Command & Verbatim Final Line

```powershell
$env:PYTHONPATH="."; C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\python.exe -B -m autorag.proofs.prove_g5_refresh
```

Verbatim final line (exit code `0`):

```text
G5_REFRESH_PROOF_PASS sql_mutations=6 freshness=6 acl_concurrency=3 completeness=4 crash_replay=1 scheduler=3 leakscan=clean
```

## Oracle Counts & Integrated Mutation Outcomes

- **Oracle / Proof Category Counts:** `sql_mutations=6`, `freshness=6`, `acl_concurrency=3`, `completeness=4`, `crash_replay=1`, `scheduler=3`.
- **Per-Mutation Outcomes (`AutoRAG_G5_Test..dbo.g5_synthetic_facts` -> `RefreshCoordinator` -> `AnswerOrchestrator`):**
  1. `positive_before_mutation` (gen `1`): expected `Queue Cedar` (`sql-1`) -> observed `Queue Cedar` (`sql-1`)
  2. `insert` (gen `2`): expected `Queue Cedar; Queue Birch` (`sql-1`, `sql-2`) -> observed `Queue Cedar; Queue Birch` (`sql-1`, `sql-2`)
  3. `update` (gen `3`): expected `Queue Maple; Queue Birch` (`sql-1`, `sql-2`) -> observed `Queue Maple; Queue Birch` (`sql-1`, `sql-2`)
  4. `delete` (gen `4`): expected `Queue Maple` (`sql-1`) -> observed `Queue Maple` (`sql-1`)
  5. `grant` (`bob` granted `src_sql_live`): expected `allowed:Queue Maple` (`sql-1`) -> observed `allowed:Queue Maple` (`sql-1`)
  6. `revoke` (`bob` revoked + SQL `DENY SELECT` to `autorag_ro`): expected `MSG-ACL-01 + sql_select_blocked` -> observed `MSG-ACL-01 + sql_select_blocked=True` (`evidence=[]`)
- **Freshness & Denied Outcomes:** `latest_live` allowed; `latest_snapshot_only` refused (`MSG-REF-01`); `historical_exact_4h` allowed & labelled; `historical_over_4h` refused (`MSG-REF-03`); `unknown_age` refused (`MSG-REF-02`); `mixed_source_optional_expired` allowed with `f-1` only.
- **In-Flight ACL & Crash/Completeness/Scheduler:** Concurrent revoke+delete during in-flight `AnswerOrchestrator.answer` refused (`MSG-ACL-02`, zero cache write); pagination truncation, mid-page failure, two-source preservation, complete-empty deletion, real-kill (`proc.kill()`) crash/replay (`gen=1` -> `gen=2`), and `single_pc` `catch_up_on_wake` restart coalescing (`MSG-ACC-04` blocked -> single coalesced run -> persisted `ok`) all verified.

## Affected Tests & Kit Gates

- **Affected Pytest Suite (`test_g5_refresh.py`, `test_g5_acl.py`, `test_literal_scan.py`, `test_check_kit.py`):**
  `43 passed, 5 subtests passed in 62.36s (0:01:02)` (exit code `0`)
- **Kit Gates:**
  - `restamp_kit.py`: `RESTAMP_OK members=249 zip_sha256=a5585418bb1ff098f5ccee8c3c2c31af57f763f7adfedf4c5d6069c945e9cacc`
  - `check_kit.py`: `KIT_CHECK_OK schema_keys=248 locked_keys=22 profiles=2 map_rows=115 doc_refs=415 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"`
  - `build_v64_bundle.py --check`: `V64_CHECK_OK members=249 local_links=99 sha256=a5585418bb1ff098f5ccee8c3c2c31af57f763f7adfedf4c5d6069c945e9cacc`
- **Full Suite CI:** Deferred to private Windows GitHub Actions CI after normal work-branch push (no push performed by builder).

## Offline Guard, Hidden-Name Scan & Dependencies

- **Per-Process Offline Guard:** `EgressGuard` + `socket_guard.intercept_sockets()` active in parent and every child process (`g5_scheduler_cli.py`, crash/recovery child processes); loopback-only (`127.0.0.1`), zero internet egress.
- **Hidden-Name Scan (`g3_leakscan`):** `selftest()` `all_planted_found=True`, `clean_control_hits=0`; `g5_evidence/**` scan `total_hits=0` (zero exemptions).
- **Dependency Inventory:** `PROJECT_HQ/WORK_ORDERS/g5_evidence/pip_freeze.txt` (`57` packages, unchanged; zero new dependencies).

## Backlog, Carried Items & G4 Integration Note

- **Backlog:** Bounded retry policy (`refresh.sql_retries` / `refresh.sql_retry_delay_min` runtime backoff); richer multi-schedule behavior.
- **G5->G8 Carried Item:** Admin UI schedule/age save, persistence after restart, and runtime effect (no settings UI exists yet; owned by G8).
- **G4 Integration Note:** G4 answer-route integration happens at G5 closure after G4 lands; this proof exercises the S0-frozen `AnswerOrchestrator` entrypoint.
