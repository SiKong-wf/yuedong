#!/usr/bin/env bash
# Agent CI 入口：单元测试、字节码编译、Compose 配置校验。
# 适用于 GitHub Actions（ubuntu）与 Windows Git Bash，均需在仓库根目录执行。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/agent"

# 选择 Python：Windows Git Bash 用 .venv/Scripts，Linux/macOS 用 .venv/bin，都没有时退回 uv run
if [ -x ".venv/Scripts/python.exe" ]; then
  PYTHON=".venv/Scripts/python.exe"
  echo "使用 $PYTHON"
  "$PYTHON" -m pytest -q
  "$PYTHON" -m compileall -q app evals ops_mcp tests
elif [ -x ".venv/bin/python" ]; then
  PYTHON=".venv/bin/python"
  echo "使用 $PYTHON"
  "$PYTHON" -m pytest -q
  "$PYTHON" -m compileall -q app evals ops_mcp tests
elif command -v uv >/dev/null 2>&1; then
  echo "使用 uv run"
  uv run --extra ops pytest -q
  uv run --extra ops python -m compileall -q app evals ops_mcp tests
else
  echo "未找到 agent/.venv 或 uv，请先执行 uv sync" >&2
  exit 1
fi

cd "$ROOT"
if [ ! -f .env.compose ]; then
  cp .env.compose.example .env.compose
fi
docker compose --env-file .env.compose config >/dev/null
echo "CI OK"
