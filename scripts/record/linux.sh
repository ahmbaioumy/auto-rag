#!/usr/bin/env bash
# CI only, inside the codespace's own image: set up as a codespace does, start as the owner does, then the whole recorded run.
set -euo pipefail
cd "$(dirname "$0")/../.."
bash .devcontainer/setup.sh
python -m pip install --require-hashes --only-binary=:all: --no-deps -r scripts/record/requirements-linux-test.txt
python -m playwright install --with-deps chromium
bash .devcontainer/start.sh > start.log 2>&1 &
for i in $(seq 1 120); do curl -fs -o /dev/null http://127.0.0.1:8765/login && break; sleep 1; done
curl -sS -o /dev/null -w "start.sh: /login answers %{http_code}\n" http://127.0.0.1:8765/login || { cat start.log; exit 1; }
ss -ltnp | grep 8765
if ss -ltn | grep 8765 | grep -qv 127.0.0.1; then echo "RED: not bound to 127.0.0.1 only"; exit 1; fi
pkill -f autorag.app_main; sleep 5
rm -rf "$HOME/AutoRAG/first_admin.token"
# FINDING, proven here: the code as it is refuses every SQLite file on Linux (it asks for a drive letter).
PYTHONPATH="$PWD" python - <<'PY'
from types import SimpleNamespace as N
from autorag.engine.config import _is_local_sqlite_file as ok
said = ok(N(dialect="sqlite", server="local", port=None, username=None, database="/tmp/practice.sqlite"))
print("AS THE CODE IS: a local SQLite file on Linux is accepted:", said)
PY
# TRY ONLY, on this throw-away copy (not in the product, needs the PM's approval): accept a local absolute path on Linux.
python - <<'PY'
from pathlib import Path
p = Path("autorag/engine/config.py")
old = "    drive, _ = os.path.splitdrive(database)\n"
text = p.read_text(encoding="utf-8")
assert text.count(old) == 1
p.write_text(text.replace(old, '    if os.name != "nt":\n        return True\n' + old), encoding="utf-8")
PY
mkdir -p out/linux
PYTHONPATH="$PWD" dbus-run-session -- bash -c 'gnome-keyring-daemon --unlock --components=secrets < "$HOME/.autorag-keyring" >/dev/null; python -u scripts/record/run.py --commit "$(cat scripts/record/PRODUCT)" --out out/linux'
