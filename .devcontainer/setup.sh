#!/usr/bin/env bash
# Once, when the codespace is made: the pinned packages, the page script, the model server and the model.
set -euo pipefail
cd "$(dirname "$0")/.."
sudo rm -f /etc/apt/sources.list.d/yarn.list  # the image ships a list whose signing key is missing: apt would stop
sudo apt-get update -q
sudo apt-get install -yq --no-install-recommends gnome-keyring dbus libgomp1
python -m pip install --require-hashes --only-binary=:all: --no-deps -r .devcontainer/requirements-linux.txt
# no "pip check": tokenizers is pinned without its download helper on purpose (autorag/requirements-nodeps.txt)
curl -fsSL -o autorag/ui/static/htmx.min.js https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js
got=$(openssl dgst -sha384 -binary autorag/ui/static/htmx.min.js | openssl base64 -A)
[ "$got" = "2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg" ] || { rm autorag/ui/static/htmx.min.js; echo "htmx checksum wrong"; exit 1; }
PYTHONPATH="$PWD" python .devcontainer/prepare.py
