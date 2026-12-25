#!/usr/bin/env bash
# Pre-push safety check for ci/** snapshot branches on a PUBLIC GitHub repository.
# Usage: scripts/ci/prepush_check.sh <branch>
# Env:
#   AUTORAG_PRIVATE_NAMES    Path to a LOCAL UNTRACKED file OUTSIDE the repo containing
#                            one name per line (<=4 chars whole-word, >4 chars substring;
#                            case-insensitive). Default: C:\Users\lenovo\.autorag-ci\private_names.txt
#                            Missing, empty, or inside-repo file fails closed.
#   AUTORAG_ALLOWED_SECRETS  Local exact-line exemptions. Default: C:\Users\lenovo\.autorag-ci\allowed_test_secrets.txt
#   AUTORAG_ALLOWED_FILES    Local path/sha256 exemptions. Default: C:\Users\lenovo\.autorag-ci\allowed_files.txt
#   AUTORAG_CI_PYTHON        Interpreter for the kit-ZIP check.
# These overrides are for dry runs only: push_gate_branch.sh --push refuses to run while any is set.

set -euo pipefail
export LC_ALL=C

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <branch>" >&2
  exit 2
fi

BRANCH="$1"

case "$BRANCH" in
  master|main|refs/heads/master|refs/heads/main)
    echo "FAIL: Refusing to check/push protected branch '$BRANCH'." >&2
    exit 1
    ;;
  ci/*)
    ;;
  *)
    echo "FAIL: Branch '$BRANCH' does not match required pattern 'ci/*'." >&2
    exit 1
    ;;
esac

if ! git rev-parse --verify --quiet "$BRANCH" >/dev/null; then
  echo "ERROR: Branch ref '$BRANCH' not found." >&2
  exit 2
fi

if git rev-parse --verify --quiet "origin/${BRANCH}" >/dev/null; then
  BASE="origin/${BRANCH}"
elif git rev-parse --verify --quiet "origin/master" >/dev/null; then
  BASE="origin/master"
else
  echo "ERROR: Neither origin/${BRANCH} nor origin/master found. Run 'git fetch origin' first." >&2
  exit 2
fi

to_unix_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -u "$1"
  else
    printf '%s\n' "$1"
  fi
}

REPO_TOP="$(git rev-parse --show-toplevel)"
REPO_TOP_U="$(to_unix_path "$REPO_TOP")"

check_external_file() {
  local label="$1"
  local raw="$2"
  local require_nonempty="$3"
  local path_u
  path_u="$(to_unix_path "$raw")"
  if [[ ! -f "$path_u" ]]; then
    echo "FAIL-CLOSED: $label file '$path_u' does not exist." >&2
    exit 2
  fi
  if [[ "$require_nonempty" == "yes" && ! -s "$path_u" ]]; then
    echo "FAIL-CLOSED: $label file '$path_u' is empty." >&2
    exit 2
  fi
  local abs
  abs="$(realpath "$path_u")"
  case "${abs,,}" in
    "${REPO_TOP_U,,}"/*)
      echo "FAIL-CLOSED: $label must be OUTSIDE the repository ($abs)." >&2
      exit 2
      ;;
  esac
  printf '%s\n' "$path_u"
}

DEFAULT_NAMES_WIN='C:\Users\lenovo\.autorag-ci\private_names.txt'
DEFAULT_LINES_WIN='C:\Users\lenovo\.autorag-ci\allowed_test_secrets.txt'
DEFAULT_FILES_WIN='C:\Users\lenovo\.autorag-ci\allowed_files.txt'
NAMES_FILE="$(check_external_file "AUTORAG_PRIVATE_NAMES" "${AUTORAG_PRIVATE_NAMES:-$DEFAULT_NAMES_WIN}" "yes")"
ALLOW_LINES_FILE="$(check_external_file "AUTORAG_ALLOWED_SECRETS" "${AUTORAG_ALLOWED_SECRETS:-$DEFAULT_LINES_WIN}" "yes")"
ALLOW_FILES_RAW="${AUTORAG_ALLOWED_FILES:-$DEFAULT_FILES_WIN}"
ALLOW_FILES_PATH="$(to_unix_path "$ALLOW_FILES_RAW")"
ALLOW_FILES_FILE=""
if [[ -f "$ALLOW_FILES_PATH" ]]; then
  ALLOW_FILES_FILE="$(check_external_file "AUTORAG_ALLOWED_FILES" "$ALLOW_FILES_RAW" "no")"
fi

echo "=== Check files in use (paths only) ==="
echo "names file:         $NAMES_FILE"
echo "allowed lines file: $ALLOW_LINES_FILE"
echo "allowed files file: ${ALLOW_FILES_FILE:-(none)}"
echo "kit ZIP python:     ${AUTORAG_CI_PYTHON:-default}"
echo

echo "=== (a) Commits on $BRANCH not on $BASE ==="
COMMITS="$(git rev-list "${BASE}..${BRANCH}")"
if [[ -z "$COMMITS" ]]; then
  echo "FAIL: Empty commit range '${BASE}..${BRANCH}' (nothing to scan)." >&2
  exit 2
fi
git log --oneline "${BASE}..${BRANCH}"
echo

FAIL=0

# Helper: run grep, treating exit 0 = match (fail), exit 1 = no match (clean), >=2 = fatal error
run_grep_check() {
  local label="$1"
  shift
  local out
  local rc=0
  out="$(grep -a "$@")" || rc=$?
  if [[ $rc -eq 0 ]]; then
    echo "FAIL: $label:"
    echo "$out"
    FAIL=1
  elif [[ $rc -eq 1 ]]; then
    echo "OK: $label (no hits)."
  else
    echo "ERROR: $label grep failed with exit code $rc." >&2
    exit "$rc"
  fi
}

# Build sealed-name regex dynamically so this script does not contain the literal names
S1="G""4-ORACLE-""SEALED"
S2="G""4-""BLIND2"
S3="G""4-""BLIND"
S4="G""7-""SEALED"
S5="G""7-""CORPUS"
SEALED_RE="${S1}|${S2}|${S3}|${S4}|${S5}"

CHANGED_PATHS_TMP="$(mktemp)"
PATH_SCAN_TMP="$(mktemp)"
PATCH_ADDED_TMP="$(mktemp)"
PATCH_NO_ALLOWED_TMP="$(mktemp)"
EMAIL_HITS_TMP="$(mktemp)"
EXT_PAT_CLEAN_TMP="$(mktemp)"
EXT_PAT_TRIM_TMP="$(mktemp)"
EXT_PAT_TMP="$(mktemp)"
SECRET_HITS_TMP="$(mktemp)"
PRIV_HITS_TMP="$(mktemp)"
SHORT_EXEMPT_TMP="$(mktemp)"
BINARY_PATHS_TMP="$(mktemp)"
PATCH_EMAIL_TMP="$(mktemp)"
CHANGED_PATHS_NUL_TMP=""
BIN_TMP=""
ALLOW_NORM_TMP=""
RAW_TREE_TMP=""
BYTE_TMP=""
trap 'rm -f "$CHANGED_PATHS_TMP" "$PATH_SCAN_TMP" "$CHANGED_PATHS_NUL_TMP" "$PATCH_ADDED_TMP" "$PATCH_NO_ALLOWED_TMP" "$EMAIL_HITS_TMP" "$EXT_PAT_CLEAN_TMP" "$EXT_PAT_TRIM_TMP" "$EXT_PAT_TMP" "$SECRET_HITS_TMP" "$PRIV_HITS_TMP" "$SHORT_EXEMPT_TMP" "$BINARY_PATHS_TMP" "$PATCH_EMAIL_TMP" "$BIN_TMP" "$ALLOW_NORM_TMP" "$RAW_TREE_TMP" "$BYTE_TMP"' EXIT

# Strip CR and leading/trailing spaces/tabs, then filter comments/blanks.
# Separate steps so any read/tr/sed/grep error aborts non-zero without masking pipeline failures.
tr -d '\r' < "$NAMES_FILE" > "$EXT_PAT_CLEAN_TMP"
sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' "$EXT_PAT_CLEAN_TMP" > "$EXT_PAT_TRIM_TMP"
rc_pat=0
grep -vE '^(#|$)' "$EXT_PAT_TRIM_TMP" > "$EXT_PAT_TMP" || rc_pat=$?
if [[ $rc_pat -ge 2 ]]; then
  echo "ERROR: Failed reading AUTORAG_PRIVATE_NAMES (grep exit=$rc_pat)." >&2
  exit "$rc_pat"
fi
if [[ ! -s "$EXT_PAT_TMP" ]]; then
  echo "FAIL-CLOSED: AUTORAG_PRIVATE_NAMES contains no active names after stripping CR/whitespace/comments/blanks." >&2
  exit 2
fi

echo "=== (b) Forbidden path check (case-insensitive, includes merge commits) ==="
FORBIDDEN_PATH_RE="${SEALED_RE}|(^|/)run-[^/]+/|(^|/)\\.tmp(/|$)|\\.sqlite[^/]*$|\\.db$|\\.gguf$|\\.onnx$|\\.whl$|auth\\.json|\\.env$|(^|/)\\.env\\.[^/]*$|(^|/)settings\\.local\\.json$|sql_test_fixture_state"

CHANGED_PATHS_NUL_TMP="$(mktemp)"
while IFS= read -r c; do
  [[ -z "$c" ]] && continue
  git diff-tree --no-commit-id --name-only -r -m -z "$c" >> "$CHANGED_PATHS_NUL_TMP"
done <<< "$COMMITS"
sort -zu "$CHANGED_PATHS_NUL_TMP" | gawk -v RS='\0' 'length($0) { print }' > "$CHANGED_PATHS_TMP"
# Bare paths (no suffix), so end-anchored extension rules (.sqlite, .env, ...) really match.
cp "$CHANGED_PATHS_TMP" "$PATH_SCAN_TMP"

run_grep_check "Forbidden paths" -iE -e "$FORBIDDEN_PATH_RE" "$PATH_SCAN_TMP"
echo

echo "=== (c) Patch added-lines scan (git log -p --text -m ${BASE}..${BRANCH}) ==="
# Emit "<file>\t<new_lineno>\t<added line>" (tracks hunk +line number, skips +++ / --- headers)
# Fixed prefixes/no external drivers: user or system git config (diff.noprefix, mnemonicPrefix, textconv) must not change the format.
git -c core.quotepath=false log -p --text --no-color --src-prefix=a/ --dst-prefix=b/ --no-textconv --no-ext-diff -m "${BASE}..${BRANCH}" | awk '
  /^diff --git / { f=""; ln=0; next }
  /^\+\+\+ b\// { f=substr($0, 7); next }
  /^\+\+\+ \/dev\/null/ { f=""; next }
  /^@@ / {
    h=$3
    sub(/^\+/, "", h)
    sub(/,.*/, "", h)
    ln=h+0
    next
  }
  /^\+\+\+ / { next }
  /^--- / { next }
  /^ / { ln++; next }
  /^\+/ && f != "" { print f "\t" ln "\t" substr($0, 2); ln++ }
' > "$PATCH_ADDED_TMP"

# Fail closed if the patch parser saw fewer added lines than git counts (parser could not read the format).
NUMSTAT_ADDED="$(git -c core.quotepath=false log --numstat --format= --no-textconv --no-ext-diff -m "${BASE}..${BRANCH}" | awk -F'\t' '$1 ~ /^[0-9]+$/ { n += $1 } END { print n + 0 }')"
PARSED_ADDED="$(wc -l < "$PATCH_ADDED_TMP" | tr -d '[:space:]')"
if [[ "$PARSED_ADDED" -lt "$NUMSTAT_ADDED" ]]; then
  echo "FAIL-CLOSED: patch scan parsed $PARSED_ADDED added line(s) but git reports $NUMSTAT_ADDED; scan input is unreliable." >&2
  exit 2
fi
echo "Patch scan input: $PARSED_ADDED added line(s) parsed (git numstat: $NUMSTAT_ADDED)."

# Add changed names, commit subjects/bodies, and branch ref to the same rule input.
while IFS= read -r changed_path; do
  printf '%s\t0\t%s\n' "$changed_path" "$changed_path" >> "$PATCH_ADDED_TMP"
done < "$CHANGED_PATHS_TMP"
git log --format='%B' "${BASE}..${BRANCH}" | awk '{print "[commit]\t0\t" $0}' >> "$PATCH_ADDED_TMP"
printf '[branch]\t0\t%s\n' "$BRANCH" >> "$PATCH_ADDED_TMP"

# Detect binary blobs from their content (NUL), independent of .gitattributes.
BIN_TMP="$(mktemp)"
ALLOW_NORM_TMP="$(mktemp)"
if [[ -n "$ALLOW_FILES_FILE" ]]; then
  tr -d '\r' < "$ALLOW_FILES_FILE" | sed -E 's/^[[:space:]]+|[[:space:]]+$//g' > "$ALLOW_NORM_TMP"
else
  : > "$ALLOW_NORM_TMP"
fi
while IFS= read -r c; do
  [[ -z "$c" ]] && continue
  RAW_TREE_TMP="$(mktemp)"
  git -c core.quotepath=false diff-tree --no-commit-id --root --raw -r -m --diff-filter=ACMRT -z "$c" > "$RAW_TREE_TMP"
  gawk -v RS='\0' '
    /^:/ {
      n=split($0, a, /[[:space:]]+/)
      blob=a[4]
      status=a[5]
      if (status !~ /^D/ && blob ~ /^[0-9a-fA-F]+$/) {
        if (getline path <= 0) exit 3
        if (status ~ /^[RC]/) {
          oldpath=path
          if (getline path <= 0) exit 3
        }
        printf "%s\0%s\0", blob, path
      }
    }
  ' "$RAW_TREE_TMP" > "$BIN_TMP"
  rm -f "$RAW_TREE_TMP"
  while IFS= read -r -d '' blob && IFS= read -r -d '' bp; do
    size="$(git cat-file -s "$blob")"
    kept="$(git cat-file blob "$blob" | tr -d '\000' | wc -c)"
    if [[ "$size" != "$kept" ]]; then
      printf '%s\n' "$bp" >> "$BINARY_PATHS_TMP"
      if [[ "$bp" == "AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip" ]]; then
        DEFAULT_CI_PYTHON_WIN='C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\python.exe'
        CI_PYTHON_PATH="$(to_unix_path "${AUTORAG_CI_PYTHON:-$DEFAULT_CI_PYTHON_WIN}")"
        if [[ ! -f "$CI_PYTHON_PATH" ]]; then
          echo "FAIL-CLOSED: AUTORAG_CI_PYTHON interpreter is missing." >&2
          exit 2
        fi
        zip_rc=0
        "$CI_PYTHON_PATH" -I -B scripts/ci/check_kit_zip.py "$BRANCH" "$blob" || zip_rc=$?
        if [[ "$zip_rc" -eq 0 ]]; then continue; fi
        if [[ "$zip_rc" -ne 1 ]]; then
          echo "FAIL-CLOSED: Kit ZIP checker errored (exit=$zip_rc)." >&2
          exit "$zip_rc"
        fi
      fi
      digest="$(git cat-file blob "$blob" | sha256sum | awk '{print $1}')"
      if ! AWK_PATH="$bp" AWK_HASH="$digest" gawk -F'\t' '$1==ENVIRON["AWK_PATH"] && $2==ENVIRON["AWK_HASH"] { found=1 } END { exit !found }' "$ALLOW_NORM_TMP"; then
        echo "FAIL: Binary file not allow-listed: $bp"
        FAIL=1
      fi
    fi
  done < "$BIN_TMP"
done <<< "$COMMITS"

# Only exact path+blob hashes in the local list exempt short private-name matches.
while IFS=$'\t' read -r ap ah; do
  [[ -z "$ap" || -z "$ah" ]] && continue
  if git cat-file -e "${BRANCH}:${ap}" 2>/dev/null; then
    actual="$(git rev-parse "${BRANCH}:${ap}")"
    digest="$(git cat-file blob "$actual" | sha256sum | awk '{print $1}')"
    if [[ "$digest" == "$ah" ]]; then printf '%s\n' "$ap" >> "$SHORT_EXEMPT_TMP"; fi
  fi
done < "$ALLOW_NORM_TMP"

# Apply exact trimmed file+whole-line allow-list. Split each entry only at its first tab.
awk -F'\t' '
  FILENAME==ARGV[1] {
    sub(/\r$/, "")
    if ($0 !~ /^[[:space:]]*(#|$)/) {
      sep=index($0, "\t")
      if (sep) {
        p=substr($0, 1, sep-1); val=substr($0, sep+1)
        sub(/^[[:space:]]+/, "", val); sub(/[[:space:]]+$/, "", val)
        allowed[p SUBSEP val]=1
      }
    }
    next
  }
  {
    p=$1; ln=$2; line=$3
    for (i=4; i<=NF; i++) line = line "\t" $i
    trimmed=line; sub(/^[[:space:]]+/, "", trimmed); sub(/[[:space:]]+$/, "", trimmed)
    fixed = (line ~ /-----BEGIN ([A-Z0-9 ]+ )?PRIVATE KEY-----/ || line ~ /(AKIA|ASIA)[0-9A-Z]{16}/ || line ~ /gh[pousr]_[A-Za-z0-9_]{36,}|github_pat_[A-Za-z0-9_]{22,}/ || line ~ /sk-(ant-)?[A-Za-z0-9_-]{20,}/ || line ~ /AIza[0-9A-Za-z_-]{35}/ || line ~ /xox[baprs]-[A-Za-z0-9-]{10,}/ || line ~ /eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\./ || line ~ /[A-Za-z][A-Za-z0-9+.-]*:\/\/[^\/@[:space:]:]+:[^\/@[:space:]]+@/)
    if (fixed || !((p SUBSEP trimmed) in allowed)) print p "\t" ln "\t" line
  }
' "$ALLOW_LINES_FILE" "$PATCH_ADDED_TMP" > "$PATCH_NO_ALLOWED_TMP"

# Binary contents are judged by the binary and raw-byte rules; keep their path rows for filename checks.
awk -F'\t' 'FILENAME==ARGV[1] { binary[$0]=1; next } { p=$1; ln=$2; if (!(p in binary) || ln==0) print }' \
  "$BINARY_PATHS_TMP" "$PATCH_NO_ALLOWED_TMP" > "$PATCH_EMAIL_TMP"

# 1. Secret rules (match VALUES, not bare words; fail-closed awk check)
awk -F'\t' '
  FILENAME==ARGV[1] { binary[$0]=1; next }
  function mask4(s,    t) {
    t = s
    gsub(/^[[:space:]]+/, "", t)
    if (length(t) > 4) return substr(t, 1, 4) "..."
    return t
  }
  {
    f = $1; ln = $2; line = $3
    for (i = 4; i <= NF; i++) line = line "\t" $i
    ll = tolower(line)
    lf = tolower(f)

    # (a) Fixed high-confidence secret signatures
    if (line ~ /-----BEGIN ([A-Z0-9 ]+ )?PRIVATE KEY-----/) {
      print f ":" ln "\t[secret-fixed:private-key]\t" mask4(line); next
    }
    if (match(line, /(AKIA|ASIA)[0-9A-Z]{16}/)) {
      print f ":" ln "\t[secret-fixed:aws-key]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }
    if (match(line, /gh[pousr]_[A-Za-z0-9_]{36,}|github_pat_[A-Za-z0-9_]{22,}/)) {
      print f ":" ln "\t[secret-fixed:github-tok]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }
    if (match(line, /sk-(ant-)?[A-Za-z0-9_-]{20,}/)) {
      print f ":" ln "\t[secret-fixed:sk-key]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }
    if (match(line, /AIza[0-9A-Za-z_-]{35}/)) {
      print f ":" ln "\t[secret-fixed:google-api]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }
    if (match(line, /xox[baprs]-[A-Za-z0-9-]{10,}/)) {
      print f ":" ln "\t[secret-fixed:slack-tok]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }
    if (match(line, /eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\./)) {
      print f ":" ln "\t[secret-fixed:jwt]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }
    if (match(line, /[A-Za-z][A-Za-z0-9+.-]*:\/\/[^\/@[:space:]:]+:[^\/@[:space:]]+@/)) {
      print f ":" ln "\t[secret-fixed:url-cred]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }

    # (a2) Authorization scheme tokens.
    if (match(line, /(Bearer|Basic)[[:space:]]+[A-Za-z0-9._~+/=-]{16,}/)) {
      print f ":" ln "\t[secret-auth-token]\t" mask4(substr(line, RSTART, RLENGTH)); next
    }

    if (f in binary) next

    # Environment lookup with a non-empty quoted default of at least six characters.
    if (match(ll, /(environ\.get|getenv)[[:space:]]*\([[:space:]]*["'\''][^"'\'']*(password|passwd|pwd|secret|token|key|credential)[^"'\'']*["'\''][[:space:]]*,[[:space:]]*("[^"]{6,}"|'\''[^'\'']{6,}'\'')/)) {
      print f ":" ln "\t[secret-env-default]\t" mask4(line); next
    }

    # (b1) Quoted literal (6+ chars) after credential/key name + := / = / :
    if (match(ll, /(password|passwd|pwd|secret|token|api_key|api-key|apikey)[A-Za-z0-9_-]*["'\'']?[[:space:]]*(:=|=|:)[[:space:]]*[brfu]{0,2}("[^"]{6,}"|'\''[^'\'']{6,}'\'')/)) {
      m = substr(line, RSTART, RLENGTH)
      qpos = index(m, "=")
      if (qpos == 0) qpos = index(m, ":")
      v = (qpos > 0) ? substr(m, qpos + 1) : m
      gsub(/^[[:space:]=:brfuBRFU"'\'']+/, "", v)
      # Exempt ONLY a value that is a shell reference whose default is also a shell reference, e.g. "${X:-$Y}".
      v2 = v; gsub(/["'\'']+$/, "", v2)
      if (v2 !~ /^\$\{[A-Za-z_][A-Za-z0-9_]*:-\$(\{[A-Za-z_][A-Za-z0-9_]*\}|[A-Za-z_][A-Za-z0-9_]*)\}$/) {
        print f ":" ln "\t[secret-quoted-literal]\t" mask4(v); next
      }
    }

    # (b1k) Key-named variable (anything ending in "key") with a quoted value of 12+ chars holding letters AND digits.
    if (match(ll, /[a-z0-9_-]*key["'\'']?[[:space:]]*(:=|=|:)[[:space:]]*[brfu]{0,2}("[a-z0-9._+\/=-]{12,}"|'\''[a-z0-9._+\/=-]{12,}'\'')/)) {
      m = substr(line, RSTART, RLENGTH)
      ep = index(m, "="); if (ep == 0) ep = index(m, ":")
      v = substr(m, ep + 1); gsub(/^[[:space:]=:brfuBRFU"'\'']+/, "", v); gsub(/["'\'']+$/, "", v)
      if (tolower(v) ~ /[a-z]/ && v ~ /[0-9]/) {
        print f ":" ln "\t[secret-key-quoted]\t" mask4(v); next
      }
    }

    # (b2) Connection-string form: password/pwd = VALUE (4+ chars, not { $ % < quote)
    #      ONLY when same line also contains server=, data source=, uid=, user id=, or driver=
    if (ll ~ /(server|data[[:space:]]+source|uid|user[[:space:]]+id|driver)[[:space:]]*=/ &&
        match(ll, /(password|pwd)[[:space:]]*=[[:space:]]*[^;{$%<'\''"[:space:]][^;]{3,}/)) {
      m = substr(line, RSTART, RLENGTH)
      ep = index(m, "=")
      v = substr(m, ep + 1)
      gsub(/^[[:space:]]+/, "", v)
      print f ":" ln "\t[secret-connstr]\t" mask4(v); next
    }

    # (b3) Original config/script unquoted-value rule, retained as on HEAD.
    if (lf ~ /\.(yaml|yml|ini|toml|env|cfg|ps1|sh|json)$/) {
      if (match(ll, /(password|passwd|pwd|secret|token|api_key|api-key|apikey)[A-Za-z0-9_-]*["'\'']?[[:space:]]*(:=|=|:)[[:space:]]*[^[:space:]'\''"#;,{}[\]]{6,}/)) {
        m=substr(line, RSTART, RLENGTH)
        ep=index(m, "="); if (ep==0) ep=index(m, ":")
        v=substr(m, ep+1); gsub(/^[[:space:]=:]+/, "", v); gsub(/[[:space:]]+$/, "", v); lv=tolower(v)
        shell_ref = (v ~ /^-?\$[A-Za-z_][A-Za-z0-9_]*$/ || v ~ /^\$\{[A-Za-z_][A-Za-z0-9_]*(:-\$[A-Za-z_][A-Za-z0-9_]*)?\}$/)
        if (!shell_ref && lv != "true" && lv != "false" && lv != "null" && lv !~ /^-?[0-9]+(\.[0-9]+)?$/) {
          print f ":" ln "\t[secret-config-unquoted]	" mask4(v); next
        }
      }
    }

    # (b3k) Key-named variable with an unquoted value of 12+ chars holding letters AND digits (config/script/.env files).
    if (lf ~ /\.(yaml|yml|ini|toml|env|cfg|ps1|sh|json)$/) {
      if (match(ll, /[a-z0-9_-]*key["'\'']?[[:space:]]*(:=|=|:)[[:space:]]*[a-z0-9][a-z0-9._+\/=-]{11,}/)) {
        m = substr(line, RSTART, RLENGTH)
        ep = index(m, "="); if (ep == 0) ep = index(m, ":")
        v = substr(m, ep + 1); gsub(/^[[:space:]=:]+/, "", v)
        if (tolower(v) ~ /[a-z]/ && v ~ /[0-9]/) {
          print f ":" ln "\t[secret-key-unquoted]\t" mask4(v); next
        }
      }
    }

    # Additional unquoted credential values in comments and documentation text.
    if (lf ~ /\.(md|txt)$/ || line ~ /^[[:space:]]*(#|\/\/|\*)/) {
      if (match(ll, /(password|passwd|pwd|secret|token|api[ _-]?key)[[:space:]]*(:|=)[[:space:]]*[a-z0-9._!@#$%+_-]{8,}/)) {
        m = substr(line, RSTART, RLENGTH)
        ep = index(m, "=")
        if (ep == 0) ep = index(m, ":")
        v = substr(m, ep + 1)
        gsub(/^[[:space:]=:]+/, "", v)
        lv = tolower(v)
        if (lv ~ /[a-z]/ && lv ~ /[0-9]/) {
          print f ":" ln "\t[secret-config-unquoted]\t" mask4(v); next
        }
      }
    }
  }
' "$BINARY_PATHS_TMP" "$PATCH_NO_ALLOWED_TMP" > "$SECRET_HITS_TMP"

if [[ -s "$SECRET_HITS_TMP" ]]; then
  echo "FAIL: Secret patterns (added lines, after exact allow-list):"
  cat "$SECRET_HITS_TMP"
  FAIL=1
else
  echo "OK: Secret patterns (added lines, after exact allow-list) (no hits)."
fi

# 2. E-mail addresses (requires dot-TLD so @pytest.mark does not match).
#    Allowed (judged on the PARSED DOMAIN, never a substring): reserved example domains example.com/.net/.org and
#    their subdomains, domains ending in the labels .example .test .invalid .local (RFC 2606/6761), exact
#    noreply@anthropic.com and git@github.com. An address directly followed by more name text (letter, digit, _, -,
#    or ".<alnum>") is never allowed: it is reported as "<followed-by-text>".
EMAIL_RE='[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
# Regexes go through ENVIRON, not awk -v (-v would turn \. into "any character").
EMAIL_RE="$EMAIL_RE" awk -F'\t' 'BEGIN { re = ENVIRON["EMAIL_RE"] } { line=$3; for (i=4;i<=NF;i++) line=line "\t" $i; while (match(line,re)) { addr=substr(line,RSTART,RLENGTH); line=substr(line,RSTART+RLENGTH); nxt=substr(line,1,1); nx2=substr(line,2,1); tail=""; if (nxt ~ /[A-Za-z0-9_-]/ || (nxt == "." && nx2 ~ /[A-Za-z0-9]/)) tail="<followed-by-text>"; print $1 ":" $2 "\t" addr tail } }' \
  "$PATCH_EMAIL_TMP" > "$EMAIL_HITS_TMP"
# Prints "file:line<TAB>first-4-chars..." for every address that is NOT allowed (the value itself is never printed).
BAD_EMAILS="$(awk -F'\t' '
  function allowed(a,    at, dom, n, lab, last, k) {
    if (a ~ /<followed-by-text>$/) return 0
    a = tolower(a)
    if (a == "noreply@anthropic.com" || a == "git@github.com") return 1
    at = index(a, "@")
    if (at == 0) return 0
    dom = substr(a, at + 1)
    n = split(dom, lab, ".")
    last = lab[n]
    if (last == "example" || last == "test" || last == "invalid" || last == "local") return 1
    if (dom == "example.com" || dom == "example.net" || dom == "example.org") return 1
    if (dom ~ /\.example\.(com|net|org)$/) return 1
    return 0
  }
  !allowed($2) { print $1 "\t" substr($2, 1, 4) "..." }
' "$EMAIL_HITS_TMP" | sort -u)"
if [[ -n "$BAD_EMAILS" ]]; then
  echo "FAIL: E-mail addresses (file:line):"
  echo "$BAD_EMAILS"
  FAIL=1
else
  echo "OK: E-mail addresses (no disallowed hits)."
fi

# 3. Sealed names (added lines)
run_grep_check "Sealed names (added lines)" -iE -e "$SEALED_RE" "$PATCH_ADDED_TMP"

# 4. External private names:
#    - entries <= 4 chars: whole-word match (no ASCII letter/digit before or after; _ and - are borders)
#    - entries >  4 chars: plain case-insensitive substring
#    NEVER prints any entry or matched line; prints file:line and entry length only.
awk -F'\t' '
  function is_alnum(ch) {
    return (ch ~ /^[a-z0-9]$/)
  }
  FILENAME==ARGV[1] {
    nm = tolower($0)
    if (length(nm) > 0) {
      ncount++
      names[ncount] = nm
      nlens[ncount] = length(nm)
    }
    next
  }
  FILENAME==ARGV[2] { shortok[$0]=1; next }
  {
    f = $1; ln = $2; line = $3
    for (i = 4; i <= NF; i++) line = line "\t" $i
    ll = tolower(line)
    llen = length(ll)
    for (k = 1; k <= ncount; k++) {
      nm = names[k]
      ml = nlens[k]
      if (ml <= 4) {
        if (shortok[f]) continue
        pos = 1
        while (pos <= llen) {
          rem = substr(ll, pos)
          idx = index(rem, nm)
          if (idx == 0) break
          abspos = pos + idx - 1
          before = (abspos == 1) ? "" : substr(ll, abspos - 1, 1)
          after  = (abspos + ml > llen) ? "" : substr(ll, abspos + ml, 1)
          if (!is_alnum(before) && !is_alnum(after)) {
            print f ":" ln "\t(entry_len=" ml ")"
            break
          }
          pos = abspos + 1
        }
      } else {
        if (index(ll, nm) > 0) {
          print f ":" ln "\t(entry_len=" ml ")"
        }
      }
    }
  }
' "$EXT_PAT_TMP" "$SHORT_EXEMPT_TMP" "$PATCH_ADDED_TMP" > "$PRIV_HITS_TMP"

if [[ -s "$PRIV_HITS_TMP" ]]; then
  echo "FAIL: Private names (AUTORAG_PRIVATE_NAMES, added lines):"
  cat "$PRIV_HITS_TMP"
  FAIL=1
else
  echo "OK: Private names (AUTORAG_PRIVATE_NAMES, added lines) (no hits)."
fi
echo

if [[ "$FAIL" -ne 0 ]]; then
  echo "PREPUSH CHECK FAILED for $BRANCH"
  exit 1
fi

echo "PREPUSH CHECK PASSED for $BRANCH"
exit 0
