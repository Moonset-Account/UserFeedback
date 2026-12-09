#!/usr/bin/env bash
# 一键核验：语法检查 -> 单元测试 -> 真实浏览器 E2E（自动启动本地静态服务与无头 Chrome）。
# 仅使用本机 localhost 与合成数据；不联网、不安装依赖。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "=========================================================="
echo " 场次就绪 / 刻度懒加载 — 核验脚本"
echo " 工作目录: $ROOT_DIR"
echo " Node: $(node --version 2>/dev/null || echo '未找到 node')"
echo " Python: $(python3 --version 2>/dev/null || echo '未找到 python3')"
echo "=========================================================="

echo ""
echo "[1/3] JavaScript 语法检查（node --check）"
SYNTAX_FAILED=0
while IFS= read -r file; do
  if ! node --check "$file"; then
    echo "  语法错误: $file"
    SYNTAX_FAILED=1
  fi
done < <(find src tests -type f \( -name '*.js' -o -name '*.mjs' \) | sort)
if [ "$SYNTAX_FAILED" -ne 0 ]; then
  echo "语法检查未通过，终止。"
  exit 1
fi
echo "  全部 JS/MJS 文件语法通过。"

echo ""
echo "[2/3] 单元测试（node:test，纯逻辑：场次解析 / 标签 / 刻度目录 / 加载器去重）"
# 显式 glob，兼容不同 Node 版本对 `node --test <目录>` 的参数处理差异。
# shellcheck disable=SC2086
node --test tests/unit/*.test.mjs

echo ""
echo "[3/3] 真实浏览器 E2E（CDP 驱动本机 Chrome；刻度脚本注入 300ms 延迟）"
# 允许通过环境变量覆盖 Chrome 路径或延迟。
export SCALE_E2E_DELAY_MS="${SCALE_E2E_DELAY_MS:-300}"
node tests/e2e/run-e2e.mjs

echo ""
echo "=========================================================="
echo " 全部核验完成。手动浏览入口："
echo "   bash scripts/serve.sh            # 普通静态服务"
echo "   npm run serve:slow-scale         # 带 300ms 刻度延迟的复现服务"
echo " 然后打开 http://127.0.0.1:8123/index.html"
echo "=========================================================="
