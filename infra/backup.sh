#!/usr/bin/env bash
# Writes backups/synapse-<UTC time>.dump and the list of deletions, and removes backups older
# than BACKUP_DAYS (default 30, see docs/privacy-and-data-flow.md).
set -euo pipefail
cd "$(dirname "$0")/.."
folder="${BACKUP_DIR:-backups}"
days="${BACKUP_DAYS:-30}"
[[ "$days" =~ ^[0-9]+$ ]] || { echo "BACKUP_DAYS must be a number" >&2; exit 2; }
umask 077
mkdir -p "$folder"
name="$folder/synapse-$(date -u +%Y%m%dT%H%M%SZ)"

docker compose exec -T db pg_dump -U postgres -Fc synapse > "$name.partial"
docker compose exec -T db pg_restore --list < "$name.partial" > /dev/null  # readable to the end
mv "$name.partial" "$name.dump"
# Newer than any backup, so that a restore cannot bring deleted documents back.
docker compose --profile tools run --rm -T --no-deps admin export-deletions > "$folder/deletions.partial"
mv "$folder/deletions.partial" "$folder/deletions.csv"
find "$folder" -maxdepth 1 -name 'synapse-*.dump' -mtime "+$days" -delete
echo "$name.dump ($(du -h "$name.dump" | cut -f1))"
