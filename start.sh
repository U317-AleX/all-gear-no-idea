#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

VENV_PYTHON="$PROJECT_ROOT/.venv/bin/python"

if [ ! -x "$VENV_PYTHON" ]; then
  echo "[1/2] 首次启动：正在创建本地虚拟环境 .venv ..."
  python3 -m venv .venv
  echo "[2/2] 正在安装项目依赖 ..."
  "$VENV_PYTHON" -m pip install -e . --quiet
fi

exec "$VENV_PYTHON" -m pencilcase_audit "$@"
