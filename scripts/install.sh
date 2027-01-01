#!/usr/bin/env bash
# agent3 one-command installer.
#
#   ./scripts/install.sh                 # default extras + Chromium + Hindsight runtime (root)
#   ./scripts/install.sh --minimal       # gateway + core provider extras only
#   ./scripts/install.sh --full          # all practical extras (adds claude/lsp/shell/cua)
#   ./scripts/install.sh --no-browser    # skip Playwright Chromium
#   ./scripts/install.sh --no-hindsight  # skip embedded Hindsight runtime setup
#   ./scripts/install.sh --dry-run       # print actions, change nothing
#
# Environment overrides:
#   AGENT3_VENV              venv path (default: <repo>/.venv)
#   AGENT3_HOME              agent3 home (default: ~/.agent3)
#   AGENT3_HINDSIGHT_DATA_DIR default: /data/hindsight
#   PIP_INDEX_URL            pip index (default: https://pypi.tuna.tsinghua.edu.cn/simple)
#   PYTHON                   python >= 3.13 executable (default: auto-detect)
set -euo pipefail

usage() {
  cat <<'EOF'
agent3 one-command installer.

  ./scripts/install.sh                 default extras + Chromium + Hindsight runtime (root)
  ./scripts/install.sh --minimal       gateway + core provider extras only
  ./scripts/install.sh --full          all practical extras (adds claude/lsp/shell/cua)
  ./scripts/install.sh --no-browser    skip Playwright Chromium
  ./scripts/install.sh --no-hindsight  skip embedded Hindsight runtime setup
  ./scripts/install.sh --service       write a systemd unit (root)
  ./scripts/install.sh --dry-run       print actions, change nothing

Environment overrides:
  AGENT3_VENV               venv path (default: <repo>/.venv)
  AGENT3_HOME               agent3 home (default: ~/.agent3)
  AGENT3_HINDSIGHT_DATA_DIR default: /data/hindsight
  PIP_INDEX_URL             pip index (default: Tsinghua mirror)
  PYTHON                    python >= 3.13 executable (default: auto-detect)
EOF
}

MINIMAL_EXTRAS="gateway,openai,providers"
DEFAULT_EXTRAS="gateway,openai,providers,browser,vision,tts,tui,acp,cognition"
FULL_EXTRAS="gateway,openai,providers,browser,vision,tts,tui,acp,cognition,claude,lsp,shell,cua"

mode="default"
with_browser=1
with_hindsight=1
dry_run=0
with_service=0
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv="${AGENT3_VENV:-$repo/.venv}"
home_dir="${AGENT3_HOME:-$HOME/.agent3}"
hindsight_data="${AGENT3_HINDSIGHT_DATA_DIR:-/data/hindsight}"
python_bin="${PYTHON:-}"
pip_index="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"

while [ $# -gt 0 ]; do
  case "$1" in
    --minimal) mode="minimal" ;;
    --full) mode="full" ;;
    --default) mode="default" ;;
    --no-browser) with_browser=0 ;;
    --no-hindsight) with_hindsight=0 ;;
    --service) with_service=1 ;;
    --dry-run) dry_run=1 ;;
    --venv)
      shift
      [ $# -gt 0 ] || { echo "--venv needs a path" >&2; exit 2; }
      venv="$1"
      ;;
    --home)
      shift
      [ $# -gt 0 ] || { echo "--home needs a path" >&2; exit 2; }
      home_dir="$1"
      ;;
    --hindsight-data)
      shift
      [ $# -gt 0 ] || { echo "--hindsight-data needs a path" >&2; exit 2; }
      hindsight_data="$1"
      ;;
    --python)
      shift
      [ $# -gt 0 ] || { echo "--python needs a path" >&2; exit 2; }
      python_bin="$1"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

case "$mode" in
  minimal) extras="$MINIMAL_EXTRAS" ;;
  full) extras="$FULL_EXTRAS" ;;
  *) extras="$DEFAULT_EXTRAS" ;;
esac
if [ "$with_browser" -eq 0 ]; then
  extras="$(printf '%s' "$extras" | tr ',' '\n' | grep -vx browser | paste -sd, -)"
fi

run() {
  if [ "$dry_run" -eq 1 ]; then
    printf '[dry-run] '
    printf '%q ' "$@"
    printf '\n'
  else
    "$@"
  fi
}

say() { printf '[install] %s\n' "$*"; }

if [ -z "$python_bin" ]; then
  for candidate in python3.14 python3.13 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      python_bin="$(command -v "$candidate")"
      break
    fi
  done
fi
if [ -z "$python_bin" ] || ! command -v "$python_bin" >/dev/null 2>&1; then
  echo "Python >= 3.13 is required (set PYTHON=/path/to/python3.13+)" >&2
  exit 1
fi
if [ "$dry_run" -eq 0 ]; then
  "$python_bin" - <<'PY'
import sys
if sys.version_info < (3, 13):
    raise SystemExit(f"agent3 requires Python >= 3.13, got {sys.version.split()[0]}")
PY
fi

say "repo=$repo"
say "venv=$venv"
say "home=$home_dir"
say "extras=$extras"
say "python=$python_bin"

if [ ! -d "$venv" ]; then
  say "creating virtualenv"
  run "$python_bin" -m venv "$venv"
fi
py="$venv/bin/python"
pip_bin="$venv/bin/pip"

say "installing agent3 (editable) with extras: $extras"
run "$pip_bin" install --upgrade pip -i "$pip_index"
run "$pip_bin" install -e "$repo[$extras]" -i "$pip_index"

if [ "$with_browser" -eq 1 ]; then
  playwright_host="${PLAYWRIGHT_DOWNLOAD_HOST:-https://npmmirror.com/mirrors/playwright}"
  say "installing Playwright Chromium"
  run env "PLAYWRIGHT_DOWNLOAD_HOST=$playwright_host" "$py" -m playwright install chromium
fi

say "preparing agent3 home: $home_dir"
run mkdir -p "$home_dir" "$home_dir/skills"
run chmod 700 "$home_dir"
if [ ! -f "$home_dir/providers.yaml" ]; then
  if [ "$dry_run" -eq 1 ]; then
    echo "[dry-run] create $home_dir/providers.yaml (0600, template)"
  else
    cat > "$home_dir/providers.yaml" <<'YAML'
# agent3 provider credentials (keep this file 0600, never commit it).
# Built-in providers work without entries when their env keys are set:
#   AGENT3_PROVIDER_DEEPSEEK_API_KEY, AGENT3_PROVIDER_OPENAI_API_KEY, ...
# Example:
# providers:
#   deepseek:
#     base_url: https://api.deepseek.com/v1
#     api_key: "sk-..."
#     api_mode: openai
YAML
    chmod 600 "$home_dir/providers.yaml"
  fi
else
  say "providers.yaml already exists — left untouched"
fi

if [ "$with_hindsight" -eq 1 ]; then
  if [ "$(id -u)" -eq 0 ] && [ -x "$repo/scripts/hindsight_embed_setup.sh" ]; then
    say "preparing embedded Hindsight runtime at $hindsight_data"
    run env "AGENT3_HINDSIGHT_DATA_DIR=$hindsight_data" \
      "$repo/scripts/hindsight_embed_setup.sh"
  else
    say "Hindsight runtime setup skipped (needs root + scripts/hindsight_embed_setup.sh);"
    say "install hindsight-api-slim + pg0-embedded into a Python 3.12 env and set AGENT3_HINDSIGHT_*"
  fi
fi

if [ "$with_service" -eq 1 ]; then
  if [ "$(id -u)" -ne 0 ]; then
    echo "--service requires root (writing /etc/systemd/system)" >&2
    exit 1
  fi
  unit="${AGENT3_UNIT_NAME:-agent3-gateway}"
  service_path="/etc/systemd/system/${unit}.service"
  say "writing systemd unit: $service_path"
  if [ "$dry_run" -eq 1 ]; then
    echo "[dry-run] write $service_path (ExecStart=$venv/bin/agent3 gateway)"
  else
    cat > "$service_path" <<UNIT
[Unit]
Description=agent3 IM gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$repo
Environment=PYTHONPATH=$repo/third_party/harness2
Environment=PATH=$venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=$venv/bin/agent3 gateway --config $repo/agent3-gateway.yaml --model ${AGENT3_MODEL:-deepseek-flash} --memory-bank ${AGENT3_MEMORY_BANK:-agent3} --output $repo/gateway_runs --security ${AGENT3_SECURITY:-system}
Restart=on-failure
RestartSec=5
KillMode=process

[Install]
WantedBy=multi-user.target
UNIT
    run systemctl daemon-reload
    say "enable with: systemctl enable --now ${unit}"
  fi
fi

say "verifying installation"
run "$venv/bin/agent3" --version

say "done. next: configure providers.yaml / provider env, then run:"
say "  $venv/bin/agent3 doctor"
