#!/usr/bin/env bash
# Run the independent catalogue key against any commit. One command, from anywhere:
#   bash <app-catalogkey worktree>/scripts/catalogkey/test_commit.sh <commit or branch> [ci branch, ci/result-catalog-*]
# It puts scripts/catalogkey and scripts/result of local/app-catalogkey on top of that version and pushes one snapshot
# through scripts/ci/push_gate_branch.sh of the own CI clone (public-repo scan included; a scan hit = no push).
set -euo pipefail

version="${1:?usage: test_commit.sh <commit or branch> [ci branch name]}"
ci_branch="${2:-ci/result-catalog-1}"
case "$ci_branch" in ci/result-catalog-*) ;; *) echo "FAIL: the ci branch must be ci/result-catalog-*" >&2; exit 2 ;; esac
here="$(cd "$(dirname "$0")" && pwd)"
clone="$here/../../../ci-catalogkey"
cd "$clone"
[[ -f scripts/ci/push_gate_branch.sh ]] || { echo "FAIL: CI clone not found at $clone" >&2; exit 2; }

git fetch -q local
base="$(git rev-parse --verify --quiet "local/${version}^{commit}" || git rev-parse --verify "${version}^{commit}")"
tool="$(git rev-parse --verify local/app-catalogkey)"

tmp="$clone/../ci-catalogkey-snap-$$"
git worktree add -q --detach "$tmp" "$base"
trap 'cd "$clone"; git worktree remove --force "$tmp" >/dev/null 2>&1 || true' EXIT
(
  cd "$tmp"
  git checkout -q "$tool" -- scripts/result scripts/catalogkey
  echo "$base" > scripts/catalogkey/commit.txt
  git add -A scripts/result scripts/catalogkey
  GIT_AUTHOR_NAME="Auto-RAG Worker" GIT_AUTHOR_EMAIL="worker@local" \
  GIT_COMMITTER_NAME="Auto-RAG Worker" GIT_COMMITTER_EMAIL="worker@local" \
    git commit -q -m "catalogue key tool on ${base}"
  git rev-parse HEAD > "$tmp.sha"
)
git branch -f catalog-target "$(cat "$tmp.sha")"
rm -f "$tmp.sha"

bash scripts/ci/push_gate_branch.sh --push --keep-master-zip catalog-target "$ci_branch" ALL
echo "Table: gh run list -R ahmbaioumy/auto-rag -b <the ci branch named above>; gh run download <run> -n table-total"
