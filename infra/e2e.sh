#!/usr/bin/env bash
# Browser tests. Starts its own stack (project "synapse-e2e") with a scripted model, imports the
# synthetic company, runs Playwright, and removes the stack with its data.
#   KEEP=1 bash infra/e2e.sh     keeps the stack, to look at it on http://localhost:3100
set -euo pipefail
cd "$(dirname "$0")/.."

stack() { docker compose -p synapse-e2e --env-file infra/e2e.env "$@"; }
clean_up() { [ -n "${KEEP:-}" ] || stack --profile tools down -v --remove-orphans; }
trap clean_up EXIT

if [ -z "${SKIP_BUILD:-}" ]; then stack build api web; fi
stack up -d --wait --no-build db redis migrate api web || { stack logs --tail 50; exit 1; }
stack --profile tools run --rm admin seed-demo
stack --profile tools run --rm admin extract --repo synthetic/hayate-bin

# In a subshell: the clean-up needs the repository root.
(cd web && npx playwright test --project=e2e "$@")
