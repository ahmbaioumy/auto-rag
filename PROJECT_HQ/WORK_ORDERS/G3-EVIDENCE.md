# G3-EVIDENCE: live proof of the knowledge layer (WO-G3-KNOW S6)

Tested revision: HEAD `b60b59d` (`docs-hybrid-rule-and-plan-v1`; CI fix code commit `aa1a3b8`). Every proof part file records HEAD and the SHA-256 of each bound source file (`run_info.revision`); `--part all` refuses a part whose bound hashes differ from the files on disk.
CI parts are never gate evidence (ci_elevated rule, aa1a3b8).
Authority: `WO-G3-KNOW-S6-DESIGN.md` (scout design + the 10 plan-challenge amendments, PM-accepted 2026-12-19). Scope: synthetic fixture and the committed live G2 snapshot file; the proof opens no SQL Server connection (the guard refuses it and the proof records that it did).

## 1. Environment
- Standard user session (recorded per proof process, check `offline_guards`: `standard_user: true`, no elevation).
- Python: `autorag_staging\python\python.exe` (3.12), `PYTHONPATH` = repo root, no new dependency (pip freeze before = after, section 5).
- Every proof process (including each of the six publisher children and each recovery child) installs the offline guard first: sockets, the SQL connector and `discovery.scan` are refused; the proof records the refusal as measured, not assumed. Guard scope: this Python process only.

## 2. Proof commands (exact; each in the foreground, under the part cap of 540 s)
```text
python -m autorag.proofs.prove_g3_knowledge --part metrics     -> PASS, 12 checks, 19 s (18.84 s)
python -m autorag.proofs.prove_g3_knowledge --part lifecycle   -> PASS, 27 checks, 237 s (236.926 s)
python -m autorag.proofs.prove_g3_knowledge --part live        -> PASS, 11 checks, 73 s (73.37 s)
python -m autorag.proofs.prove_g3_knowledge --part repeat      -> PASS, 9 checks, 116 s (116.455 s)
python -m autorag.proofs.prove_g3_knowledge --part inventory --run <label|exit|junit|command> ...   -> PASS, 15 suites, 2,683 test records (1,248 passed testcases + subtests; 13 skipped; skipped/failed cases never count toward coverage)
python -m autorag.proofs.prove_g3_knowledge --part all         -> PASS, no problems
python -m autorag.proofs.prove_g3_knowledge --part finalize    -> PASS, 0 files with hits
python -m autorag.proofs.prove_g3_knowledge --part verify      -> PASS, 17 listed, 0 mismatched
python -m autorag.proofs.prove_g3_knowledge --part final_scan  -> read-only, run last (see REPORT.md)
```

## 3. Evidence files (`PROJECT_HQ/WORK_ORDERS/g3_evidence/`, LF-only UTF-8 without byte-order mark)
- `proof_part_metrics|lifecycle|live|repeat.json`: one file per part: every check with its numbers, the expected check ids, phase seconds, revision binding.
- `proof_g3_knowledge.json`: the aggregate (joins the four parts; missing, failed, stale or over-cap part = FAIL).
- `resolve_vectors.json` (17 vectors, key and oracle compared), `rollback.json`, `crash_inject.json` (six real process kills), `gen1_manifest.json`, `gen2_manifest.json`, `live_gen_manifest.json`, `live_import_summary.json`.
- `knowledge_report_gen1.html`, `knowledge_report_gen2.html`, `knowledge_report_live_g2.html`: the rendered knowledge reports.
- `test_inventory.json`: every pytest run (label, command, exit code, counts, junit file) and the tests that carry each amendment.
- `hidden_scan.json`: the hidden-name scan attestation (counts only) and the planted-leak self-test.
- `SHA256SUMS.txt`: checksums of every file above except itself. Its own SHA-256: `3d4a22d38dd952b7d21377d88336f1f38153c06e36c67a933755e92caa2fd6cc`. This markdown file is scanned for hidden names but is not checksummed (it quotes the checksums: not circular).
- Permitted volatile fields: only the `run_info` block (generated time, seconds, revision). The `repeat` part rebuilds both generations and the live generation in separate roots and compares payload files, manifests and reports byte for byte; no further field is excluded.

## 4. Results in numbers
- Metrics: 9 of 9 CORE-METRIC-02-G3 cases equal the frozen key and the independent oracle SQL on the same data (6 numeric cases compared three ways; CORE-METRIC-01 value 170675 equal in product, oracle, key and kit). Items come from published generation 1 (56 items). Refusals ran 0 SQL statements.
- Lifecycle: generations 1 and 2 verified; 17 of 17 resolve vectors; 18 asks compared with the oracle per generation, 0 mismatches; property loop 300 of 300 rounds, seed 20261219, 0 mismatches (outcomes: 127 resolved, 56 refused, 88 unknown, 29 expired or not yet effective).
- Six real publisher kills (one process per step, parent terminates after the readiness handshake, fresh process recovers): active generations `[1,1,1,1,2,2]`; concurrent reader observations 179, 179, 189, 179, 191, 191 (all nonzero), never a mixed generation; per-step staging and orphan cleanup as expected.
- Rollback: full-answer bytes of gen1 after rollback equal gen1 before gen2; gen1 and gen2 differ; roll forward equals gen2; the next publish is v003 with v002 intact; corrupt active is refused; corrupt candidate is skipped; no valid candidate is refused with the active generation unchanged.
- Reports: gen1 476 items, gen2 477 items, live 981 items; every item has a row, no item without a matching row; 2 untraceable items per generation shown as "cannot be traced" and never returned as current.
- Live G2 snapshot: 961 input edges, 961 stored and matched, 0 rejected, 0 with a hidden endpoint; 21 of 21 positive resolution controls resolved, 394 of 394 negative controls refused, 0 winners outside the independent eligibility set.
- Hidden names: the importer set is a subset of the independently enumerated set (fixture 3 of 8, live 11 of 14, 0 unexplained); every evidence file and this markdown scanned in 6 representations with 0 hits (counts in `hidden_scan.json` and the final read-only scan); the planted-leak self-test finds every planted kind and the clean control has 0 hits. The two fixture reports are rendered from a sanitized fixture copy because ordinary WFM words collide with hidden column names of the separate live dummy database; this is a cross-source collision, not a leak. The scan has no exemptions.
- Offline: guards active and measured in every proof process; dependency inventory unchanged in every part (59 distributions).

## 5. Other gates (commands and results are in REPORT.md)
Full pytest in parts (all 44 test modules, including the SQL tests), oracle tests, literal scan of the proof files, `check_kit.py` -> `KIT_CHECK_OK`, `build_v64_bundle.py --check` -> `V64_CHECK_OK`, pip freeze before/after equal.
- T-SQL flake note: cause not established; query-time resets would fail a configured CI run (`BL-G3-06`).
- `sql_trio_other` was rerun outside the GPT sandbox (registry access denied there).

### Reused test results
| Group | JUnit Path | Commit | Test Module SHA-256 at `b60b59d` |
| :--- | :--- | :--- | :--- |
| `proof` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence11/junit/test_g3_proof.xml` | `b60b59d` | `test_g3_proof.py`: `a3ab1f63cafba7c3aa3ca8242d60fa6eed90c5f1454cf2c43d39720e2a5eeb59` |
| `definition` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence3/junit/definition.xml` | `6ff0b3c` | `test_g3_definition.py`: `97a0a4002760a3cd827055f83f73af9ee3a41cb89c24a27f37a1b46e37f59075` |
| `metrics_heavy` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence11/junit/metrics_heavy.xml` | `b60b59d` | `test_g3_metrics.py`: `b46b71ee78aa63d10eaaf95df7dc321e12f06ce7204e70a26395523863d00698` |
| `metrics_rest` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence11/junit/metrics_rest.xml` | `b60b59d` | `test_g3_metrics.py`: `b46b71ee78aa63d10eaaf95df7dc321e12f06ce7204e70a26395523863d00698` |
| `resolve_report` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence3/junit/resolve_report.xml` | `6ff0b3c` | `test_g3_report.py`: `733d86638ec41fdb6c632149d29c55db4acd5c5965e2a5e777fbd7827482614d`<br>`test_g3_resolve.py`: `843356a15bef637ca1b6dd47025db010aabbc95e9fc5094ac04b060ca81666dd` |
| `import_model` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence14/junit/import_model.xml` | `0ea8a52` | `test_g3_import.py`: `e58da11ccfc722c93aecc66118e832d5345c336935b09d644fe02bbd189302d6`<br>`test_g3_model.py`: `8568c40ecfb1e054b245cd13151a826abb2ef1319aabd89ad0abb77764a8c92f` |
| `formula` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence3/junit/formula.xml` | `6ff0b3c` | `test_g3_formula.py`: `e5b5c818895411391fa3be772da6cf4a5d5689dc7da1a98796b831474f250f12` |
| `store` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence15/junit/store.xml` | `c5e288f` | `test_g3_store.py`: `eaef00ee72591d4b66dbf55a82629d8d3aa5251b55bc911fe3349ce0cba8fe7a` |
| `oracle_fixture` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence3/junit/oracle_fixture.xml` | `6ff0b3c` | `test_g3_fixture.py`: `12070d8a2916b63d0ad4dde5d09f7d988b710e63a510681fd08be79aa17f3a56`<br>`test_g3_oracle.py`: `cc0809f7de14ddb2437eec2e57b8de19cc8f7fb09c28a6f09f3c03614c2dc885` |
| `tsql_parity` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence3/junit/tsql_parity.xml` | `6ff0b3c` | `test_g3_tsql_parity.py`: `47e780957f05b5f2b4b59708619c3ec3dbfc03052a0cce1c1a276608013b57d0` |
| `g2_report` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence14/junit/g2_report.xml` | `0ea8a52` | `test_g2_report.py`: `4dfd16f7db033c7f7dc987ddea1cf15e3b0609d24a7c2bc250ca52664e1d4e53` |
| `g2_other` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence14/junit/g2_other.xml` | `0ea8a52` | `test_g2_catalog_golden.py`: `8bdffcd4a9bc1b6734de063a995ddfa336dc9911447c86179717089cd45083fa`<br>`test_g2_discovery.py`: `37083f998e790a763a68477a42914d74c45cc4f97c815c8ac2a51f8c01f93688`<br>`test_g2_fixture_static.py`: `7fe03d63147cdc4383f1f2cd20dbdb6e2e0a95a0b1c176677cad12f33477b0eb`<br>`test_g2_join_evidence.py`: `4535b3aa191892b0a9aa748d01030ab6d8baadbb93d7f35d511a0c97a94034af`<br>`test_g2_sensitive.py`: `5c1d103409b6a2fccb740b6b6f7631a0e0ce137d8d8881f48f5dbfd69b63a49c` |
| `other1` | `PROJECT_HQ/WORK_ORDERS/run-G3-evidence14/junit/other1.xml` | `0ea8a52` | `test_c3_company_api.py`: `ebfd0269bad1f1fec558ea86a5d11c52bb6cb56e0f1c35cb99c642549fa9ef7f`<br>`test_check_kit.py`: `079872214a0e819d946aa6d2c41f467e8d3a84b5547246d0e433f869463f4680`<br>`test_ci_workflow.py`: `93e2f5454ecf397fce5476a58ed7b4c650c94f3c1cc4d1e79675743210335487`<br>`test_config.py`: `f812e2efb2c74fa4e877b4fd7b3f6532bd40a46432eb6158aa32f16d1f3f145b`<br>`test_core_purity.py`: `10d32698f5323beada563deec53fa52c98ff238cf9bfef22fd302dbb28693586`<br>`test_egress_and_audit.py`: `de6734234cd3c35c796edc1ff5958b167c587bb638313fb66930e21521ec980d`<br>`test_engine_import_guard.py`: `8b2528729a5a75d69c548e55c5825619c3028fb84a5ff5bbe68d075c4b402bc5`<br>`test_literal_scan.py`: `5c046efb7e8110fafb31e0567def00d137313b0505922e829bfb8299c3bdb4f8`<br>`test_live_sql_proof.py`: `d5e5db3b048a45184ae85c8ea563934638d1e5b3375a3ec241bbaebf7d000075`<br>`test_llm_loopback.py`: `70e8249b1ba5b3e7ce09893ccdf9a3f7f8fd91730e97719d2021c4897b6ad644` |
| `other2` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence8/junit/other2.xml` | `6ff0b3c` | `test_manifest.py`: `c2ff1659fd0a6f819b3f1cb7eb6cdf84467ccf21830ded2be670a7bfa36af512`<br>`test_model_adapter.py`: `3bb1ba63c6e236f922cda6bea7c1affc9fe99b5b01d739f004627c1d3a1acfa9`<br>`test_native_tools.py`: `a966fb2ae5ed0f2172e88d49f581102c0ecb7b01beeb8ba7a895a8e084788871`<br>`test_off_fwd_016.py`: `50123b6126bccfdb8b0491099fe1be1cde058688a4ad8a6698ac98a87d6ff537`<br>`test_oi35_pytds_tls.py`: `4752b40bc21140295040df69325dffc8e51bf9ad543b09d30b1d33631a541560`<br>`test_pack_validator.py`: `cd24bc55aad214b10f6555d723199c8b5df4b9dbd80dec5417062a201b4033cc`<br>`test_pc_inventory.py`: `332cd957830433b63022795918edcd2497fac666330dae75c6c67e86252ae79f`<br>`test_proof_paths.py`: `6cd4f068bcb1483047c46dfaa8ff184923d1c7d2b89f7de04d039cf156ef9ec4`<br>`test_pub_feas_023.py`: `311a1467d19625600b49adaa934f29aa7e94b905a67ecc573782de90305c1f0d` |
| `sql_trio_other` | `PROJECT_HQ/WORK_ORDERS/run-G3-S6-evidence9/junit/sql_trio_other.xml` | `a7d8ed0` | `test_sql_connector.py`: `73bf0b0c82309d122adfb74f00468e82b9e386828b08530590f3f3d00496cb59`<br>`test_sql_fixture_behavior.py`: `dd67dec9636000e28970bf6e93b12971f5e32d934ffea8f1ce759e508d0a1036`<br>`test_sql_fixture_static.py`: `d6354c041ea9f11f3ccc35bea10dbd01600e7c9c74ba8bdcd094a60290a22d5e`<br>`test_sql_guard.py`: `4a68d84e46e0d6f16139dbba59c97b17e417d272fc18955d0c2240db95c67616`<br>`test_tds_tls_getters.py`: `41cb8b7e1810142850d59e019314a25651357a75f700b825c4e2c2b68b873d90`<br>`test_vertical_slice.py`: `c804cd2a6bf1a611a95ad78238c7f12e120dabe7c0b2208340df8e5921c01c39`<br>`test_zero_egress.py`: `d739a9ef8685c204ddd319f595ef526afc65a0c53346c4cdb14d4c7027c01eba` |

## 6. Lock wait diagnosis (2026-12-22)
- Verdict A: writer starvation against the test's own 1 s limit (old `test_g3_store.py:58`), not a product defect.
- Product setting: `knowledge.commit_lock_wait_sec = 30`.
- Observed waits: worst seen 10.3 s with 8 readers in a tight loop; 1.3 s at realistic rates.
- Fix (test-only, `b5caf36`): live-reader kill/recover tests read the configured wait (`knowledge.commit_lock_wait_sec`) + new 8-reader recovery test (`test_kill_5_recovery_succeeds_with_8_readers_at_the_product_lock_wait`).
- Proof: 20/20 PASS under combined load (4 CPU + 4 fsync), max 1.81 s (`PROJECT_HQ/WORK_ORDERS/run-G3-testfix-runner/result.json` and `PROJECT_HQ/WORK_ORDERS/run-G3-testfix-runner2/result.json`); full module 130 tests OK.
- Audit: agy Neon PASS (`PROJECT_HQ/WORK_ORDERS/run-G3-testfix-audit/result.json`).
- KNOWN LIMIT: no fairness guarantee for writers under heavy reader load — fairness + a clear timeout message are binding G9 S-B items.

### Second lock-wait failure and wait fix (evidence 15, 2026-12-22)
- The `2b0e2ac` stamp was not effective: CI `50957616683` failed (intermittent live-reader lock wait) in `test_a_reader_never_sees_a_mixed_generation_during_clean_publishes`: a live reader against the test class's 1 s wait, "database is locked", busy refusal. `b5caf36` had covered only the kill/recover `_run` path. A green rerun does not count.
- Fix, test-only (`9677e57`, `c5e288f`; only `autorag/tests/test_g3_store.py`; no engine or config change, no retry, no skip, no weaker assertion):
  - shared helper `StoreCase.use_product_lock_wait()` reads `knowledge.commit_lock_wait_sec` (30) from the real config; used by `_run`, the mixed-generation test, `gc_001` and `holder_killed`;
  - `lock_002`: each starter opens the store with the configured wait, then uses 1 s for the lock race, so the loser still has to time out;
  - mixed generation: each publish is held at the existing `kill_hook` point (step 4, before the meta commit) until one whole read has started and finished;
  - `gc_001`: the two 30 s waits are now asserted.
- A second, different defect of the test was found while proving the fix: the mixed-generation test could finish all publishes before its reader completed one read (19/20 under load, `AssertionError: 0 not greater than 0`, no lock error; the fix above was already active). It was a start-up race, not a lock wait; the hold at step 4 removes it.
- Tests competing for the store with a wait of 1 s or less, and the verdict:
  - must succeed, now on the configured wait: the six `_run` kill tests, mixed generation, `gc_001`, `holder_killed`, the store open in `lock_002`;
  - must time out, unchanged: the lock race in `lock_002`, `a_live_lock_makes_the_second_starter_wait_then_refuse`, `busy_publish_releases_the_os_lock`, `pin_gc_and_publish_refuse_sqlite_contention`, `plain_reads_and_helpers_refuse`, `a_live_holder_whose_record_looks_dead`;
  - no live competitor, unchanged: the re-acquire child after a failed takeover, `release_while_another_starter_waits`, the single-threaded tests in `test_g3_resolve.py` and `test_g3_report.py`; `many_threads` already uses 60 s.

#### Proof per test (files in `PROJECT_HQ/WORK_ORDERS/run-G3-evidence15/results/`)
Load: heavy = 4 CPU busy loops + 4 fsync writers, normal priority (8 logical cores); light = 2 CPU busy loops + 1 fsync writer, everything below normal. Publish call = whole `publish()` including lock waits; in the final runs the test's own hold is subtracted (longest hold 9.42 s). Stop limit 20 s.

| Test | Result file | Load | File version | Pass | Max reader pin / unpin (s) | Max publish call (s) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `kill_2` | `earlier-V1-heavy-res-B.json` | heavy | V1 | 20/20 | 0.34 / 0.33 | 1.41 |
| `kill_2` | `earlier-V5-light-partial.json` | light | V5 | 20/20 | 3.22 / 0.38 | 3.08 |
| `kill_3` | `earlier-V1-heavy-res-B.json` | heavy | V1 | 20/20 | 0.50 / 0.33 | 1.58 |
| `kill_3` | `earlier-V5-light-partial.json` | light | V5 | 20/20 | 1.19 / 0.77 | 2.80 |
| `kill_4 with reader` | `earlier-V1-heavy-res-B.json` | heavy | V1 | 20/20 | 0.45 / 0.31 | 1.64 |
| `kill_4 with reader` | `earlier-V5-light-partial.json` | light | V5 | 20/20 | 0.73 / 3.89 | 2.05 |
| `kill_5` | `earlier-V2-heavy-res-C.json` | heavy | V2 | 20/20 | 0.36 / 0.77 | 1.94 |
| `kill_6` | `earlier-V2-heavy-res-C.json` | heavy | V2 | 20/20 | 0.30 / 0.28 | 1.94 |
| `kill_5, 8 readers` | `earlier-V2-heavy-res-C.json` | heavy | V2 | 20/20 | 9.09 / 9.59 | 17.33 |
| `holder_killed` | `earlier-V3-heavy-res-D.json` | heavy | V3 | 20/20 | not measured | not measured |
| `lock_002` | `earlier-V3-heavy-res-D.json` | heavy | V3 (inferred) | 20/20 | not measured | not measured |
| `mixed generation` | `final-c5e288f-state.json`, `final-c5e288f-load-20x.log` | light | final | 20/20 | 3.12 / 1.36 | 6.12 |
| `gc_001` | `final-c5e288f-state.json`, `final-c5e288f-load-20x.log` | light | final | 20/20 | 1.48 / 1.44 | 2.64 |
| `lock_002` | `final-c5e288f-state.json`, `final-c5e288f-load-20x.log` | light | final | 20/20 | not measured | not measured |

All 10 changed tests also passed once each with no load on the final file (`final-c5e288f-once.log`).

File versions (SHA-256 of `test_g3_store.py`):
- V1 `046df7cee1c2df7ddc24bd24c0bf98b0d13b5962aaccdd55901bd5380425b2fd` (not committed)
- V2 `fb5483b4b157d824c6f463a0eadeb2fd1abf95e0b56186e0c88be07ead518304` (not committed)
- V3 `27adaed7cd9f0da28722cf5e98577389f835f2fc44121d1192fa2bd29239a4e6` (not committed)
- V5 `f465a7ffa8b802aec03f077084ab5af57a71adac13fe133e5c1ea87f857c7238` (= `9677e57`)
- final `eaef00ee72591d4b66dbf55a82629d8d3aa5251b55bc911fe3349ce0cba8fe7a` (= `c5e288f`)

**Some 20x runs were made on earlier versions of the test file.** Why they count: for `kill_2` to `kill_6`, the 8-reader test and `holder_killed`, the test body and every shared helper it uses are unchanged from that version to `c5e288f`; the only difference in shared code is the new optional reader arguments in `_reader_loop`, which these tests do not pass, so that path does not run. `lock_002` did change between V2 and V3 and its V3 attribution is inferred, not recorded, so it was run 20x again on the final file. Only the V5 and final runs recorded the file hash at run time; V1 to V3 were rebuilt from `2b0e2ac` with the same edits, and the rebuild reproduces the recorded hashes of `2b0e2ac`, `9677e57` and `c5e288f`. Table check by agy Neon (read-only): pass, with the `lock_002` caveat above.

#### Full module and mutations on the final file
- Full `test_g3_store.py`, no load: 130 tests and 56 subtests passed (`run-G3-evidence15/junit/store.xml`).
- Mutations, patched inside the test process only (`final-c5e288f-mutations.log`, which prints the expected assertion and the matched line). The same tests passed unmutated first; a runtime or setup error would have counted as invalid.
  - M1, OS lock acquire does nothing: caught by `a_live_lock_...` ("must not hold a live lock") and `many_threads_...` ((4, 20) != (1, 20)).
  - M2, no pin row is kept: caught by `gc_001` ([1, 2, 3] != [2, 3]).
  - M3, the pin is dropped before the reader body: caught by `gc_001` (same assertion).
  - M4, the reader takes the newest folder mid-read: caught by the mixed-generation test (`hashes_ok=False`).
  - `gc_002` passed under M2 and M3: on its own it does not prove pin protection (to the G9 S-B list).

#### Known limits of these tests
The frozen concurrent test holds each publish before the meta commit. It does **not** deterministically catch:
1. a reader that re-reads the active pointer (meta) for each file: the pointer does not move while the publish is held. `test_atom_001_the_generation_view_check_can_fail_a_reader_that_resolves_files_through_the_active_pointer` covers this style single-threaded. The information-only run of this variant SURVIVED (`final-c5e288f-info.log`);
2. meta switched before the new version folder is complete: there is no hold inside that window.

A hold test at step 5 (after the meta commit) is a BINDING G9 S-B tests-first item. Also: the kill tests do not require `seen` to be non-empty (coverage weakness); the 8-reader publish of up to 17.33 s (heavy load) goes to G9 S-B as the reader-wait target. G3 test freeze: no further G3 test ideas; they go to the G9 S-B list.
