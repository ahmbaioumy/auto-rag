#!/usr/bin/env bash
# bash scripts/sqlserver/push.sh <commit> [branch suffix]: <commit>'s files with the SQL Server proof as the only workflow,
# to ci/sqlon31-<suffix>. Same private-index way as scripts/corecheck/push.sh: no checkout, never force.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
branch="ci/sqlon31-${2:-1}"
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent=$(git rev-parse origin/master); fi
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -q --ignore-unmatch .github/workflows
git update-index --add --cacheinfo "100644,$(git rev-parse "$product:.github/workflows/sqlserver.yml"),.github/workflows/sqlserver.yml"
tree=$(git write-tree)
unset GIT_INDEX_FILE
commit=$(git commit-tree "$tree" -p "$parent" -m "ci: SQL Server proof of $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch"
