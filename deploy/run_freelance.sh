#!/usr/bin/env bash
# Cron entry point of the freelance pass (orders from exchanges); cron runs it every 5 minutes (see docs/deployment.md).
# Working hours only (06:00-16:59 Moscow, so the night's orders are waiting by 07:00), a short random delay, never two passes at once.
# The vacancy pass (run_pass.sh) and the hidden market (run_outreach.sh) are separate.
set -u
cd "$(dirname "$0")/.."

HOUR=$(TZ=Europe/Moscow date +%H)
if [ "$((10#$HOUR))" -lt 6 ] || [ "$((10#$HOUR))" -ge 17 ]; then
  exit 0
fi

sleep $((RANDOM % 20))    # a short random delay so requests do not land on exact minutes

mkdir -p data
exec 9>data/freelance.lock
flock -n 9 || exit 0      # a previous freelance pass is still running

{
  echo "--- $(date -u +%FT%TZ)"
  PYTHONUTF8=1 ./.venv/bin/python -m jobbot.freelance.run
} >> data/freelance.log 2>&1
