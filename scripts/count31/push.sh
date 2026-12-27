#!/usr/bin/env bash
# count31: named tests + the personal check (person13's invented databases) on GitHub.
#   bash scripts/count31/push.sh <commit> <commit before>      -> ci/join3-named-count31
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
before=$(git rev-parse --verify "$2^{commit}")
branch="ci/join3-named-count31${3:+-$3}"
person=ci/person6-2
git fetch -q origin "$person"
person=$(git rev-parse FETCH_HEAD)
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent="$before"; fi
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -f -q --ignore-unmatch .github/workflows
git ls-tree -r "$person" scripts/person6 | while read -r mode _ blob path; do git update-index --add --cacheinfo "$mode,$blob,$path"; done
workflow=$(sed "s/BEFORE/$before/" scripts/count31/named.workflow.yml | git hash-object -w --stdin)
git update-index --add --cacheinfo "100644,$workflow,.github/workflows/named.yml"
tree=$(git write-tree)
unset GIT_INDEX_FILE
commit=$(git commit-tree "$tree" -p "$parent" -p "$before" -m "ci: count31 named and personal check of $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch"
