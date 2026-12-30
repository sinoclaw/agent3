#!/usr/bin/env bash
# Start a local Hindsight API server (agent³ memory layer) on 127.0.0.1:8899.
# LLM = DeepSeek (OpenAI-compatible), embeddings = local ONNX (multilingual-e5-small),
# reranker = rrf (no model), database = embedded pg0 (postgres).
set -euo pipefail
VENV=/data/envs/hindsight
PORT="${HINDSIGHT_PORT:-8899}"
KEY="$(/data/envs/agent3/bin/python -c "import yaml; print(yaml.safe_load(open('/root/.hermes/config.yaml'))['providers']['deepseek']['api_key'])")"
export -n PYTHONPATH || true
unset PYTHONPATH
if [ -z "${HINDSIGHT_API_DATABASE_URL:-}" ] && [ -f /root/.hermes/cache/scratch/hindsight_pg_pw.tmp ]; then
  export HINDSIGHT_API_DATABASE_URL="postgresql://hindsight:$(cat /root/.hermes/cache/scratch/hindsight_pg_pw.tmp)@127.0.0.1:5432/hindsight"
fi
export HINDSIGHT_API_LLM_PROVIDER=deepseek
export HINDSIGHT_API_LLM_API_KEY="$KEY"
export HINDSIGHT_API_LLM_MODEL="${HINDSIGHT_LLM_MODEL:-deepseek-flash}"
export HINDSIGHT_API_EMBEDDINGS_PROVIDER=onnx
export HINDSIGHT_API_RERANKER_PROVIDER=rrf
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
exec "$VENV/bin/hindsight-api" --host 127.0.0.1 --port "$PORT"
