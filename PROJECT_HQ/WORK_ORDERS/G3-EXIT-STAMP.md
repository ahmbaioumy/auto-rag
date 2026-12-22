# G3 EXIT STAMP — PASS (2026-12-22)
Status: **G3 EXIT PASS - closes on the green CI, at the first attempt, of commit `wo-g3-waitfix-evidence-15-stamp`**.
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
