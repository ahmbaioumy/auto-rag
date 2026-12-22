# G3 EXIT STAMP — PASS (2026-12-22)
Status: **G3 CLOSED 2026-12-22.** CI run `51026100229` (job `g1-synthetic`, attempt 1, no rerun) was green on commit `769022d` (`wo-g3-waitfix-evidence-15-stamp`): `Ran 1105 tests ... OK (skipped=3)`, then pytest 7 passed, kit tests 124 OK, `KIT_CHECK_OK`.
The 3 skipped CI tests (the CI log prints only the count `skipped=3`, not the names; names below are derived from the skip conditions in the test code for the CI unittest list and the CI environment, not read from the log): (1) `test_c3_company_api.TestC3Group2TruststoreWiring.test_standard_user_not_admin` (GitHub runners run as Administrator; the standard-user proof comes from this PC); (2) `test_live_sql_proof.TestLiveSqlProofAndIsolation.test_prove_g1_live_sql_not_configured_exits_zero_and_skips` (`AUTORAG_LIVE_SQL` not set on CI: no live SQL Server); (3) `test_g2_fixture_static.TestG2LiveReadOnly.test_autorag_ro_is_read_only_on_g2_db` (class needs `AUTORAG_LIVE_SQL=1`). `test_native_tools` (sqlcmd) would also skip if sqlcmd is missing on the runner; the log does not show which of these three-or-four applied. All are live-DB or standard-user checks that this PC covers (G1/G2/G3 evidence).
(Original stamp text follows; the "closes on" wording below is now fulfilled.)
Previous status line: G3 EXIT PASS - closes on the green CI, at the first attempt, of commit `wo-g3-waitfix-evidence-15-stamp`.
The `2b0e2ac` stamp was not effective: CI `50957616683` failed (intermittent live-reader lock wait). G3 closes on the green CI, at the first attempt, of the new final commit. A green rerun does not count.
Judge: Opus (PM), pre-approved by top PM on the conditions below. Plan + start stamp: WO-G3-KNOW-STAMP.md.
Evidence commit: `wo-g3-waitfix-evidence-15-stamp` (this commit), on top of `9677e57` and `c5e288f` (both test-only). Code changes since `848899b`: only `autorag/tests/test_g3_store.py` (`b5caf36`, `9677e57`, `c5e288f`). CI of this commit is not known at stamp time. Earlier run `50948770317` for `0ea8a52` (`success`) and the failed run `50957616683` for `2b0e2ac` are history, not closing evidence (cancelled run `50921878454` is NOT evidence).
Gate verdict: `PROJECT_HQ/WORK_ORDERS/g3_evidence/proof_g3_knowledge.json` `"result": "PASS"`; all 4 parts (`metrics`, `lifecycle`, `live`, `repeat`) `standard_user=true`, `ci_elevated=false`. The standard-user proof comes from this PC (Medium integrity, `GITHUB_ACTIONS` unset), NOT from CI; CI-elevated parts are never gate evidence (`ci_elevated` rule, `aa1a3b8`; aggregate rejects `ci_elevated=true` or `standard_user≠true`). `finalize`/`verify`/`final_scan` prove only checksums + leak scan, not the gate.
Result challenge coverage: GPT Astra challenge 3 HOLDS (`run-G3-astra-challenge3`, scope up to `a739f6f`) + agy Neon audit PASS of the later CI fix `aa1a3b8` (`run-G3-cifix-aud1`) + agy Neon audit PASS of the test-only lock fix `b5caf36` (`run-G3-testfix-audit`) + agy Neon read-only checks of the evidence-15 wait fix (two missed tests, then a hole in the overlap proof: both fixed in `9677e57` / `c5e288f`; table of which file version each proof run used: PASS). No engine code changed since the challenged commit: `git diff --stat a739f6f..c5e288f -- autorag/engine` = `(empty)`.
Wait fix (test-only; full table and result files in G3-EVIDENCE.md section 6):
- On the configured 30 s wait now: the six `_run` kill tests, mixed generation, `gc_001`, `holder_killed`, the store open in `lock_002`. Refusal and time-out tests keep their short wait.
- Mixed-generation test: each publish is held before the meta commit until one whole read has finished.
- Every one of the 10 changed tests has 20/20 under load; some of those runs used earlier file versions (why that is valid: section 6).
- Longest waits under load: reader 9.59 s, publish 17.33 s (8 readers, heavy load, earlier file version); stop limit 20 s. On the final file: publish up to 8.95 s (8 readers, one run, no load), reader up to 6.73 s (one run, no load).
- Final file: full module 130 tests + 56 subtests passed; mutations M1-M4 caught.
Known limits (BACKLOG, not blocking):
- The concurrent mixed-generation test does not deterministically catch a reader that re-reads the active pointer per file (`atom_001` covers that single-threaded; the information-only run survived) or meta switched before the folder is complete. A step-5 hold test is a BINDING G9 S-B tests-first item.
- Kill tests do not require `seen` to be non-empty; `gc_002` alone does not prove pin protection; 8-reader publish up to 17.33 s is the G9 S-B reader-wait target. G3 test freeze: new test ideas go to the G9 S-B list.
- Writer wait under heavy reader load: worst 10.3 s (8 readers tight loop), 1.3 s realistic, 20/20 at 1.81 s max under combined load; no writer-fairness guarantee — fairness + a clear timeout message are BINDING G9 S-B items.
- BL-G3-04: source hashes depend on Windows line endings; a fresh checkout may report `stale_revision` on `--part all`.
- BL-G3-09: reused JUnit files are recorded at inventory time.
- BL-G3-11: some core files are not hash-bound.
- BL-G3-12..15: `finalize` does not require `standard_user`; `"offline": null` raises (fails closed); `test_g3_proof` not in CI unittest list; `test_c3_company_api` skips standard-user check on elevated CI.
Diff `848899b..0ea8a52 --stat` (54 files changed, 4822 insertions(+), 18 deletions(-); only `autorag/tests/test_g3_store.py | 23 +-` is code/test, all other 53 files are docs/evidence under `PROJECT_HQ/`):
```text
 PROJECT_HQ/03_PHASES_AND_STATUS.md                 |   2 +-
 PROJECT_HQ/BACKLOG.md                              |   5 +-
 PROJECT_HQ/README.md                               |   2 +-
 PROJECT_HQ/WORK_ORDERS/G3-EVIDENCE.md              |  13 +-
 .../G6-DEP-EVIDENCE/g6_wheel_manifest.json         | 706 +++++++++++++++++++++
 .../WORK_ORDERS/G6-DEP-EVIDENCE/licence_table.md   |  99 +++
 .../G6-DEP-EVIDENCE/network_entry_points.md        |  85 +++
 .../WORK_ORDERS/G6-DEP-EVIDENCE/step1_hashes.py    | 210 ++++++
 .../G6-DEP-EVIDENCE/step1_publisher_hashes.py      |  78 +++
 .../WORK_ORDERS/G6-DEP-EVIDENCE/step2_extra.py     |  63 ++
 .../G6-DEP-EVIDENCE/step2_extract_details.py       |  80 +++
 .../G6-DEP-EVIDENCE/step2_licences_scan.py         |  65 ++
 .../G6-DEP-EVIDENCE/step3_network_scan.py          |  96 +++
 .../G6-DEP-EVIDENCE/step4_pe_imports.py            | 180 ++++++
 .../WORK_ORDERS/G6-DEP-EVIDENCE/vcpp_dll_audit.md  |  53 ++
 .../G6-DEP-EVIDENCE/vcpp_redist_source.md          |  51 ++
 .../WORK_ORDERS/G7G8G10-PLANVERIFY2-REPORT.md      |  87 +++
 PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-STAMP.md         |  26 +
 PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v1.md       |   2 +-
 PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md       | 103 +++
 PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v3.md       | 134 ++++
 PROJECT_HQ/WORK_ORDERS/WO-G6-DOCS-STAMP.md         |  12 +
 PROJECT_HQ/WORK_ORDERS/WO-G6-DOCS-plan-v2.1.md     | 219 +++++++
 PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-STAMP.md         |  27 +
 PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md       |  99 +++
 PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v3.md       | 141 ++++
 PROJECT_HQ/WORK_ORDERS/WO-G8-UI-STAMP.md           |  27 +
 PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md         | 111 ++++
 PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v3.md         | 158 +++++
 PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-STAMP.md          |  10 +-
 PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-plan-v2.md        |  10 +-
 PROJECT_HQ/WORK_ORDERS/g3_evidence/SHA256SUMS.txt  |   2 +-
 .../WORK_ORDERS/g3_evidence/test_inventory.json    |   4 +-
 .../WORK_ORDERS/run-G3-testfix-audit/final.txt     |  35 +
 .../WORK_ORDERS/run-G3-testfix-audit/result.json   | 333 ++++++++++
 .../WORK_ORDERS/run-G3-testfix-runner/final.txt    | 117 ++++
 .../WORK_ORDERS/run-G3-testfix-runner/result.json  | 330 ++++++++++
 .../WORK_ORDERS/run-G3-testfix-runner2/final.txt   |  76 +++
 .../WORK_ORDERS/run-G3-testfix-runner2/result.json | 332 ++++++++++
 .../WORK_ORDERS/run-G6-neon-verbatim/final.txt     |  38 ++
 .../WORK_ORDERS/run-G6-neon-verbatim/result.json   |  31 +
 .../run-G6-sol-dep-v21/attempt-1/final.txt         | 198 ++++++
 .../run-G6-sol-dep-v21/attempt-1/result.json       |  25 +
 .../run-G6-sol-recheck2/attempt-1/final.txt        |  58 ++
 .../run-G6-sol-recheck2/attempt-1/result.json      |  27 +
 .../WORK_ORDERS/run-G6-sol-recheck3b/final.txt     |  46 ++
 .../WORK_ORDERS/run-G6-sol-recheck3b/result.json   |  27 +
 PROJECT_HQ/WORK_ORDERS/run-G6-undo-test/final.txt  |  24 +
 .../WORK_ORDERS/run-G6-undo-test/result.json       |  26 +
 .../WORK_ORDERS/run-G7G8G10-v3verify-hyd/final.txt |  56 ++
 .../run-G7G8G10-v3verify-hyd/result.json           |  31 +
 .../WORK_ORDERS/run-v3-recheck-hyd2/final.txt      |  16 +
 .../WORK_ORDERS/run-v3-recheck-hyd2/result.json    |  31 +
 autorag/tests/test_g3_store.py                     |  23 +-
```
Next: G5 merge after Astra result challenge; G4/G6/G9 in their worktrees.

## Addendum 2026-12-22 (top PM rulings after the closing CI)
- CI history: the rerun (attempt 2) of `50957616683` was CANCELLED and is "rerun, not used"; the first failure stays in the evidence (2 of the last 4 runs failed on the same cause). Closing evidence = run `51026100229`, attempt 1, on `769022d`.
- Mutation M4 (mixed generations) was added; a surviving mutation means no push. Test file frozen at `c5e288f`. M4 and both named limits are in the evidence; the information-only pointer variant is accepted.
- Named limits (also G9 S-B items): writer waits grow with readers (worst 10.3 s, tight loop, 8 readers); `recover()` lets a raw "database is locked" escape on timeout (G9: plain refusal message on commit-lock timeout); no writer-fairness guarantee (G9: bounded fair writer access at C+Q load).
- BINDING G9 S-B1 tests-first: the step-5 hold (after commit) mixed-generation test comes before any `knowledge_store.py` change. S-B1 exit also runs the full G3 proof set with the held pin (G3 evidence untouched).
- G3 lock-test follow-up (agy worker): `G3-EVIDENCE.md` hash table for `test_g3_store.py` + the lock diagnosis numbers; order inventory -> finalize -> verify -> final_scan last; no proof-part rerun unless a bound file changed; a non-Sonnet auditor (Neon/Hydrogen) confirms no engine file changed.
- G3 proofs ran on the python staging as it was; G3 proofs are not reopened (staging `__pycache__` clean-up only after the G3 push, between test slots, list first).
