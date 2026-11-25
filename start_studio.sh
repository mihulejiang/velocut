#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="${STUDIO_HOST:-127.0.0.1}"
PORT="${STUDIO_PORT:-8765}"

PYTHON_BIN="python3"
if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
fi

echo "=========================================="
echo "  SAFA Cycling Vlog Studio · 多智能体工作台"
echo "  URL   : http://${HOST}:${PORT}"
echo "  Python: ${PYTHON_BIN}"
echo "  Root  : ${ROOT_DIR}"
echo "=========================================="

exec "$PYTHON_BIN" "$ROOT_DIR/studio_server.py" --host "$HOST" --port "$PORT"
