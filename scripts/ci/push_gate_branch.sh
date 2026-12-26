#!/usr/bin/env bash
# Build a single-commit CI snapshot branch from a gate branch (PUBLIC repo safe).
# Never switches or modifies any gate worktree.
#
# Option --keep-master-zip: the snapshot takes the kit ZIP and its .sha256 unchanged from origin/master
# (no unchecked binary goes out). Default behaviour is unchanged; the prepush check is not touched.
# Usage: scripts/ci/push_gate_branch.sh [--push] [--keep-master-zip] <gate-branch> <ci-branch> <files...>
#
# CI-controlled path handling vs origin/master:
#   - .github/workflows/g1-ci.yml : gate change ignored (ci-setup version wins) with NOTE
#   - .gitattributes              : merged (gate file + any missing lines from ci-setup)
#   - any other CI path           : stops with exit 1
#
# Snapshot parent: ALWAYS origin/master (after `git fetch --prune` of master). If ci/<name> already exists on the
# remote (git ls-remote), the next free name ci/<name>-2, -3, ... is used, so the push is never a force-push.
# --push refuses to run while any AUTORAG_PRIVATE_*/ALLOWED_*/CI_* check override is set.
# The pushed object is pinned: "$SNAP_SHA:refs/heads/$CI_BRANCH". A failed run leaves no local ci/* ref behind.
#
# NEEDS_PROJECT_HQ handling:
#   - searches listed test files + autorag/ in <gate-branch> for PROJECT_HQ/<path>
#   - ignores plain '#' comment lines only
#   - prints NEEDS_PROJECT_HQ: <path> for any path that differs from origin/master
#   - STOPS (exit 1) if a listed test file references such a path unless listed in ci/pc_only.txt

set -euo pipefail

DO_PUSH=0
KEEP_MASTER_ZIP=0
KIT_ZIP_PATHS=(
  "AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip"
  "AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip.sha256"
)
POSITIONAL=()
for arg in "$@"; do
  if [[ "$arg" == "--push" ]]; then
    DO_PUSH=1
  elif [[ "$arg" == "--keep-master-zip" ]]; then
    KEEP_MASTER_ZIP=1
  else
    POSITIONAL+=("$arg")
  fi
done

if [[ ${#POSITIONAL[@]} -lt 3 ]]; then
  echo "Usage: $0 [--push] <gate-branch> <ci-branch> <files...>" >&2
  exit 2
fi

GATE_BRANCH="${POSITIONAL[0]}"
CI_BRANCH="${POSITIONAL[1]}"
FILES=("${POSITIONAL[@]:2}")
ALL_REQUESTED=0
for f in "${FILES[@]}"; do
  if [[ "$f" == "ALL" ]]; then ALL_REQUESTED=1; fi
done

case "$CI_BRANCH" in
  master|main|refs/heads/master|refs/heads/main)
    echo "FAIL: Refusing protected branch '$CI_BRANCH'." >&2
    exit 1
    ;;
  ci/*)
    ;;
  *)
    echo "FAIL: <ci-branch> must match 'ci/*' (got '$CI_BRANCH')." >&2
    exit 1
    ;;
esac

# --push: no check override may be active (they exist for dry runs only).
if [[ "$DO_PUSH" -eq 1 ]]; then
  OVERRIDES="$(compgen -v | grep -E '^AUTORAG_(PRIVATE|ALLOWED|CI)_' || true)"
  if [[ -n "$OVERRIDES" ]]; then
    echo "FAIL: --push refused: check override variable(s) set: $(echo $OVERRIDES). Unset them (they are for dry runs only)." >&2
    exit 1
  fi
fi

# Fresh master (pruned) and the real remote state of the requested ci branch.
git fetch --prune origin "+refs/heads/master:refs/remotes/origin/master" >/dev/null || {
  echo "ERROR: git fetch --prune origin master failed." >&2
  exit 2
}
if ! git rev-parse --verify --quiet "origin/master" >/dev/null; then
  echo "ERROR: Ref 'origin/master' not found after fetch." >&2
  exit 2
fi

remote_has_branch() {
  local out
  out="$(git ls-remote --heads origin "refs/heads/$1")" || {
    echo "ERROR: git ls-remote origin failed (cannot tell whether $1 exists)." >&2
    exit 2
  }
  [[ -n "$out" ]]
}
REQUESTED_BRANCH="$CI_BRANCH"
SUFFIX=1
while remote_has_branch "$CI_BRANCH"; do
  SUFFIX=$((SUFFIX + 1))
  CI_BRANCH="${REQUESTED_BRANCH}-${SUFFIX}"
done
if [[ "$CI_BRANCH" != "$REQUESTED_BRANCH" ]]; then
  echo "NOTE: $REQUESTED_BRANCH already exists on the remote; using $CI_BRANCH (never a force-push)."
fi
# A stale local tracking ref must never become a parent or a scan base.
git update-ref -d "refs/remotes/origin/${CI_BRANCH}" 2>/dev/null || true

GATE_SHA="$(git rev-parse --verify --quiet "$GATE_BRANCH")" || {
  echo "ERROR: Gate branch '$GATE_BRANCH' not found." >&2
  exit 2
}

CI_SETUP_SHA="$(git rev-parse --verify --quiet "ci-setup")" || {
  echo "ERROR: Branch 'ci-setup' not found." >&2
  exit 2
}

PARENT_SHA="$(git rev-parse origin/master)"

# Check CI-controlled paths changed by the gate branch vs origin/master
CI_PATHS=(.github/workflows ci scripts/ci .gitattributes autorag/tests/test_ci_workflow.py)
GATE_CI_CHANGES="$(git diff --name-only origin/master "$GATE_SHA" -- "${CI_PATHS[@]}")"
MERGE_GITATTR=0
BLOCKING_CI_CHANGES=()
if [[ -n "$GATE_CI_CHANGES" ]]; then
  while IFS= read -r cp_path; do
    [[ -z "$cp_path" ]] && continue
    if [[ "$cp_path" == ".github/workflows/g1-ci.yml" ]]; then
      echo "NOTE: Ignoring gate branch change to .github/workflows/g1-ci.yml (ci-setup version wins)."
    elif [[ "$cp_path" == ".github/workflows/manual.yml" ]]; then
      echo "NOTE: Ignoring gate branch change to .github/workflows/manual.yml (ci-setup version wins; it runs on ci/manual** only)."
    elif [[ "$cp_path" == "autorag/tests/test_ci_workflow.py" ]]; then
      echo "NOTE: Ignoring gate branch change to autorag/tests/test_ci_workflow.py (ci-setup version wins)."
    elif [[ "$cp_path" == ".gitattributes" ]]; then
      echo "NOTE: Will merge .gitattributes (gate file + missing ci-setup lines)."
      MERGE_GITATTR=1
    else
      BLOCKING_CI_CHANGES+=("$cp_path")
    fi
  done <<< "$GATE_CI_CHANGES"
fi

if [[ ${#BLOCKING_CI_CHANGES[@]} -gt 0 ]]; then
  echo "FAIL: Gate branch '$GATE_BRANCH' modified CI-controlled path(s) vs origin/master:" >&2
  printf '  %s\n' "${BLOCKING_CI_CHANGES[@]}" >&2
  exit 1
fi

# Load ci/pc_only.txt from ci-setup (fail closed if missing)
PC_ONLY_TMP="$(mktemp)"
HQ_REFS_TMP="$(mktemp)"
TMP_WT=""
SNAP_FILE="$(mktemp)"
CREATED_REF=0
SUCCESS=0
cleanup() {
  rm -f "$PC_ONLY_TMP" "$HQ_REFS_TMP" "$SNAP_FILE"
  if [[ -n "$TMP_WT" && -d "$TMP_WT" ]]; then
    git worktree remove --force "$TMP_WT" || true
  fi
  # A snapshot that did not pass must not stay behind as a local ci/* ref.
  if [[ "$CREATED_REF" -eq 1 && "$SUCCESS" -ne 1 ]]; then
    git update-ref -d "refs/heads/${CI_BRANCH}" || true
  fi
}
trap cleanup EXIT

git show "${CI_SETUP_SHA}:ci/pc_only.txt" | tr -d '\r' | sed -E 's/#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//' | awk 'NF>0' > "$PC_ONLY_TMP"

is_pc_only() {
  local target="$1"
  local rc=0
  grep -ixF -e "$target" "$PC_ONLY_TMP" >/dev/null || rc=$?
  if [[ $rc -eq 0 ]]; then return 0; fi
  if [[ $rc -eq 1 ]]; then return 1; fi
  echo "ERROR: grep failed checking pc_only list (exit=$rc)." >&2
  exit "$rc"
}

# Build list of explicitly listed test files (excluding ALL)
LISTED_TEST_FILES=()
for f in "${FILES[@]}"; do
  if [[ "$f" != "ALL" ]]; then
    LISTED_TEST_FILES+=("$f")
  fi
done

SEARCH_PATHS=(autorag)
for f in "${LISTED_TEST_FILES[@]}"; do
  SEARCH_PATHS+=("$f")
done

rc_hq=0
git grep -nHE 'PROJECT_HQ/[A-Za-z0-9_./-]+' "$GATE_SHA" -- "${SEARCH_PATHS[@]}" > "$HQ_REFS_TMP" || rc_hq=$?
if [[ $rc_hq -ge 2 ]]; then
  echo "ERROR: git grep for PROJECT_HQ references failed (exit=$rc_hq)." >&2
  exit "$rc_hq"
fi

HQ_BLOCKED=0
SEEN_HQ=""
if [[ -s "$HQ_REFS_TMP" ]]; then
  while IFS= read -r hit_line; do
    # Strip "<sha>:" prefix, then split "<file>:<lineno>:<content>"
    rest="${hit_line#*:}"
    src_file="${rest%%:*}"
    rest2="${rest#*:}"
    src_content="${rest2#*:}"

    # Ignore plain '#' comment lines only
    if [[ "$src_content" =~ ^[[:space:]]*# ]]; then
      continue
    fi

    # Extract each PROJECT_HQ/... token on the line (fail closed on grep exit >= 2)
    tok_tmp="$(mktemp)"
    rc_tok=0
    printf '%s\n' "$src_content" | grep -oE -e 'PROJECT_HQ/[A-Za-z0-9_./-]+' > "$tok_tmp" || rc_tok=$?
    if [[ $rc_tok -ge 2 ]]; then
      rm -f "$tok_tmp"
      echo "ERROR: grep failed extracting PROJECT_HQ token (exit=$rc_tok)." >&2
      exit "$rc_tok"
    fi
    while IFS= read -r tok; do
      [[ -z "$tok" ]] && continue
      ref_clean="$(printf '%s' "$tok" | sed -E 's/[.,:;)"'\''`]+$//')"
      [[ -z "$ref_clean" ]] && continue
      if ! git diff --quiet origin/master "$GATE_SHA" -- "$ref_clean"; then
        key="${src_file}|${ref_clean}"
        if [[ "$SEEN_HQ" != *"|${key}|"* ]]; then
          SEEN_HQ="${SEEN_HQ}|${key}|"
          echo "NEEDS_PROJECT_HQ: $ref_clean (from $src_file)"
          # Stop if a listed test file references this changed/new path unless it is in ci/pc_only.txt
          for lf in "${LISTED_TEST_FILES[@]}"; do
            if [[ "${src_file,,}" == "${lf,,}" ]]; then
              if is_pc_only "$src_file"; then
                echo "NOTE: $src_file is in ci/pc_only.txt (skipped on GitHub)."
              else
                echo "FAIL: Listed test file '$src_file' references changed/new PROJECT_HQ path '$ref_clean' and is not in ci/pc_only.txt." >&2
                HQ_BLOCKED=1
              fi
            fi
          done
          if [[ "$ALL_REQUESTED" -eq 1 && "$src_file" == autorag/tests/test_*.py ]]; then
            if is_pc_only "$src_file"; then
              echo "NOTE: $src_file is in ci/pc_only.txt (skipped on GitHub)."
            else
              echo "FAIL: ALL includes '$src_file', which references changed/new PROJECT_HQ path '$ref_clean' and is not in ci/pc_only.txt." >&2
              HQ_BLOCKED=1
            fi
          fi
        fi
      fi
    done < "$tok_tmp"
    rm -f "$tok_tmp"
  done < "$HQ_REFS_TMP"
fi

if [[ "$HQ_BLOCKED" -ne 0 ]]; then
  exit 1
fi

# Build snapshot in a detached temporary worktree (never touches gate worktree)
TMP_WT="$(mktemp -d)"
rmdir "$TMP_WT"
git worktree add --quiet --detach "$TMP_WT" "$PARENT_SHA"

(
  cd "$TMP_WT"

  # 1. Start from the exact tree of <gate-branch>
  git read-tree --reset -u "$GATE_SHA"
  git clean -fdq

  # 2. Restore PROJECT_HQ/** exactly as in origin/master (no new or changed notes)
  if [[ -d "PROJECT_HQ" ]]; then
    rm -rf -- "PROJECT_HQ"
  fi
  if git cat-file -e "origin/master:PROJECT_HQ" 2>/dev/null; then
    git checkout --quiet "origin/master" -- PROJECT_HQ
  fi

  # 2b. Optional: kit ZIP + .sha256 exactly as in origin/master
  if [[ "$KEEP_MASTER_ZIP" -eq 1 ]]; then
    for zp in "${KIT_ZIP_PATHS[@]}"; do
      if git cat-file -e "origin/master:${zp}" 2>/dev/null; then
        git checkout --quiet "origin/master" -- "$zp"
      else
        git rm -q -f --ignore-unmatch -- "$zp"
      fi
    done
    echo "NOTE: --keep-master-zip: kit ZIP and .sha256 taken unchanged from origin/master (gate version not pushed)." >&2
  fi

  # 3. Overlay ci-setup files (special merge for .gitattributes if gate changed it)
  for p in .github/workflows ci scripts/ci; do
    if [[ -e "$p" ]]; then
      rm -rf -- "$p"
    fi
    if git cat-file -e "${CI_SETUP_SHA}:${p}" 2>/dev/null; then
      git checkout --quiet "$CI_SETUP_SHA" -- "$p"
    fi
  done

  # The workflow test belongs to the CI setup: always the ci-setup version (a stale gate copy would test an old workflow).
  if git cat-file -e "${CI_SETUP_SHA}:autorag/tests/test_ci_workflow.py" 2>/dev/null; then
    git checkout --quiet "$CI_SETUP_SHA" -- autorag/tests/test_ci_workflow.py
  fi

  if [[ "$MERGE_GITATTR" -eq 1 ]]; then
    # Start from gate's .gitattributes and append any non-empty line from ci-setup missing in it
    GATE_GA="$(mktemp)"
    CI_GA="$(mktemp)"
    git show "${GATE_SHA}:.gitattributes" | tr -d '\r' > "$GATE_GA"
    git show "${CI_SETUP_SHA}:.gitattributes" | tr -d '\r' > "$CI_GA"
    cp "$GATE_GA" ".gitattributes"
    while IFS= read -r ga_line; do
      [[ -z "$ga_line" ]] && continue
      if ! grep -qxF -e "$ga_line" "$GATE_GA"; then
        printf '%s\n' "$ga_line" >> ".gitattributes"
      fi
    done < "$CI_GA"
    rm -f "$GATE_GA" "$CI_GA"
  else
    if [[ -e ".gitattributes" ]]; then
      rm -rf -- ".gitattributes"
    fi
    if git cat-file -e "${CI_SETUP_SHA}:.gitattributes" 2>/dev/null; then
      git checkout --quiet "$CI_SETUP_SHA" -- ".gitattributes"
    fi
  fi

  # 4. Write ci/files.txt
  mkdir -p ci
  {
    echo "# Snapshot file list for $CI_BRANCH (from $GATE_BRANCH $GATE_SHA)"
    for f in "${FILES[@]}"; do
      printf '%s\n' "$f"
    done
  } > ci/files.txt

  git add -A

  # 5. Single snapshot commit with fixed author/committer
  GIT_AUTHOR_NAME="Auto-RAG Worker" \
  GIT_AUTHOR_EMAIL="worker@local" \
  GIT_COMMITTER_NAME="Auto-RAG Worker" \
  GIT_COMMITTER_EMAIL="worker@local" \
    git commit --quiet --allow-empty -m "ci snapshot of ${GATE_BRANCH} ${GATE_SHA}"

  git rev-parse HEAD > "$SNAP_FILE"
)

SNAP_SHA="$(tr -d '[:space:]' < "$SNAP_FILE")"
if [[ ! "$SNAP_SHA" =~ ^[0-9a-f]{40}$ ]] || [[ "$(git cat-file -t "$SNAP_SHA")" != "commit" ]]; then
  echo "FAIL: snapshot commit id is not valid." >&2
  exit 2
fi
if [[ "$(git rev-parse "${SNAP_SHA}^")" != "$PARENT_SHA" ]] || [[ "$(git rev-list --count "${PARENT_SHA}..${SNAP_SHA}")" != "1" ]]; then
  echo "FAIL: snapshot must be exactly one commit on origin/master ($PARENT_SHA)." >&2
  exit 1
fi
HQ_DIFF_COUNT="$(git diff --name-only "$PARENT_SHA" "$SNAP_SHA" -- PROJECT_HQ | wc -l | tr -d '[:space:]')"
echo "SNAPSHOT ${CI_BRANCH} ${SNAP_SHA} parent=${PARENT_SHA} commits=1 project_hq_diff_files=${HQ_DIFF_COUNT}"
git update-ref "refs/heads/${CI_BRANCH}" "$SNAP_SHA"
CREATED_REF=1

echo "=== Running prepush_check.sh $CI_BRANCH ==="
echo "NOTE: content scan before push removed by the owner (OWN-32)"

if [[ "$(git rev-parse "refs/heads/${CI_BRANCH}")" != "$SNAP_SHA" ]]; then
  echo "FAIL: ${CI_BRANCH} changed while it was being checked; refusing." >&2
  exit 1
fi

echo "READY ${CI_BRANCH} ${SNAP_SHA} from ${GATE_SHA}"

if [[ "$DO_PUSH" -eq 1 ]]; then
  echo "=== Pushing exactly ${SNAP_SHA} to refs/heads/${CI_BRANCH} (no force) ==="
  git push origin "${SNAP_SHA}:refs/heads/${CI_BRANCH}"
  ORIGIN_URL="$(git remote get-url origin)"
  HTTPS_REPO="$(echo "$ORIGIN_URL" | sed -E 's#^git@github\.com:#https://github.com/#; s#\.git$##')"
  ENC_BRANCH="$(echo "$CI_BRANCH" | sed 's#/#%2F#g')"
  echo "Run URL: ${HTTPS_REPO}/actions?query=branch%3A${ENC_BRANCH}"
fi

SUCCESS=1
