#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="${STUDIO_HOST:-127.0.0.1}"
PORT="${STUDIO_PORT:-8765}"

# 可选：本机私有配置（如 VELOTRACE_URL / VELOTRACE_API_KEY），不入库，见 .env.example
if [[ -f "$ROOT_DIR/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT_DIR/.env"
  set +a
fi

PYTHON_BIN="python3"
if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
fi

echo "=========================================="
echo "  VeloCut · 多智能体骑行剪辑工作台"
echo "  URL   : http://${HOST}:${PORT}"
echo "  Python: ${PYTHON_BIN}"
echo "  Root  : ${ROOT_DIR}"
echo "  VeloTrace: ${VELOTRACE_URL:-未配置}"
echo "=========================================="

exec "$PYTHON_BIN" "$ROOT_DIR/studio_server.py" --host "$HOST" --port "$PORT"
