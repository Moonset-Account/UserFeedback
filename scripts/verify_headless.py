#!/usr/bin/env python3
"""本地 headless 核验入口（可选）。

优先调用本机已安装的 headless 浏览器（Chrome/Chromium/Edge，macOS 常见路径），
打开 http://127.0.0.1:<port>/web/tests.html，等待页面把 window.__TEST_RESULT__
写入后通过 --dump-dom 抓取并判定退出码。全程只访问 localhost，不联网安装任何东西。

用法：
  python3 scripts/verify_headless.py            # 自动找浏览器、自动选端口
  python3 scripts/verify_headless.py --browser /path/to/Chrome --port 8123
若本机没有 headless 浏览器，脚本会提示直接用普通浏览器打开 tests.html。
"""

import argparse
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
]


def find_browser(explicit):
    if explicit:
        return explicit if os.path.exists(explicit) else None
    for path in CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def start_server(port):
    handler = http.server.SimpleHTTPRequestHandler
    # 切到工作区根目录，保证 URL 路径稳定
    os.chdir(ROOT)
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", port), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd


def run_headless(browser, url, timeout=30):
    with tempfile.TemporaryDirectory() as profile:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-background-networking",
            "--disable-default-apps",
            f"--user-data-dir={profile}",
            "--virtual-time-budget=4000",
            "--run-all-compositor-stages-before-draw",
            "--dump-dom",
            url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.stdout + proc.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", default=None)
    ap.add_argument("--port", type=int, default=8123)
    args = ap.parse_args()

    browser = find_browser(args.browser)
    if not browser:
        print("未找到本机 headless 浏览器。请用浏览器直接打开：")
        print(f"  {os.path.join(ROOT, 'web', 'tests.html')}")
        print("或先启动静态服务：python3 -m http.server 8123 --bind 127.0.0.1")
        return 2

    httpd = start_server(args.port)
    url = f"http://127.0.0.1:{args.port}/web/tests.html"
    try:
        dom = run_headless(browser, url)
    except subprocess.TimeoutExpired:
        print("headless 运行超时")
        return 2
    finally:
        httpd.shutdown()

    # dump-dom 输出序列化后的 DOM，结果 JSON 被写在 banner 文本与脚本日志中；
    # 直接从页面内嵌的 window 状态不可得，改为解析报告中的汇总文本与每条断言。
    m = re.search(r"核验通过</strong>：正确实现 (\d+) 个套件 / (\d+) 条断言全部通过；对照实现按预期失败 (\d+) 条", dom)
    if m:
        suites, assertions, control_failures = map(int, m.groups())
        result = {
            "ok": True,
            "suites": suites,
            "assertions": assertions,
            "controlExpectedFailures": control_failures,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    m2 = re.search(r"核验未通过</strong>：(.*?)</", dom)
    print("测试未通过：", m2.group(1) if m2 else "无法解析页面输出")
    bad = re.findall(r'class="check bad"[^>]*>([^<]+)', dom)
    for item in bad[:20]:
        print("  -", item.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
