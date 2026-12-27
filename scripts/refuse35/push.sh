#!/usr/bin/env bash
# bash scripts/refuse35/push.sh <commit> <hunt|hunt2|named|bench>   product tree + the one check of that name -> ci/*
set -euo pipefail
export MSYS_NO_PATHCONV=1
product=$(git rev-parse --verify "$1^{commit}")
case "$2" in
  hunt)  from=ci/hunt-detail31;  branch=ci/hunt-refuse35;  files=".github/workflows/hunt.yml scripts/hunt";;
  hunt2) from=ci/hunt2-detail31; branch=ci/hunt2-refuse35; files=".github/workflows/hunt.yml scripts/hunt";;
  named) from=ci/join3-named-detail31; branch=ci/join3-named-refuse35; files=".github/workflows/named.yml";;
  bench) from=ci/bench-4b-w1-detail31; branch=ci/bench-4b-w1-refuse35; files=".github/workflows/bench.yml scripts/bench/run_config.json";;
esac
git fetch -q origin "$from"
parent=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
if [ -n "$parent" ]; then git fetch -q origin "$branch"; else parent=$(git rev-parse origin/master); fi
index=$(mktemp -u); mkdir -p tmpw5/push; work=tmpw5/push
trap 'rm -f "$index"' EXIT
export GIT_INDEX_FILE="$index"
git read-tree "$product"
git rm --cached -r -q --ignore-unmatch .github/workflows
git ls-tree -r "origin/$from" -- $files | git update-index --index-info
if [ "$2" = named ] || [ "$2" = bench ]; then
  f=$([ "$2" = named ] && echo .github/workflows/named.yml || echo scripts/bench/run_config.json)
  git show "origin/$from:$f" > "$work/f"
  if [ "$2" = named ]; then
    sed -i 's|^      - run: python -m pytest .*|      - run: python -m pytest -q -s -p no:cacheprovider '"$(cat scripts/refuse35/named.txt | sed 's|^|autorag/tests/|' | tr '\n' ' ')"'|; s|^name: .*|name: refuse35 named|' "$work/f"
  else
    sed -i "s|\"product_commit\": \".*\"|\"product_commit\": \"$product\"|" "$work/f"
  fi
  git update-index --add --cacheinfo "100644,$(git hash-object -w "$work/f"),$f"
fi
tree=$(git write-tree)
unset GIT_INDEX_FILE
commit=$(git commit-tree "$tree" -p "$parent" -m "ci: $2 of $product

Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/$branch"
echo "pushed $commit to $branch"
