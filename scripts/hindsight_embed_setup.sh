#!/usr/bin/env bash
# Prepare the embedded Hindsight deployment (no separate systemd service).
#  - creates the unprivileged `hindsight` user (pg0/initdb refuses root)
#  - lays out /data/hindsight (pg0 data, HF cache, tmp)
#  - seeds the HF cache from /root/.cache/huggingface when missing
# The agent3 process starts `hindsight-api` on demand via infra/hindsight_embed.py.
set -euo pipefail

DATA_DIR="${AGENT3_HINDSIGHT_DATA_DIR:-/data/hindsight}"
HINDSIGHT_USER="${AGENT3_HINDSIGHT_USER:-hindsight}"

if ! id "$HINDSIGHT_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$HINDSIGHT_USER"
fi

mkdir -p "$DATA_DIR"/{tmp,pg0,hf-cache,.cache,.config,.local/share}
if [ -z "$(ls -A "$DATA_DIR/hf-cache" 2>/dev/null || true)" ] && [ -d /root/.cache/huggingface ]; then
  cp -an /root/.cache/huggingface/. "$DATA_DIR/hf-cache/" 2>/dev/null || true
fi
chown -R "$HINDSIGHT_USER:$HINDSIGHT_USER" "$DATA_DIR"
chmod 700 "$DATA_DIR/pg0"

echo "embedded Hindsight ready: data_dir=$DATA_DIR user=$HINDSIGHT_USER"
echo "the agent3 process will start official hindsight-api (pg0 embedded database) on demand at http://127.0.0.1:${AGENT3_HINDSIGHT_PORT:-18899}"
