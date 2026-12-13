#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "[fow-bootstrap] Provisioning Python .venv..."
if [ ! -d ".venv" ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 .venv
  else
    python3 -m venv .venv
  fi
fi

if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -e ".[dev]"
else
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e ".[dev]"
fi

if [ "${SKIP_WEB:-0}" != "1" ] && command -v npm >/dev/null 2>&1; then
  echo "[fow-bootstrap] Installing Next.js 15 web dependencies..."
  npm --prefix web install
fi

echo "[fow-bootstrap] Running migration linter & unit tests..."
.venv/bin/fow migrate --check-only
.venv/bin/pytest tests/unit -v

echo "[fow-bootstrap] Ready. Next commands:"
echo "  .venv/bin/fow --help"
echo "  docker compose up -d"
