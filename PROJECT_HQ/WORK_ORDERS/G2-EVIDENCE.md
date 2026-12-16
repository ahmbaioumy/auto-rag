# G2-EVIDENCE: live proof of the structure scan (WO-G2-DISC S5)

Authority: `WO-G2-DISC-STAMP.md` (R1-R19) and PM line "Approved - Opus PM: WO-G2-DISC S5 live proof run, read-only to sources; writes only to evidence files." Tier-F.
Scope: `live_sqlexpress_loopback_g2_discovery` (SQL Server Express on this computer, 127.0.0.1:14330, dummy data only).

## 1. Environment
- Computer: the owner's PC, standard user session, no elevated step in this run.
- Engine: SQL Server Express instance `.\SQLEXPRESS`, loopback only (listener shown in section 4, check g).
- Stores used: `AutoRAG_G2_Discovery` (the new dummy store, 23 tables, 945 rows) and `AutoRAG_G1_Test` (7 tables, 423 rows). 20 databases on the instance, same before and after.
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
The run did: before snapshots (both stores) -> structure scan, join evidence and report of `AutoRAG_G2_Discovery` -> same for `AutoRAG_G1_Test` -> SQLite base and renamed variants through the same pipeline -> one write attempt through the connector, plus raw write and denied-column attempts on a read-only session -> after snapshots and comparison -> leak scan -> files written.

## 3. Evidence files (`PROJECT_HQ/WORK_ORDERS/g2_evidence/`)
- `proof_g2_discovery.json` (PASS/FAIL per check, counts only, no values)
- `g2_live_discovery_report.html`, `g2_live_discovery_snapshot.json` (report of the G2 store)
- `g1_db_discovery_report.html`, `g1_db_discovery_snapshot.json` (report of the G1 store)
- `AutoRAG_G2_Discovery_before_snapshot.json`, `..._after_snapshot.json`, `AutoRAG_G1_Test_before_snapshot.json`, `..._after_snapshot.json`
- `autorag/tests/fixtures/g2_sqlserver_catalog_golden.json` (catalog rows, object metadata only; used by the CI test `test_g2_catalog_golden`)

## 4. D9 checks (a)-(g)
Quoted from `proof_g2_discovery.json` (timestamp_utc 2026-12-16T05:08:57Z). Overall status **PASS**.

| Check | What | Result | Quoted output |
|---|---|---|---|
| (a) | Coverage vs the answer key (`*_sqlserver` fields win) | PASS | found: tables 21, columns 70, primary_keys 20, row_counts 21, foreign_keys 11, views 3, view_definitions 2, procedures 1, comments 7, sensitive_columns 9. covered_by_blind_spot: comments 18 (missing_comment), denied_columns 1 (column_not_readable), primary_keys 1 (table_without_primary_key), view_definitions 1 (view_definition_unreadable). missing {} , silent_miss_count 0. Standing visibility item present true. All expected blind-spot types present. Hidden tables (app_users, ops_scratch) in report: none. SQLite variant coverage also PASS. |
| (b) | Renamed variant, name-blind | PASS | renamed_labels_equal_base_labels true, labels_differ_for [], renamed_pairs_wrong [], renamed_silent_miss_count 0 |
| (c) | Zero sensitive values in outputs | PASS | fixture_sensitive_values_scanned 1500 (ASCII and Arabic-Indic forms), values_skipped_below_min_length 10, leak_count 0, secret_leak_count 0, golden_rows_hits 0. Zero hits in report_html, report_json, audit_db, logs, stdout, stderr. |
| (d) | Designed pair labels | PASS | designed_wrong [] (not_trusted_fk and disabled_fk: inferred). other_candidates 941, other_candidates_bad 0, other_verified_proof 0, accepted_not_verified 0, accepted_other_candidates 0. Label counts: verified-proof 8, inferred 5, ambiguous 2, corroboration_needed 163, rejected 783. |
| (e) | Samples | PASS | sample_rows_shown_limit 5, tables_over_limit [], sample_rows_total 100, hidden_columns_in_samples 0, values_needing_more_masking 0 |
| (f) | No mutation | PASS | Both stores: tables_unchanged true, table_diffs [], new_databases [], removed_databases []. Connector write refused: SqlSafetyError (no error number). Raw read-only session: INSERT error 229, UPDATE error 229, denied-column SELECT error 230; probe_table_rows_after 24 (unchanged). |
| (g) | Offline | PASS | non_allowlisted_sockets 0, listener listening_ips ["127.0.0.1"], loopback_only true, target_port 14330, audit_events 815, audit_chain_valid true |
| G1 store | `AutoRAG_G1_Test` scan | PASS | declared_foreign_keys 0, edges_accepted 0, edge labels: corroboration_needed 7, rejected 13 (nothing proven), 7 tables |

Notes:
- "Accepted" in the engine means a verified-proof edge. The proof checks that every accepted edge is verified-proof and that no non-designed candidate is accepted. Nothing was accepted by an admin step (none exists in this scan).
- A table comment that carries an e-mail address (dim_item) is shown masked by the engine ("[hidden]"). The proof accepts either the raw key text or its masked form; the golden file stores the masked form.

## 5. Budget
| Scan | Queries | Wall time (s) |
|---|---|---|
| AutoRAG_G2_Discovery (live) | 181 | 76.5 |
| AutoRAG_G1_Test (live) | 30 | 20.7 |
| SQLite base | 286 | 32.2 |
| SQLite renamed | 286 | 31.8 |

Report sizes (live G2): 21 tables, 3 views, 1 procedure, 961 relationship candidates, 33 blind spots, 7 questions.

## 6. Before / after snapshots
- `AutoRAG_G2_Discovery`: 23 tables, 945 rows, checksums identical before and after.
- `AutoRAG_G1_Test`: 7 tables, 423 rows, checksums identical before and after.
- Database list: 20 before, 20 after, no difference.

## 7. Golden catalog rows
`g2_sqlserver_catalog_golden.json`: objects 25, columns 70, definitions 4, indexes 21, foreign_keys 12, comments 7, row_counts 21. Users, excluded and sensitive-column rows removed; comment text masked. Test `autorag.tests.test_g2_catalog_golden` (6 tests) feeds them through the catalog parser and compares with the key. Written red first (golden file absent: FileNotFoundError), then green after the live capture. No code change in `discovery.py` was needed.

## 8. Teardown and undo (NOT run)
To remove the dummy store and its database user without elevation, the owner (or a worker on request) runs, as the normal Windows login:
```text
autorag_staging\python\python.exe -c "from autorag.testsupport.g2_fixture_driver import run_g2_teardown; print(run_g2_teardown())"
```
which calls `PROJECT_HQ\tools\sql_g2_fixture_db.ps1` with op `teardown` (drops only `AutoRAG_G2_Discovery` and its user). It was not run. `AutoRAG_G1_Test` and the instance settings are untouched.

## 9. Owner report location
The plain-language owner report is `PROJECT_HQ/WORK_ORDERS/g2_evidence/g2_live_discovery_report.html` (open in a browser).

## 10. Quota and review (placeholder for the PM)
- Worker model quota used: PM to fill.
- Auditors (2 seats, or the recorded emergency same-family fallback), rounds (max 3): PM to fill.
- Judge ruling: PM to fill.
