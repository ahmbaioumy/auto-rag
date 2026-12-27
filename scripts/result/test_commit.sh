#!/usr/bin/env bash
# Run the result test against any version of the app. From the CI clone (the folder with branch ci-setup checked out):
#   bash <this file> <commit or branch> [ci branch name]
# It puts this tool (scripts/result of local/app-result) on top of that version, pushes one snapshot to ci/result-*
# through scripts/ci/push_gate_branch.sh (public-repo scan included) and prints where the table will appear.
set -euo pipefail

version="${1:?usage: test_commit.sh <commit or branch> [ci branch name]}"
ci_branch="${2:-ci/result-version}"
case "$ci_branch" in ci/result-*) ;; *) echo "FAIL: the ci branch must be ci/result-*" >&2; exit 2 ;; esac
[[ -f scripts/ci/push_gate_branch.sh ]] || { echo "FAIL: run from the CI clone (scripts/ci is missing here)" >&2; exit 2; }

git fetch -q local
base="$(git rev-parse --verify --quiet "local/${version}^{commit}" || git rev-parse --verify "${version}^{commit}")"
tool="$(git rev-parse --verify local/app-result)"

tmp="$(mktemp -d)"
rmdir "$tmp"
git worktree add -q --detach "$tmp" "$base"
trap 'git worktree remove --force "$tmp" >/dev/null 2>&1 || true' EXIT
(
  cd "$tmp"
  git checkout -q "$tool" -- scripts/result
  git add -A scripts/result
  GIT_AUTHOR_NAME="Auto-RAG Worker" GIT_AUTHOR_EMAIL="worker@local" \
  GIT_COMMITTER_NAME="Auto-RAG Worker" GIT_COMMITTER_EMAIL="worker@local" \
    git commit -q --allow-empty -m "result-test tool on ${base}"
  git rev-parse HEAD > "$tmp.sha"
)
git branch -f result-target "$(cat "$tmp.sha")"
rm -f "$tmp.sha"

bash scripts/ci/push_gate_branch.sh --push --keep-master-zip result-target "$ci_branch" ALL
echo "Table: gh run list -R ahmbaioumy/auto-rag -b <the ci branch named above>, then gh run download <run> -n result-total"
