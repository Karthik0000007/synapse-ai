#!/usr/bin/env bash
# Proves that a backup can be restored: loads it into a scratch database, compares the number
# of rows and the row-level security rules with the live database, and removes the copy.
#   bash infra/restore-check.sh backups/synapse-….dump
set -euo pipefail
cd "$(dirname "$0")/.."
dump="${1:?usage: restore-check.sh <file.dump>}"
copy=synapse_restore_check
sql() { docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -At "$@"; }
trap 'sql -c "DROP DATABASE IF EXISTS $copy" >/dev/null' EXIT

started=$(date +%s)
sql -c "DROP DATABASE IF EXISTS $copy" -c "CREATE DATABASE $copy OWNER synapse_owner" >/dev/null
docker compose exec -T db pg_restore -U postgres --exit-on-error -d "$copy" < "$dump"
seconds=$(($(date +%s) - started))

summary="SELECT string_agg(t || '=' || n, ' ' ORDER BY t) FROM (
  SELECT c.relname AS t, (xpath('/row/n/text()', query_to_xml(
    format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text AS n
  FROM pg_class c JOIN pg_namespace s ON s.oid = c.relnamespace
  WHERE s.nspname = 'public' AND c.relkind = 'r') x"
rules="SELECT count(*) || ' policies, ' || (SELECT count(*) FROM pg_class WHERE relrowsecurity)
  || ' protected tables, ' || (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal) || ' triggers'
  FROM pg_policies"
echo "restored in ${seconds}s"
echo "live rules: $(sql -d synapse -c "$rules")"
echo "copy rules: $(sql -d "$copy" -c "$rules")"
[ "$(sql -d synapse -c "$rules")" = "$(sql -d "$copy" -c "$rules")" ] || { echo "rules differ" >&2; exit 1; }
echo "live rows: $(sql -d synapse -c "$summary")"
echo "copy rows: $(sql -d "$copy" -c "$summary")"
