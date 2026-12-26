#!/usr/bin/env bash
# Starts or updates the production stack on this server. See docs/deployment-guide.md.
#   bash infra/deploy.sh           check the settings, back up, build, migrate, start
#   bash infra/deploy.sh check     only check the settings
set -euo pipefail
cd "$(dirname "$0")/.."
env_file="${SYNAPSE_ENV_FILE:-.env}"
[ -f "$env_file" ] || { echo "missing $env_file" >&2; exit 1; }

value() { sed -n "s/^$1=//p" "$env_file" | tail -1; }
problems=()
for name in POSTGRES_PASSWORD SYNAPSE_OWNER_PASSWORD SYNAPSE_APP_PASSWORD SYNAPSE_WORKER_PASSWORD \
  SYNAPSE_REDACTION_SECRET; do
  v="$(value "$name")"
  [ "${#v}" -ge 24 ] || problems+=("$name must have at least 24 characters")
  [[ "$v" != *dev-only* ]] || problems+=("$name still has the development value")
done
for name in SYNAPSE_DOMAIN SYNAPSE_ACME_EMAIL; do
  [ -n "$(value "$name")" ] || problems+=("$name is empty")
done
[ "$(value SYNAPSE_LLM_PROVIDER)" != fake ] || problems+=("SYNAPSE_LLM_PROVIDER=fake is for demos")
[ "$(value SYNAPSE_LLM_CACHE)" != true ] || problems+=("SYNAPSE_LLM_CACHE must be false")
[ -z "$(value SYNAPSE_DEMO_PASSWORD)" ] || problems+=("remove SYNAPSE_DEMO_PASSWORD")
if [ ${#problems[@]} -gt 0 ]; then
  printf 'not ready: %s\n' "${problems[@]}" >&2
  exit 1
fi
echo "settings are ready for production"
[ "${1:-}" != check ] || exit 0

stack() { docker compose --env-file "$env_file" -f docker-compose.yml -f docker-compose.prod.yml "$@"; }
stack build --pull
if stack ps --status running db --quiet | grep -q .; then bash infra/backup.sh; fi
stack up -d --wait --remove-orphans
stack ps
