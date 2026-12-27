#!/usr/bin/env bash
# One command: the core check on a joined tree.   bash scripts/corecheck/push.sh <commit> [branch suffix, default 1]
# Pushes <commit>'s files, with this folder's check as the only workflow, to ci/corecheck-<suffix>; the run's summary
# artifact (table.md) says GREEN or RED. Made with a private index: no checkout. DRY=1 builds the commit and does not push.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
branch="ci/corecheck-${2:-1}"
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent=$(git rev-parse origin/master); fi
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -q --ignore-unmatch .github/workflows scripts/corecheck
for f in scripts/corecheck/run.py scripts/corecheck/names.py scripts/corecheck/questions.yaml scripts/corecheck/push.sh .github/workflows/corecheck.yml; do
  git update-index --add --cacheinfo "100644,$(git hash-object -w --path="$f" "$f"),$f"
done
tree=$(git write-tree)
unset GIT_INDEX_FILE
commit=$(git commit-tree "$tree" -p "$parent" -m "ci: core check of $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
if [ -n "${DRY:-}" ]; then echo "$commit"; exit 0; fi
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch; report: gh run list --branch $branch, then gh run download <id> -n corecheck-summary"
