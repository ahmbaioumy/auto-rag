# G2-EVIDENCE: live proof of the structure scan (WO-G2-DISC S5)

Base commit: `acab979` (S5). This file and the files below were refreshed by the commit `wo-g2-disc-step-8` ("this commit"): the live proof was re-run after the S8 hardening (ruling R23). Earlier refresh: `wo-g2-disc-step-5-fix1` (R21, S5 audit round 1).
Authority: `WO-G2-DISC-STAMP.md` (R1-R19, R21-R23) and PM line "Approved - Opus PM: WO-G2-DISC S5 live proof run, read-only to sources; writes only to evidence files." Tier-F.
Scope: `live_sqlexpress_loopback_g2_discovery` (SQL Server Express on this computer, 127.0.0.1:14330, dummy data only).

## 1. Environment
- Computer: the owner's PC, standard user session, no elevated step in this run.
- Engine: SQL Server Express instance `.\SQLEXPRESS`, loopback only (listener shown in section 4, check g).
- Stores used: `AutoRAG_G2_Discovery` (the new dummy store, 23 tables, 945 rows) and `AutoRAG_G1_Test` (7 tables, 423 rows). 20 databases on the instance (19 snapshotted, tempdb excluded), same before and after.
- Login: `autorag_ro` (read-only), password read from the OS keyring service `autorag-sql`. It is never printed, logged or stored in the repo.
- Python: `autorag_staging\python\python.exe`, `PYTHONPATH` = repo root. No new dependency.
- Settings: the proof overlay `autorag/proofs/live_sql_proof_overrides.yaml` (only the proof script loads it); `auto_build.excluded_tables` = [ops_scratch], `auth.users_table` = app_users, `max_candidate_pairs` 2000, `max_discovery_queries` 5000 (from the answer key `config_for_tests`).
- All socket use runs inside the egress guard with only 127.0.0.1:14330 allowed.

## 2. Commands run (exact)
```text
set AUTORAG_LIVE_SQL=1
set PYTHONPATH=<repo root>
autorag_staging\python\python.exe -m autorag.proofs.prove_g2_discovery
```
Full console output of that run (the script prints one line; every detail goes to the evidence files):
```text
{"status": "PASS", "evidence_scope": "live_sqlexpress_loopback_g2_discovery"}
exit=0
```
The run did: before snapshot (every database on the instance except tempdb) -> structure scan, join evidence and report of `AutoRAG_G2_Discovery` -> same for `AutoRAG_G1_Test` -> SQLite base and renamed variants through the same pipeline -> one write attempt through the connector, plus raw write and denied-column attempts on a read-only session -> after snapshot and comparison -> leak scan -> files written.

## 3. Evidence files (`PROJECT_HQ/WORK_ORDERS/g2_evidence/`)
- `proof_g2_discovery.json` (PASS/FAIL per check, counts only, no values)
- `g2_live_discovery_report.html`, `g2_live_discovery_snapshot.json` (report of the G2 store)
- `g1_db_discovery_report.html`, `g1_db_discovery_snapshot.json` (report of the G1 store)
- `all_databases_before_snapshot.json`, `all_databases_after_snapshot.json` (every database except tempdb: user tables with object id, row count and checksum; names are exact, Arabic names included)
- `autorag/tests/fixtures/g2_sqlserver_catalog_golden.json` (catalog rows, object metadata only; used by the CI test `test_g2_catalog_golden`)

## 4. D9 checks (a)-(g)
Quoted from `proof_g2_discovery.json` (timestamp_utc 2026-12-16T06:57:21Z). Overall status **PASS**.

| Check | What | Result | Quoted output |
|---|---|---|---|
| (a) | Coverage vs the answer key (`*_sqlserver` fields win) | PASS | found: tables 21, columns 70, primary_keys 20, row_counts 21, foreign_keys 11, views 3, view_definitions 2, procedures 1, comments 7, sensitive_columns 9. covered_by_blind_spot: comments 18 (missing_comment), denied_columns 1 (column_not_readable), primary_keys 1 (table_without_primary_key), view_definitions 1 (view_definition_unreadable). missing {} , silent_miss_count 0. Standing visibility item present true. All expected blind-spot types present. Hidden tables (app_users, ops_scratch) in report: none. SQLite variant coverage also PASS. external_comparison: the proof reads the key, the engine never does; four grep tests prove it (test_g2_discovery.py:994 `test_engine_never_reads_the_answer_key`, test_g2_fixture_static.py:792 `test_engine_never_reads_answer_key`, test_g2_report.py:699 `test_modules_never_read_the_answer_key_or_fixtures`, test_g2_join_evidence.py:997 `test_module_never_reads_the_answer_key_or_fixtures`). The table comment with an e-mail address is accepted only in its masked form. |
| (b) | Renamed variant, name-blind | PASS | renamed_labels_equal_base_labels true, labels_differ_for [], renamed_pairs_wrong [], renamed_silent_miss_count 0. The renamed-variant run is SQLite only (no renamed SQL Server store exists). |
| (c) | Zero sensitive values in outputs | PASS | fixture_sensitive_values_scanned 1501 (ASCII and Arabic-Indic forms, plus the sensitive part of the dim_item comment: comment_sensitive_parts_scanned 1), values_skipped_below_min_length 10, leak_count 0, secret_leak_count 0, golden_rows_hits 0. Zero hits in report_html, report_json, g1_report_html, g1_report_json, audit_db, logs (root log level DEBUG during the run), stdout, stderr. |
| (d) | Designed pair labels | PASS | designed_wrong [] (not_trusted_fk and disabled_fk: inferred). other_candidates 941, other_candidates_bad 0, other_verified_proof 0, accepted_not_verified 0, accepted_other_candidates 0. Label counts: verified-proof 8, inferred 5, ambiguous 2, corroboration_needed 163, rejected 783. |
| (e) | Samples | PASS | Every column on the key's sensitive list is also treated as hidden. sample_rows_shown_limit 5, tables_over_limit [], sample_rows_total 100, hidden_columns_in_samples 0, values_needing_more_masking 0 |
| (f) | No mutation | PASS | All 19 databases except tempdb (169 user tables): unchanged true, diffs [], new_databases [], removed_databases [], unreadable [] (nothing skipped). Connector write refused: SqlSafetyError only (any other error class would fail the check). Raw read-only session: INSERT error 229, UPDATE error 229, denied-column SELECT error 230; probe_table_rows_after 24 (unchanged). |
| (g) | Offline | PASS | non_allowlisted_sockets 0, listener listening_ips ["127.0.0.1"], loopback_only true, target_port 14330, audit_events 815, audit_chain_valid true |
| G1 store | `AutoRAG_G1_Test` scan | PASS | declared_foreign_keys 0, edges_accepted 0, edge labels: corroboration_needed 7, rejected 13 (nothing proven), 7 tables. Why 13 are `rejected` and not `corroboration_needed` as the plan expected: the data shows the pair does not join (inclusion 0.0 to 0.0175: "almost none of the values match", e.g. a quantity column against dim_date.date_id), so the engine labels it `rejected`, which is stricter than the plan's expectation and still guesses nothing; the proof accepts exactly these two labels and zero accepted edges. |

Notes:
- "Accepted" in the engine means a verified-proof edge. The proof checks that every accepted edge is verified-proof and that no non-designed candidate is accepted. Nothing was accepted by an admin step (none exists in this scan).
- A table comment that carries an e-mail address (dim_item) is shown masked by the engine ("[hidden]"). The proof accepts either the raw key text or its masked form; the golden file stores the masked form.

## 5. Budget
| Scan | Queries | Wall time (s) |
|---|---|---|
| AutoRAG_G2_Discovery (live) | 181 | 96.2 |
| AutoRAG_G1_Test (live) | 30 | 27.2 |
| SQLite base | 286 | 42.8 |
| SQLite renamed | 286 | 43.4 |

Report sizes (live G2): 21 tables, 3 views, 1 procedure, 961 relationship candidates, 33 blind spots, 7 questions.

## 6. Before / after snapshots (D9 f, A14, ruling R21)
- Every database in `sys.databases` except tempdb is snapshotted before and after: 19 databases, 169 user tables, 1,244,158 rows in total (user tables only; system-shipped tables are not counted). The store list (20 names) is identical before and after.
- `AutoRAG_G2_Discovery`: 23 tables, 945 rows. `AutoRAG_G1_Test`: 7 tables, 423 rows. All 19 databases: row counts and checksums identical before and after.
- Could not be read: none (0 databases, 0 tables). A database or table that cannot be read would be listed with its reason, and a change in that list fails the check.
- The snapshot runs as the owner's Windows login (read only, `SELECT COUNT_BIG(*)` and `CHECKSUM_AGG(BINARY_CHECKSUM(*))`); the proof's `autorag_ro` login never needed access to the other databases.
- Names are written as ASCII-escaped JSON and read back exactly: the Arabic table name in `AutoRAG_G1_Test` shows with no `?`, and tables are compared by schema, name and object id.
- Known limit (m11): `CHECKSUM_AGG(BINARY_CHECKSUM(*))` skips text, ntext, image and xml columns and can collide, so a change confined to those columns, or a rare collision, would not show. Accepted on dummy data.

## 7. Golden catalog rows
`g2_sqlserver_catalog_golden.json`: objects 25, columns 70, definitions 4, indexes 21, foreign_keys 12, comments 7, row_counts 21. Users, excluded and sensitive-column rows removed; comment text masked. Test `autorag.tests.test_g2_catalog_golden` (18 tests) feeds them through the catalog parser and compares with the key. Written red first (golden file absent: FileNotFoundError), then green after the live capture. No code change in `discovery.py` was needed.

## 8. Teardown and undo (NOT run)
To remove the dummy store and its database user without elevation, the owner (or a worker on request) runs, as the normal Windows login:
```text
autorag_staging\python\python.exe -c "from autorag.testsupport.g2_fixture_driver import run_g2_teardown; print(run_g2_teardown())"
```
which calls `PROJECT_HQ\tools\sql_g2_fixture_db.ps1` with op `teardown` (drops only `AutoRAG_G2_Discovery` and its user). It was not run. `AutoRAG_G1_Test` and the instance settings are untouched.

## 9. Owner report location
The plain-language owner report is `PROJECT_HQ/WORK_ORDERS/g2_evidence/g2_live_discovery_report.html` (open in a browser).

## 10. Fix round 1 (this commit)
Findings M1, m1-m9 and m11 of the S5 audit round 1 were fixed in `wo-g2-disc-step-5-fix1` (base `acab979`); see the worker report for file and line. The golden catalog file is unchanged by the re-run (it is written only when the proof passes).

## 10b. Hardening step S8 (this commit, ruling R23)
The result challenge found four gaps; each was first confirmed by a read-only run and then fixed with a regression test (`autorag/tests/test_g2_report.py`, classes MinMaxMaskingTests, PrivacyFloorTests, NonComparableTypeTests, RouteSearchTests: 24 tests):
- M1: the lowest and highest value of a column is checked once at the source, so the JSON and the HTML show the same masked value.
- M2: name words telephone, tel (whole word only), telno, cellphone, msisdn, contact_no (and number forms) join the locked floor; whole-number floats and decimals are checked as digit strings. Limit: no value pattern for 8-digit mobile numbers (they look like ordinary ids); such columns are caught by name only.
- M3: columns of a kind SQL Server cannot compare (xml, text, ntext, image, geography, geometry, hierarchyid, sql_variant) are counted only, so the rest of the table still profiles and declared links stay usable. SQLite is not affected.
- M4: the two-route search has its own setting `auto_build.max_route_search_steps` (default 10000). When it stops early the report lists a warning and the affected links carry the flag `route_search_stopped`. Declared links with a hidden column still take part in conflict detection (names only).
Re-run result: PASS, same counts as section 4 (labels, 1501 values scanned, 0 leaks, 19 databases and 169 tables unchanged). A first re-run FAILED check (b) (SQLite TEXT columns were wrongly treated as non-comparable); fixed by making the type list per database kind, then re-run to PASS.

## 11. Quota and review
- Exit (2026-12-16): G2 CLOSED, approved by Opus PM; push approved by the owner via the top PM. Full stamp: `WO-G2-DISC-STAMP.md`, section "G2 EXIT STAMP".
- Head ad9fd96; CI run 49752751433 status=completed conclusion=success headSha=ad9fd9696d6c637038cf505e996ca579b5bd0ac0.
- Reviews: S1-S8 audits PASS; result challenge EXIT OK with conditions met (R23, R24).
- Seats: claude-alt Opus as emergency same-family auditor and challenger; every other family limited or blocked per quota.mjs.
- Note: the live proof was last run on 753adb2. R24 (ad9fd96) only lowers acceptance of route-stopped links, which never fired in the evidence (S8 audit).
- OWNER-SQL-02 stays locked; carried list in the stamp.
