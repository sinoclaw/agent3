#!/usr/bin/env bash
# Enable the repo's committed git hooks (run once per clone).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
chmod +x .githooks/* 2>/dev/null || true
echo "hooks enabled: core.hooksPath=$(git config core.hooksPath)"
