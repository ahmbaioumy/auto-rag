# G3 EXIT STAMP — PASS (2026-12-22)
Status: **G3 EXIT PASS — closed when this commit's own CI is green**.
Judge: Opus (PM), pre-approved by top PM on the conditions below. Plan + start stamp: WO-G3-KNOW-STAMP.md.
Evidence commit: `wo-g3-evidence-14-exit-stamp` (this commit, on top of `0ea8a52`; local docs commit `d14243c` also precedes it on `master`). Code changes since `848899b`: only `autorag/tests/test_g3_store.py` (`b5caf36`, test-only lock fix; `git diff --stat 848899b..0ea8a52` quoted below). CI: run `50948770317` for `0ea8a52` (`0ea8a527e035aa435feb7a59c3f139497354bd85`) — `success` (cancelled run `50921878454` is NOT evidence).
Gate verdict: `PROJECT_HQ/WORK_ORDERS/g3_evidence/proof_g3_knowledge.json` `"result": "PASS"`; all 4 parts (`metrics`, `lifecycle`, `live`, `repeat`) `standard_user=true`, `ci_elevated=false`. The standard-user proof comes from this PC (Medium integrity, `GITHUB_ACTIONS` unset), NOT from CI; CI-elevated parts are never gate evidence (`ci_elevated` rule, `aa1a3b8`; aggregate rejects `ci_elevated=true` or `standard_user≠true`). `finalize`/`verify`/`final_scan` prove only checksums + leak scan, not the gate.
Result challenge coverage: GPT Astra challenge 3 HOLDS (`run-G3-astra-challenge3`, scope up to `a739f6f`) + agy Neon audit PASS of the later CI fix `aa1a3b8` (`run-G3-cifix-aud1`) + agy Neon audit PASS of the test-only lock fix `b5caf36` (`run-G3-testfix-audit`). No engine code changed since the challenged commit: `git diff --stat a739f6f..0ea8a52 -- autorag/engine` = `(empty)`.
Known limits (BACKLOG, not blocking):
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
