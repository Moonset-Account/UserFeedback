#!/usr/bin/env bash
# 一键启动本地三源两席 + 静态核验入口（零依赖，仅需 Node >= 20）。
# 用法:
#   ./run.sh          启动（后台运行，日志写入 .run/launch.log）
#   ./run.sh stop     停止
#   ./run.sh logs     跟踪日志（Ctrl+C 退出跟踪，不会停止服务）
#   ./run.sh status   查看状态
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_DIR="$ROOT/.run"
PID_FILE="$RUN_DIR/launch.pid"
LOG_FILE="$RUN_DIR/launch.log"

mkdir -p "$RUN_DIR"

is_running() {
  [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null
}

case "${1:-start}" in
  start)
    if is_running; then
      echo "服务已在运行，PID=$(cat "$PID_FILE")"
      echo "入口: http://127.0.0.1:9200/index.html"
      exit 0
    fi
    # 若默认端口被其它进程占用，launch 会报错退出并写入日志。
    nohup node "$ROOT/servers/launch.mjs" > "$LOG_FILE" 2>&1 &
    echo $! > "$PID_FILE"
    sleep 1.2
    if is_running; then
      echo "已启动，PID=$(cat "$PID_FILE")，日志: $LOG_FILE"
      echo "浏览器核验入口: http://127.0.0.1:9200/index.html"
      echo "制作席:         http://127.0.0.1:9202/studio.html"
      echo "普通席:         http://127.0.0.1:9203/reader.html"
      echo "停止: ./run.sh stop"
    else
      echo "启动失败，最近日志："
      tail -n 40 "$LOG_FILE" || true
      rm -f "$PID_FILE"
      exit 1
    fi
    ;;
  stop)
    if is_running; then
      PID="$(cat "$PID_FILE")"
      kill -TERM "$PID" 2>/dev/null || true
      for _ in $(seq 1 20); do
        kill -0 "$PID" 2>/dev/null || break
        sleep 0.2
      done
      kill -KILL "$PID" 2>/dev/null || true
      echo "已停止 PID=$PID"
    else
      echo "服务未在运行"
    fi
    rm -f "$PID_FILE"
    ;;
  logs)
    exec tail -f "$LOG_FILE"
    ;;
  status)
    if is_running; then
      echo "运行中 PID=$(cat "$PID_FILE")"
      curl -fsS http://127.0.0.1:9200/health && echo
    else
      echo "未运行"
      exit 1
    fi
    ;;
  *)
    echo "未知参数: $1（支持 start|stop|logs|status）" >&2
    exit 2
    ;;
esac
