#!/usr/bin/env bash
set -euo pipefail
PW="$(cat /root/.hermes/cache/scratch/hindsight_pg_pw.tmp)"
sudo -n -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DO \$do\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='hindsight') THEN
    CREATE ROLE hindsight LOGIN PASSWORD '$PW';
  ELSE
    ALTER ROLE hindsight WITH PASSWORD '$PW';
  END IF;
END \$do\$;
SQL
if ! sudo -n -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='hindsight'" | grep -q 1; then
  sudo -n -u postgres createdb -O hindsight hindsight
fi
sudo -n -u postgres psql -d hindsight -c 'CREATE EXTENSION IF NOT EXISTS vector'
sudo -n -u postgres psql -d hindsight -tAc "select extversion from pg_extension where extname='vector'"
