#!/usr/bin/env bash
# Regenerate requirements.lock.txt from the dev venv (third-party pins only).
# Used by CI (cache key) and by `agent3 security scan --requirements`.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
version="$("$PY" -c "import pathlib, tomllib; print(tomllib.loads(pathlib.Path('pyproject.toml').read_text())['project']['version'])")"
{
  echo "# agent3 ${version} — dev venv dependency lock (third-party pins only)"
  echo "# regenerate with: scripts/update-lock.sh"
  "$PY" -m pip freeze --exclude-editable 2>/dev/null | grep -v -E '^(agent3|-[e])' | sort -f
} > requirements.lock.txt
echo "wrote requirements.lock.txt ($(grep -c '==' requirements.lock.txt) pins, agent3 ${version})"
