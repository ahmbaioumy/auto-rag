#!/usr/bin/env bash
# privacy36: every column of the invented databases, closed or open and why, before and after, on GitHub.
#   bash scripts/privacy36/push.sh <commit> <commit before> <folder of the hunt2 data>    -> ci/privacy36-causes
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
product=$(git rev-parse --verify "$1^{commit}")
before=$(git rev-parse --verify "$2^{commit}")
data=$3
branch=ci/privacy36-causes
git fetch -q origin ci/person6-2
person=$(git rev-parse FETCH_HEAD)
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent="$before"; fi
index=$(mktemp -u)
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -f -q --ignore-unmatch .github/workflows
git ls-tree -r "$person" scripts/person6 | while read -r mode _ blob path; do git update-index --add --cacheinfo "$mode,$blob,$path"; done
add() { git update-index --add --cacheinfo "100644,$(git hash-object -w "$1"),$2"; }
for f in contactcentre/make.py contactcentre/settings.json ivrdata/make.py examdata2/make.py; do add "$data/$f" "scripts/privacy36/data/$f"; done
add scripts/privacy36/causes.py scripts/privacy36/causes.py
workflow=$(sed "s/BEFORE/$before/" scripts/privacy36/causes.workflow.yml | git hash-object -w --stdin)
git update-index --add --cacheinfo "100644,$workflow,.github/workflows/causes.yml"
tree=$(git write-tree)
unset GIT_INDEX_FILE
commit=$(git commit-tree "$tree" -p "$parent" -p "$before" -m "ci: privacy36 columns of $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch"
