#!/usr/bin/env bash
# Ensure the embedded Hindsight daemon is running (legacy operator entry point).
# agent3 normally starts this on demand; there is no separate systemd service.
set -euo pipefail
cd /data/agent3
exec env -u PYTHONPATH /data/envs/agent3/bin/python -c \
  'from agent3.infra.hindsight_embed import ensure_running; print(ensure_running())'
