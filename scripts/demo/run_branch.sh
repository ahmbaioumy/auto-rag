#!/usr/bin/env bash
# Demo run against ANY branch. Run from the root of the demo CI clone (checked out on ci-setup, demo-run.workflow.yml
# installed as .github/workflows/demo-run.yml, remote "local" = the main repository on this PC).
# Usage: bash <this file> <product-branch> <ci/demo-name> [--push|--dry] [repository that holds the branch, default "local"]
# It takes the branch as it is, adds only the demo scripts (from app-demo) and hands the result to the gate push script
# (secret scan included; no force, never master).
set -euo pipefail
BRANCH="$1"
CI_NAME="$2"
PUSH="${3:-}"
[ "$PUSH" = "--dry" ] && PUSH=""
FROM="${4:-local}"
case "$CI_NAME" in ci/demo-*) ;; *) echo "FAIL: name must be ci/demo-*" >&2; exit 2 ;; esac

git fetch --quiet "$FROM" "+refs/heads/${BRANCH}:refs/remotes/local/${BRANCH}"
git fetch --quiet local "+refs/heads/app-demo:refs/remotes/local/app-demo"  # pass app-demo-joined as the branch: it has its own scripts
SHA="$(git rev-parse "refs/remotes/local/${BRANCH}")"
WT="$(mktemp -d)"
rmdir "$WT"
git worktree add --quiet --detach "$WT" "$SHA"
trap 'git worktree remove --force "$WT" || true' EXIT
(
  cd "$WT"
  git checkout --quiet refs/remotes/local/app-demo -- scripts/demo
  for extra in scripts/web/real_start.py scripts/web/requirements-real-start.txt scripts/web/fetch_htmx.ps1 autorag/requirements-shots.txt; do
    [ -e "$extra" ] || git checkout --quiet refs/remotes/local/app-demo -- "$extra"
  done
  echo "${BRANCH} ${SHA}" > scripts/demo/demo_target.txt
  git add -A -f scripts autorag/requirements-shots.txt
  GIT_AUTHOR_NAME="Auto-RAG Worker" GIT_AUTHOR_EMAIL="worker@local" GIT_COMMITTER_NAME="Auto-RAG Worker" \
    GIT_COMMITTER_EMAIL="worker@local" git commit --quiet --allow-empty -m "demo run of ${BRANCH} ${SHA}"
)
git branch -f demo-target "$(git -C "$WT" rev-parse HEAD)" >/dev/null
# shellcheck disable=SC2086
bash scripts/ci/push_gate_branch.sh $PUSH --keep-master-zip demo-target "$CI_NAME" scripts/demo/test_judge.py
