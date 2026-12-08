#!/usr/bin/env bash
# 一键本地流程：构建 -> 启动两个仅回环服务 -> 运行全部核验 -> 停止服务。
# 不联网、不安装依赖；仅使用系统自带 python3 与 node（node 缺失时运行时检查会明确报错）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATIC_PORT="${STATIC_PORT:-8000}"
RESOLVER_PORT="${RESOLVER_PORT:-8061}"
RUN_DIR="$ROOT/generated/run"
STATIC_LOG="$ROOT/generated/reports/static_server.out.log"
RESOLVER_LOG="$ROOT/generated/reports/resolver_server.out.log"

mkdir -p "$RUN_DIR" "$ROOT/generated/reports"

cleanup() {
  if [[ -f "$RUN_DIR/static.pid" ]]; then
    kill "$(cat "$RUN_DIR/static.pid")" 2>/dev/null || true
  fi
  if [[ -f "$RUN_DIR/resolver.pid" ]; then
    kill "$(cat "$RUN_DIR/resolver.pid")" 2>/dev/null || true
  fi
}
trap cleanup EXIT

echo "==> 1/4 合成构建"
python3 -I "$ROOT/build/build.py"

echo "==> 2/4 启动本地静态服务（127.0.0.1:$STATIC_PORT）"
python3 -I "$ROOT/tools/static_server.py" --port "$STATIC_PORT" \
  >"$STATIC_LOG" 2>&1 &
echo $! > "$RUN_DIR/static.pid"

echo "==> 3/4 启动内部解析服务（127.0.0.1:$RESOLVER_PORT）"
python3 -I "$ROOT/tools/resolver_server.py" --port "$RESOLVER_PORT" \
  >"$RESOLVER_LOG" 2>&1 &
echo $! > "$RUN_DIR/resolver.pid"

python3 -I - "$STATIC_PORT" "$RESOLVER_PORT" <<'PY'
import sys
import time
import urllib.request
static_port, resolver_port = int(sys.argv[1]), int(sys.argv[2])
targets = [
    (f"http://127.0.0.1:{static_port}/", "静态服务"),
    (f"http://127.0.0.1:{resolver_port}/healthz", "解析服务"),
]
for url, label in targets:
    for attempt in range(50):
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if resp.status == 200:
                    print(f"    {label} 已就绪（尝试 {attempt + 1} 次）")
                    break
        except OSError:
            time.sleep(0.1)
    else:
        raise SystemExit(f"{label} 在 {url} 未能就绪")
PY

echo "==> 4/4 运行端到端核验"
python3 -I "$ROOT/tools/verify.py" \
  --static-base "http://127.0.0.1:$STATIC_PORT" \
  --resolver-base "http://127.0.0.1:$RESOLVER_PORT"

echo
echo "全部核验通过。浏览器入口：http://127.0.0.1:$STATIC_PORT/"
echo "服务由本脚本托管，退出时自动停止；如需长期驻留请用 make serve。"
