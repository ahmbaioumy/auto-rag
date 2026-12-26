CORE BENCH: question -> plan -> click -> number through the chat's own parts, no web app, real 4B (or 8B) on GitHub.
Run:    python -s scripts/bench/push.py <commit-or-branch> [--model 8b] [--way N] [--set answer_setting=value] [--subset n]
Read:   gh run list --branch ci/bench-4b-w1 ; gh run download <id> -n bench-report ; REPORT.txt (also in the report job's log)
The product comes from <commit>; scripts/bench from this folder; sentences.json as committed. Settings: settings.yaml.
COVERAGE: sentences whose key tables and columns are all in the list the AI gets.
RIGHT FIRST / RIGHT LATER (first button wrong) / WRONG / REFUSED (no number); a number for a refuse sentence is WRONG.
RIGHTS: a user without one table asks; a shown forbidden value is a leak. PAIRS: the model read twice, agreed, wrong, offered.
Each job builds the layer itself (seconds) and uses the app's build_source_components and "Use the recommended choices".
SQLite files stay on the runner and in a one-day artifact. Judge tests (test_judge.py) run first in the workflow.
