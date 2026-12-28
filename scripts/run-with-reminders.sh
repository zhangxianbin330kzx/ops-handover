#!/bin/bash
set -euo pipefail

# 内部启动器：管理 Web、提醒与自动采集，任一退出时停止其余进程。
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OPS_PYTHON_BIN="${OPS_PYTHON:-python3}"
cd "$PROJECT_DIR"

if [[ $# -eq 0 ]]; then
  printf '%s\n' '缺少 Web 服务启动参数，请使用 start-production.sh 或 start-local.sh。' >&2
  exit 1
fi

# 在三个子进程启动前完成同一数据库的模式校验与增量初始化。
"$OPS_PYTHON_BIN" - <<'PY'
from backend.app.config import Settings
from backend.app.store import Store
settings = Settings.from_env()
Store(settings.database).initialize(runtime_mode=settings.runtime_mode)
PY

web_pid=''
reminder_pid=''
collection_pid=''
cleanup() {
  trap - EXIT INT TERM
  for child_pid in "$web_pid" "$reminder_pid" "$collection_pid"; do
    if [[ -n "$child_pid" ]] && kill -0 "$child_pid" 2>/dev/null; then
      kill -TERM "$child_pid" 2>/dev/null || true
    fi
  done
  for child_pid in "$web_pid" "$reminder_pid" "$collection_pid"; do
    if [[ -n "$child_pid" ]]; then
      wait "$child_pid" 2>/dev/null || true
    fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$OPS_PYTHON_BIN" "$@" &
web_pid=$!
"$OPS_PYTHON_BIN" -m backend.reminder_worker &
reminder_pid=$!
"$OPS_PYTHON_BIN" -m backend.collection_worker &
collection_pid=$!
printf '%s\n' 'Web、未确认提醒与自动采集服务已启动；可在页面设置中查看后台服务状态。'

while kill -0 "$web_pid" 2>/dev/null && kill -0 "$reminder_pid" 2>/dev/null && kill -0 "$collection_pid" 2>/dev/null; do
  sleep 1
done

printf '%s\n' 'Web、提醒或自动采集进程已退出，正在停止其余进程；请检查日志后重新启动。' >&2
exit 1
