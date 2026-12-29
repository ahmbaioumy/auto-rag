#!/usr/bin/env bash
# meanings31: the named tests of one commit on GitHub.   bash scripts/meanings31/push.sh <commit>  -> ci/meanings31-named
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
branch=ci/meanings31-named
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent="$product"; fi
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -f -q --ignore-unmatch .github/workflows
workflow=$(git hash-object -w scripts/meanings31/named.workflow.yml)
git update-index --add --cacheinfo "100644,$workflow,.github/workflows/named.yml"
tree=$(git write-tree)
unset GIT_INDEX_FILE
commit=$(git commit-tree "$tree" -p "$parent" -p "$product" -m "ci: meanings31 named tests of $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch"
