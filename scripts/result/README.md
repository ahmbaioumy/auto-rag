# Result test

Run one tuning fixture in GitHub Actions with `python scripts/result/result_test.py --dataset scripts/result/tuning/chinook --policy no_confirm --out result-output/chinook/no_confirm --reveal`.
`--check-questions` downloads the selected source in the job, runs all own SQL before app startup, and prints only question number/status; empty or invalid SQL ends as `KEY BROKEN`.
The workflow runs each selected database with `no_confirm` and `recommended` at the same time; each job has the configured 20-minute limit. Workflow dispatch accepts another dataset root for the later judging set.

Each dataset folder has `source.yaml` (HTTPS address, licence, SHA-256) and `questions.yaml` (spoken question, own SQL, kind, answerable, allowed period wording, required terms).
Tuning fixtures: 20 questions per database, 17 answerable and 3 not answerable (1 private detail, 2 things the data does not hold); SQL alternatives may be supplied as a list.
`--reveal` is accepted only under `tuning/`; the three fixture databases and questions are public. Workflow dispatch leaves it off for the judging set.
Runner-only `private/full-result.json` holds the question, shown answer, own SQL, and returned key values. The workflow uploads only `result.md` and `result.json`.

Each public result groups RIGHT, WRONG, REFUSED CORRECTLY, REFUSED ALTHOUGH ANSWERABLE, RIGHT BUT NOT NAMED, and FAULT; asked-back is separately counted and then judged after the first button.
The answerable percentage is RIGHT divided by answerable questions. WRONG or FAULT makes the job fail.
The report includes seconds (median and longest), build time, table selections, clicks, policy decisions, page offers, and refusal message IDs/reasons.

| Database | Number | List | Must refuse | Answerable | Not answerable |
| --- | ---: | ---: | ---: | ---: | ---: |
| Chinook | 7 | 10 | 3 | 17 | 3 |
| Northwind | 9 | 8 | 3 | 17 | 3 |
| Sakila | 7 | 10 | 3 | 17 | 3 |

GitHub test file: `scripts/result/test_result_test.py`. App-level outcome validity and source schemas are confirmed by the workflow key-check job.

Any other version, from the CI clone: `bash <app-result worktree>/scripts/result/test_commit.sh <commit or branch> ci/result-<name>`.

Wording runs accept `--wording original|own|short` (default original). Without `--batch` every question runs; `--batch 1`, `2` or `3` takes up to eight. A push to `ci/result-words*` runs original, own and short one after another per database, with the recommended settings only, and the total report pairs the classes by question number.
