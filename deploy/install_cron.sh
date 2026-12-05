#!/usr/bin/env bash
# Installs the scheduled jobs of one bot copy: the job pass every 15 minutes and the hidden-market search every hour.
# With the word "freelance" after the user name it also installs the freelance (orders) pass every 5 minutes.
# Run as root:  bash deploy/install_cron.sh <linux-user> [freelance]   (for example: bash deploy/install_cron.sh bot freelance)
# Safe to run again: lines of this copy are replaced, other cron lines of the user are kept. Without "freelance" the
# freelance line is left as it is, so a copy that has it keeps it.
set -eu

USER_NAME="${1:?usage: install_cron.sh <linux-user> [freelance]}"
WITH_FREELANCE="${2:-}"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
APP="$HOME_DIR/job-autofinder"
[ -x "$APP/deploy/run_pass.sh" ] || { echo "no $APP/deploy/run_pass.sh: copy the code first" >&2; exit 1; }
if [ "$WITH_FREELANCE" = "freelance" ]; then
  [ -x "$APP/deploy/run_freelance.sh" ] || { echo "no $APP/deploy/run_freelance.sh: copy the code first" >&2; exit 1; }
fi

PASS="*/15 * * * * $APP/deploy/run_pass.sh"
OUTREACH="7 * * * * $APP/deploy/run_outreach.sh"
FREELANCE="*/5 * * * * $APP/deploy/run_freelance.sh"

{
  if [ "$WITH_FREELANCE" = "freelance" ]; then
    crontab -u "$USER_NAME" -l 2>/dev/null | grep -v "$APP/deploy/run_pass.sh" | grep -v "$APP/deploy/run_outreach.sh" | grep -v "$APP/deploy/run_freelance.sh" || true
  else
    crontab -u "$USER_NAME" -l 2>/dev/null | grep -v "$APP/deploy/run_pass.sh" | grep -v "$APP/deploy/run_outreach.sh" || true
  fi
  echo "$PASS"
  echo "$OUTREACH"
  [ "$WITH_FREELANCE" = "freelance" ] && echo "$FREELANCE"
} | crontab -u "$USER_NAME" -

echo "installed for $USER_NAME:"
crontab -u "$USER_NAME" -l | grep "$APP/deploy/"
