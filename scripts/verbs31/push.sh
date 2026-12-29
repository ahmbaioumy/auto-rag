#!/usr/bin/env bash
# bash scripts/verbs31/push.sh <commit>: its files, the bench harness of ../verbs31-bench and this folder, with
# workflow.yml as the only workflow, to ci/verbs31-own.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -q --ignore-unmatch .github/workflows
add() { git update-index --add --cacheinfo "100644,$(git hash-object -w --path="$2" "$1"),$2"; }
for f in ../verbs31-bench/scripts/bench/*; do [ -f "$f" ] && add "$f" "scripts/bench/$(basename "$f")"; done
for f in scripts/verbs31/own.py scripts/verbs31/questions.yaml; do add "$f" "$f"; done
add scripts/verbs31/workflow.yml .github/workflows/verbs31.yml
tree=$(git write-tree)
unset GIT_INDEX_FILE
parent=$(git ls-remote origin refs/heads/ci/verbs31-own | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin ci/verbs31-own; else parent=$product; fi
commit=$(git commit-tree "$tree" -p "$parent" -p "$product" -m "ci: verb questions, $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/ci/verbs31-own"
echo "pushed $commit"
