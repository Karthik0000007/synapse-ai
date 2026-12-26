#!/usr/bin/env bash
# Creates an extra database in the running db container, if it does not exist yet.
#   bash infra/docker/create-database.sh synapse_eval
set -euo pipefail
name="$1"
[[ "$name" =~ ^synapse_[a-z0-9_]+$ ]] || { echo "bad name: $name" >&2; exit 2; }
sql() { docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -At "$@"; }
if [ -z "$(sql -c "SELECT 1 FROM pg_database WHERE datname = '$name'")" ]; then
  sql -c "CREATE DATABASE $name OWNER synapse_owner"
fi
sql -d "$name" -c "CREATE EXTENSION IF NOT EXISTS vector" -c "REVOKE CREATE ON SCHEMA public FROM PUBLIC" >/dev/null
