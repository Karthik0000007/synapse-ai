#!/usr/bin/env bash
# Replaces the live database with a backup, then deletes again what was deleted since.
#   CONFIRM=replace bash infra/restore.sh backups/synapse-….dump
set -euo pipefail
cd "$(dirname "$0")/.."
dump="${1:?usage: restore.sh <file.dump>}"
[ "${CONFIRM:-}" = replace ] || { echo "this replaces the live database: set CONFIRM=replace" >&2; exit 2; }
folder="${BACKUP_DIR:-backups}"
sql() { docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -At "$@"; }
admin() { docker compose --profile tools run --rm -T --no-deps admin "$@"; }

docker compose stop api worker
# The newest list of deletions: from the live database if it can be read, else the last copy.
list="$folder/deletions.csv"
if admin export-deletions > "$folder/deletions.partial"; then
  mv "$folder/deletions.partial" "$list"
else
  rm -f "$folder/deletions.partial"
  echo "the live database cannot be read; using $list" >&2
fi
[ -s "$list" ] || { echo "no list of deletions: deleted documents would come back" >&2; exit 1; }

sql -c "CREATE DATABASE synapse_restoring OWNER synapse_owner" >/dev/null
docker compose exec -T db pg_restore -U postgres --exit-on-error -d synapse_restoring < "$dump"
old="synapse_replaced_$(date -u +%Y%m%d%H%M%S)"
sql -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'synapse'" \
  -c "ALTER DATABASE synapse RENAME TO $old" -c "ALTER DATABASE synapse_restoring RENAME TO synapse" >/dev/null
docker compose run --rm migrate
admin apply-deletions < "$list"
docker compose up -d --wait api worker
echo "restored. The previous database is kept as $old; drop it when you no longer need it."
