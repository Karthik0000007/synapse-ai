#!/bin/bash
# Runs once, when the database volume is first created (docker-entrypoint-initdb.d).
# Three roles (PLAN.md §7):
#   synapse_owner  - owns the schema; Alembic migrations run as this role
#   synapse_app    - the API; NOBYPASSRLS
#   synapse_worker - Celery; NOBYPASSRLS
# A .sh script rather than .sql so that passwords come from the environment.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner_pw="$SYNAPSE_OWNER_PASSWORD" \
  -v app_pw="$SYNAPSE_APP_PASSWORD" \
  -v worker_pw="$SYNAPSE_WORKER_PASSWORD" <<'EOSQL'
CREATE ROLE synapse_owner  LOGIN PASSWORD :'owner_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE synapse_app    LOGIN PASSWORD :'app_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE synapse_worker LOGIN PASSWORD :'worker_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

CREATE DATABASE synapse      OWNER synapse_owner;
CREATE DATABASE synapse_test OWNER synapse_owner;

-- pgvector is not a trusted extension, so the superuser creates it here.
\connect synapse
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\connect synapse_test
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
