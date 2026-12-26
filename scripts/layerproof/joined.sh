#!/usr/bin/env bash
# Tonight's measure of the joined tree.
#   joined.sh push <commit of the joined tree> <n>   the new set: two Builds and the leak test (at most 8 places at once)
#   joined.sh read <after run> <before run> <leak run>  the table against the D8 bars (after and leak are the same run)
# "before" (app-core+catalog, 24e021d) on the new set is pushed once: push.sh ci/layer-new-app-1 24e021d
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
wo=/c/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/run-layer
key="$wo/proof3/KEY"
export PYTHONUTF8=1
if [ "$1" = push ]; then
  bash "$wo/proof/KEY/push.sh" "ci/layer-new-app-leak-$3" "$2"
  exit
fi
fetch() {  # <run> <artifact pattern> <target>
  local raw; raw="$(mktemp -d)"
  gh run download "$1" -R ahmbaioumy/auto-rag -D "$raw" -p "$2" >/dev/null
  for part in "$raw"/*; do bash "$wo/proof/KEY/open.sh" "$part" "$3"; done
}
fetch "$2" 'sealed-layer-*' "$key/after"
fetch "$3" 'sealed-layer-*' "$key/before"
fetch "$4" 'sealed-leak-*' "$key/leak"
python -X utf8 "$here/d8.py" "$key/key" "$key/facts" "$key/before" "$key/after" "$key/leak"
python -X utf8 "$here/compare.py" --key "$key/key" --facts "$key/facts" --layer "$key/after" --out "$key/out-after"
