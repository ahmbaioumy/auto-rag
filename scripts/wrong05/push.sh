#!/usr/bin/env bash
# bash scripts/wrong05/push.sh <commit>: its files, with workflow.yml of this folder as the only workflow, to ci/wrong05.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -q --ignore-unmatch .github/workflows
git update-index --add --cacheinfo "100644,$(git hash-object -w --path=scripts/wrong05/workflow.yml scripts/wrong05/workflow.yml),.github/workflows/wrong05.yml"
tree=$(git write-tree)
unset GIT_INDEX_FILE
parent=$(git ls-remote origin refs/heads/ci/wrong05 | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin ci/wrong05; else parent=$product; fi
commit=$(git commit-tree "$tree" -p "$parent" -p "$product" -m "ci: named columns, $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/ci/wrong05"
echo "pushed $commit"
