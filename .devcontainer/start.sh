#!/usr/bin/env bash
# Starts the app in this codespace. It listens on 127.0.0.1 only; open it through VS Code on your own computer, port Private.
# Linux needs a password store for the app's keys: gnome-keyring, unlocked with a random word kept in your home folder.
set -euo pipefail
cd "$(dirname "$0")/.."
word="$HOME/.autorag-keyring"
[ -s "$word" ] || (umask 077; python -c 'import secrets; print(secrets.token_urlsafe(32))' > "$word")
echo "First start only: the setup code is shown by (second terminal):  cat ~/AutoRAG/first_admin.token"
PYTHONPATH="$PWD" exec dbus-run-session -- bash -c 'gnome-keyring-daemon --unlock --components=secrets < "$1" >/dev/null; exec python -u -m autorag.app_main' _ "$word"
