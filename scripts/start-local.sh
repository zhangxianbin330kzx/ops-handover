#!/bin/bash
set -euo pipefail
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OPS_PYTHON_BIN="${OPS_PYTHON:-python3}"
cd "$PROJECT_DIR"
printf '%s\n' '仅供临时联调：即将运行 Flask 开发服务器。生产请使用 start-production.sh。'
exec bash scripts/run-with-reminders.sh -m backend.app.main
