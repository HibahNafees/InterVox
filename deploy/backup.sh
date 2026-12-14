#!/bin/bash
# MySQL dump from the compose stack (daily from cron, and before each deploy).
# Keeps 14 days, and always at least the newest 14 dumps.
# cron (root on the devbox, since .env is root-only):
#   0 3 * * * /srv/intervox/deploy/backup.sh >> /var/log/intervox-backup.log 2>&1
# Oracle VM: 0 3 * * * $HOME/InterVox/deploy/backup.sh
set -euo pipefail
# Dumps hold user data: root-only files (600) in a root-only folder (700) (T-155).
umask 077
cd "$(dirname "$0")/.."
mkdir -p "$HOME/backups"
chmod 700 "$HOME/backups"
# The time is in the name, so a second backup the same day (e.g. before a
# deploy) never replaces an earlier one (T-211).
out="$HOME/backups/db-$(date +%F-%H%M%S).sql.gz"
tmp="$out.partial"
# A failed dump must not replace a good backup or count towards the 14 kept.
if ! docker compose exec -T db sh -c 'mysqldump --single-transaction --no-tablespaces -u mock -p"$MYSQL_PASSWORD" mock_interviewer' \
  | gzip > "$tmp"; then
  rm -f "$tmp"
  echo "$(date -Is) backup FAILED" >&2
  exit 1
fi
mv "$tmp" "$out"
# Older than 14 days and not among the newest 14: deleted.
ls -1t "$HOME"/backups/db-*.sql.gz | tail -n +15 | while IFS= read -r f; do
  if [ -n "$(find "$f" -mtime +13)" ]; then rm -- "$f"; fi
done
echo "$(date -Is) backup ok: $out ($(stat -c %s "$out") bytes)"
