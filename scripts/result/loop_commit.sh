#!/usr/bin/env bash
# Run the loop proof on any version of the app: ONE command. From the CI clone (branch ci-setup checked out):
#   bash <this file> <commit or branch> [ci branch name, ci/proof-...]
# It puts the tool (scripts/result of local/app-loopproof) on that version, writes where each step's code exists
# (local branches), and pushes one snapshot through scripts/ci/push_gate_branch.sh (public-repo scan included).
set -euo pipefail

version="${1:?usage: loop_commit.sh <commit or branch> [ci branch name]}"
ci_branch="${2:-ci/proof-loop}"
case "$ci_branch" in ci/proof-*) ;; *) echo "FAIL: the ci branch must be ci/proof-*" >&2; exit 2 ;; esac
[[ -f scripts/ci/push_gate_branch.sh ]] || { echo "FAIL: run from the CI clone (scripts/ci is missing here)" >&2; exit 2; }
clone="$(pwd)"

git fetch -q local
base="$(git rev-parse --verify --quiet "local/${version}^{commit}" || git rev-parse --verify "${version}^{commit}")"
tool="$(git rev-parse --verify local/app-loopproof)"

tmp="$(mktemp -d)"
rmdir "$tmp"
git worktree add -q --detach "$tmp" "$base"
trap 'git -C "$clone" worktree remove --force "$tmp" >/dev/null 2>&1 || true' EXIT
(
  cd "$tmp"
  git checkout -q "$tool" -- scripts/result
  python scripts/result/loop_where.py "$clone" refs/remotes/local scripts/result/where.json
  git add -A scripts/result
  git add -f scripts/result/where.json
  GIT_AUTHOR_NAME="Auto-RAG Worker" GIT_AUTHOR_EMAIL="worker@local" \
  GIT_COMMITTER_NAME="Auto-RAG Worker" GIT_COMMITTER_EMAIL="worker@local" \
    git commit -q --allow-empty -m "loop-proof tool on ${base}"
  git rev-parse HEAD > "$tmp.sha"
)
git branch -f loop-target "$(cat "$tmp.sha")"
rm -f "$tmp.sha"

bash scripts/ci/push_gate_branch.sh --push --keep-master-zip loop-target "$ci_branch" ALL
echo "Table: gh run list -R ahmbaioumy/auto-rag -b <the ci branch named above>, then gh run download <run> -n loop-table"
