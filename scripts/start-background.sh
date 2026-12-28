#!/bin/bash
# Linux 现场手动启动入口。继承当前服务账号的 OPS_PYTHON、OPS_DB_PATH 等配置。
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

log_dir="$HOME/ops-logs"
log_file="$log_dir/ops.log"
pid_file="$log_dir/ops.pid"
mkdir -p -- "$log_dir"
for tool in flock curl nohup; do
  command -v "$tool" >/dev/null || { echo "启动需要 $tool，请检查现场环境。" >&2; exit 1; }
done

# 启动器继承 fd 9；它退出后内核释放锁，旧 PID 文件不会妨碍下次启动。
exec 9>>"$log_dir/ops.start.lock"
if ! flock -n 9; then
  printf '已有后台服务正在启动或运行。日志：%s\n' "$log_file"
  exit 0
fi
if (: > /dev/tcp/127.0.0.1/8000) 2>/dev/null; then
  echo '127.0.0.1:8000 已被占用。请核实当前服务，避免重复启动。' >&2
  exit 1
fi

export PYTHONUNBUFFERED=1
export GUNICORN_CMD_ARGS="${GUNICORN_CMD_ARGS:+$GUNICORN_CMD_ARGS }--access-logfile -"
nohup bash scripts/start-production.sh </dev/null >>"$log_file" 2>&1 &
pid=$!
if ! printf '%s\n' "$pid" >"$pid_file"; then
  kill -TERM "$pid" 2>/dev/null || true
  exit 1
fi

for ((i=0; i<20; i++)); do
  if ! kill -0 "$pid" 2>/dev/null; then
    rm -f -- "$pid_file"
    printf '启动器已退出，请查看日志：%s\n' "$log_file" >&2
    exit 1
  fi
  if curl --noproxy '*' -fsS --max-time 1 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    printf 'OPS 已后台启动（PID %s），健康检查通过。\n日志：%s\n' "$pid" "$log_file"
    exit 0
  fi
  sleep 0.5
done
printf '启动器 PID %s 仍在运行，健康检查尚未通过。请查看日志：%s\n' "$pid" "$log_file" >&2
exit 1
