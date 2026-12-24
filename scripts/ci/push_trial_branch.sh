#!/usr/bin/env bash
# Push a small TEST (one workflow + a few test files) as a ci/ trial branch (PUBLIC repo safe).
# Usage: scripts/ci/push_trial_branch.sh [--push] <source-branch> <ci-branch> <workflow-file> <files...>
#   ci-branch: only ci/llm-*, ci/adopt-*, ci/any-*   (next free name -2, -3 ... if it exists on the remote; never a force-push)
#   files    : only under scripts/llm/, scripts/adopt/, scripts/anydata/ (anything else = stop)
# Snapshot = ONE commit on origin/master (author worker@local) whose tree holds ONLY the named workflow + the listed files.
# The workflow must: contents: read only, every action pinned by full SHA, no "secrets.", no pull_request_target / schedule /
# workflow_run, standard GitHub runner, timeout-minutes in every job. Then the same prepush_check.sh as for gate branches.
# Without --push = dry run (READY or finding). No local ci/ ref is left behind. The pushed object is pinned by SHA.
set -euo pipefail
die() { echo "FAIL: $*" >&2; exit 1; }
DO_PUSH=0; ARGS=()
for a in "$@"; do if [[ "$a" == "--push" ]]; then DO_PUSH=1; else ARGS+=("$a"); fi; done
[[ ${#ARGS[@]} -ge 4 ]] || { echo "Usage: $0 [--push] <source-branch> <ci-branch> <workflow-file> <files...>" >&2; exit 2; }
SRC="${ARGS[0]}"; WANT="${ARGS[1]}"; WF="${ARGS[2]}"; FILES=("${ARGS[@]:3}")
if [[ "$DO_PUSH" -eq 1 ]]; then
  OV="$(compgen -v | grep -E '^AUTORAG_(PRIVATE|ALLOWED|CI)_' || true)"
  [[ -z "$OV" ]] || die "--push refused: check override variable(s) set: $(echo $OV)"
fi
[[ "$WANT" =~ ^ci/(llm|adopt|any)-[A-Za-z0-9._-]+$ && "$WANT" != *..* ]] || die "ci-branch must be ci/llm-*, ci/adopt-* or ci/any-* (got '$WANT')"
SRC_SHA="$(git rev-parse --verify --quiet "$SRC^{commit}")" || die "source branch '$SRC' not found"

# --- file rules (names, then content as stored in the source branch) ---
[[ "$WF" =~ ^\.github/workflows/[A-Za-z0-9._-]+\.ya?ml$ ]] || die "workflow must be .github/workflows/<name>.yml (got '$WF')"
for f in "${FILES[@]}"; do
  [[ "$f" =~ ^scripts/(llm|adopt|anydata)/[A-Za-z0-9._/-]+$ && "$f" != *..* && "$f" != */ ]] || die "file '$f' is not under scripts/llm/, scripts/adopt/ or scripts/anydata/"
done
for f in "$WF" "${FILES[@]}"; do
  mode="$(git ls-tree "$SRC_SHA" -- "$f" | awk '{print $1}')"
  [[ "$mode" == 100644 || "$mode" == 100755 ]] || die "'$f' is not a regular file in $SRC"
done
WFT="$(git show "$SRC_SHA:$WF" | tr -d '\r')"
chk() { printf '%s\n' "$WFT" | grep -qE "$1"; }
chk '^permissions:[[:space:]]*$' && chk '^[[:space:]]+contents:[[:space:]]*read[[:space:]]*$' || die "workflow needs top-level 'permissions:' with 'contents: read'"
! printf '%s\n' "$WFT" | grep -vE '^[[:space:]]*#' | grep -qE ':[[:space:]]*(write|write-all)\b' || die "workflow asks for a write permission"
! printf '%s\n' "$WFT" | grep -qiE 'secrets[.[]|secrets:|pull_request_target|^[[:space:]]*schedule:|workflow_run|self-hosted' || die "workflow uses secrets, pull_request_target, schedule, workflow_run or self-hosted"
BADUSES="$(printf '%s\n' "$WFT" | grep -E '^[[:space:]]*(-[[:space:]]*)?uses:' | grep -vE 'uses:[[:space:]]*[A-Za-z0-9._-]+/[A-Za-z0-9._/-]+@[0-9a-f]{40}([[:space:]]|$)' || true)"
[[ -z "$BADUSES" ]] || die "action not pinned by full 40-char SHA: $BADUSES"
BADRUN="$(printf '%s\n' "$WFT" | grep -E '^[[:space:]]+runs-on:' | grep -vE 'runs-on:[[:space:]]*(ubuntu|windows|macos)-(latest|[0-9.]+)[[:space:]]*$' || true)"
[[ -z "$BADRUN" ]] || die "runs-on is not a standard GitHub runner: $BADRUN"
NR="$(printf '%s\n' "$WFT" | grep -cE '^    runs-on:' || true)"; NT="$(printf '%s\n' "$WFT" | grep -cE '^    timeout-minutes:' || true)"
[[ "$NR" -ge 1 && "$NR" -eq "$NT" ]] || die "every job needs runs-on and timeout-minutes at job level (runs-on=$NR, timeout-minutes=$NT)"

# --- branch name (never overwrite) and parent ---
git fetch --prune origin "+refs/heads/master:refs/remotes/origin/master" >/dev/null || { echo "ERROR: fetch failed" >&2; exit 2; }
PARENT="$(git rev-parse --verify origin/master)"
CI_BRANCH="$WANT"; N=1
while [[ -n "$(git ls-remote --heads origin "refs/heads/$CI_BRANCH" || echo ERR)" ]]; do
  N=$((N + 1)); CI_BRANCH="${WANT}-${N}"; [[ $N -lt 50 ]] || die "too many existing branches"
done
[[ "$CI_BRANCH" == "$WANT" ]] || echo "NOTE: $WANT already exists on the remote; using $CI_BRANCH (never a force-push)."
git update-ref -d "refs/remotes/origin/${CI_BRANCH}" 2>/dev/null || true

# --- snapshot: ONE commit on origin/master with ONLY the workflow + listed files ---
TMP="$(mktemp -d)"; rmdir "$TMP"; CREATED=0
cleanup() {
  [[ -d "$TMP" ]] && git worktree remove --force "$TMP" >/dev/null 2>&1 || true
  if [[ "$CREATED" -eq 1 ]]; then git update-ref -d "refs/heads/${CI_BRANCH}" || true; git update-ref -d "refs/remotes/origin/${CI_BRANCH}" || true; fi   # never leave a local ci/ ref
}
trap cleanup EXIT
git worktree add --quiet --detach "$TMP" "$PARENT"
SNAP="$(cd "$TMP" && git rm -rq --ignore-unmatch . && git clean -fdxq && for f in "$WF" "${FILES[@]}"; do mkdir -p "$(dirname "$f")"; git show "$SRC_SHA:$f" > "$f"; done \
  && printf '%s\n' "$WF" "${FILES[@]}" > /dev/null && git add -A -f -- "$WF" "${FILES[@]}" \
  && GIT_AUTHOR_NAME="Auto-RAG Worker" GIT_AUTHOR_EMAIL="worker@local" GIT_COMMITTER_NAME="Auto-RAG Worker" GIT_COMMITTER_EMAIL="worker@local" \
     git commit --quiet -m "ci trial snapshot of ${SRC} ${SRC_SHA}" && git rev-parse HEAD)"
[[ "$SNAP" =~ ^[0-9a-f]{40}$ && "$(git rev-parse "${SNAP}^")" == "$PARENT" && "$(git rev-list --count "${PARENT}..${SNAP}")" == 1 ]] || die "snapshot is not exactly one commit on origin/master"
EXTRA="$(git ls-tree -r --name-only "$SNAP" | grep -vxF -e "$WF" $(printf -- '-e %s ' "${FILES[@]}") || true)"
[[ -z "$EXTRA" ]] || die "snapshot holds unexpected files: $EXTRA"
# The pushed SNAP deletes everything else of master (its tree holds only our files). prepush_check.sh scans the paths of a
# commit range, so deleted master paths would be reported. Scan the SAME tree as one commit X on an empty base commit E instead:
# range E..X = exactly the files we publish (same tree, same message, same author as SNAP). E/X are local only, never pushed.
EMPTY_TREE="$(git hash-object -t tree /dev/null)"; export GIT_AUTHOR_NAME="Auto-RAG Worker" GIT_AUTHOR_EMAIL="worker@local" GIT_COMMITTER_NAME="Auto-RAG Worker" GIT_COMMITTER_EMAIL="worker@local"
EBASE="$(git commit-tree "$EMPTY_TREE" -p "$PARENT" -m "scan base (empty tree)")"
SCAN="$(git commit-tree "$(git rev-parse "${SNAP}^{tree}")" -p "$EBASE" -m "ci trial snapshot of ${SRC} ${SRC_SHA}")"
CREATED=1; git update-ref "refs/remotes/origin/${CI_BRANCH}" "$EBASE"; git update-ref "refs/heads/${CI_BRANCH}" "$SCAN"
echo "SNAPSHOT ${CI_BRANCH} ${SNAP} parent=${PARENT} files=$(( ${#FILES[@]} + 1 ))"
echo "=== Running prepush_check.sh $CI_BRANCH ==="
bash scripts/ci/prepush_check.sh "$CI_BRANCH"
[[ "$(git rev-parse "refs/heads/${CI_BRANCH}")" == "$SCAN" ]] || die "${CI_BRANCH} changed while it was being checked"
echo "READY ${CI_BRANCH} ${SNAP} from ${SRC_SHA}"
if [[ "$DO_PUSH" -eq 1 ]]; then
  git push origin "${SNAP}:refs/heads/${CI_BRANCH}"
  echo "Run URL: $(git remote get-url origin | sed -E 's#^git@github\.com:#https://github.com/#; s#\.git$##')/actions?query=branch%3A$(echo "$CI_BRANCH" | sed 's#/#%2F#g')"
fi
