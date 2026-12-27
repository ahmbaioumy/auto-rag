#!/usr/bin/env bash
# Pack a folder and encrypt it for the holder of the private key: the repository and its artifacts are public.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$2"
tar -czf "$2/data.tgz" -C "$1" .
openssl rand -hex 32 > "$2/pass"
openssl enc -aes-256-cbc -pbkdf2 -in "$2/data.tgz" -out "$2/data.enc" -pass "file:$2/pass"
openssl pkeyutl -encrypt -pubin -inkey "$here/public.pem" -pkeyopt rsa_padding_mode:oaep -in "$2/pass" -out "$2/pass.enc"
rm -f "$2/data.tgz" "$2/pass"
