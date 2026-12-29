#!/usr/bin/env bash
# bash scripts/dialog31/push.sh <commit> [4b|8b]: its files, with workflow.yml of this folder as the only workflow.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
model=${2:-4b}
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -q --ignore-unmatch .github/workflows
git update-index --add --cacheinfo "100644,$(git hash-object -w --path=scripts/dialog31/workflow.yml scripts/dialog31/workflow.yml),.github/workflows/dialog31.yml"
git update-index --add --cacheinfo "100644,$(echo "$model" | git hash-object -w --stdin),scripts/dialog31/model.txt"
tree=$(git write-tree)
unset GIT_INDEX_FILE
branch=ci/dialog31-$model
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent=$product; fi
commit=$(git commit-tree "$tree" -p "$parent" -p "$product" -m "ci: dialog31 $model, $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch"
