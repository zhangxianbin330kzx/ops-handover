#!/bin/bash
set -euo pipefail
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OPS_PYTHON_BIN="${OPS_PYTHON:-python3}"
cd "$PROJECT_DIR"
if [[ ! -f web/dist/index.html ]]; then
  printf '%s\n' '缺少 web/dist/index.html；请使用完整的已构建交付目录。' >&2
  exit 1
fi
"$OPS_PYTHON_BIN" - <<'PY'
from backend.app.config import Settings
if Settings.from_env().runtime_mode != 'production':
    raise SystemExit('生产启动要求 RUN_MODE / OPS_MODE 为 production。')
PY
exec bash scripts/run-with-reminders.sh -m gunicorn.app.wsgiapp --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 180 backend.wsgi:app
