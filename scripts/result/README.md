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

# Loop proof (core list C12)

One command per commit, from the CI clone `.worktrees/ci-loopproof` (branch ci-setup with `loop-proof.workflow.yml`):
`bash ../loopproof/scripts/result/loop_commit.sh <commit or branch> ci/proof-<name>`
The table is the artifact `loop-table` of the run (`gh run download <run> -n loop-table`); pictures and logs are in `loop-loop` and
`loop-ai`. Two jobs side by side (without AI / choose the model and ask with AI), each at most 55 minutes. A row is `works` only
when its step was really done; a row no job reported is `fails`; a wrong number stops its job with question, answer and key.
