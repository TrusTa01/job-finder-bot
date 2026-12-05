#!/usr/bin/env bash
# ClamAV signature databases for the server. The server's IP is blocked by the ClamAV CDN (freshclam gets 403), so run this
# on a computer with working access: it downloads the databases and copies them to the server. Run every few days
# (the daily database changes several times a day). The files are signed; clamscan refuses a tampered one.
# Usage: bash tools/push_clamav_db.sh [ssh-host, default ja-root]
set -euo pipefail
HOST="${1:-ja-root}"
DIR="${CLAMAV_DB_CACHE:-$HOME/.cache/clamav-db}"   # kept between runs, files are overwritten
mkdir -p "$DIR"
for f in main.cvd daily.cvd bytecode.cvd; do
  curl -fsS -L -A "ClamAV/1.5.4 (OS: linux-gnu, ARCH: x86_64, CPU: x86_64)" -o "$DIR/$f" "https://database.clamav.net/$f"
done
scp -q "$DIR"/main.cvd "$DIR"/daily.cvd "$DIR"/bytecode.cvd "$HOST:/var/lib/clamav/"
ssh "$HOST" 'chown clamav:clamav /var/lib/clamav/*.cvd && clamscan --version'
