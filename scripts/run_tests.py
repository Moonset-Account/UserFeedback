#!/usr/bin/env python3
"""
run_tests.py —— 在真实 headless Chrome 中运行浏览器测试（合成数据、仅 localhost）。
流程：启动本地静态服务 -> headless Chrome 打开 tests/test.html ->
      等待 window.__testDone -> 抓取 DOM 中的测试结果 -> 按通过/失败退出。
不安装任何依赖、不访问外部地址。
"""
import argparse
import functools
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import http.server

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
]


def pick_chrome(explicit):
    if explicit:
        return explicit
    for p in CHROME_CANDIDATES:
        if os.path.exists(p) and os.access(p, os.X_OK):
            return p
    return None


def free_port():
    with socketserver.TCPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as s:
        return s.server_address[1]


def start_server(port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=ROOT)
    httpd = socketserver.TCPServer(("127.0.0.1", port), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd


def run_chrome(chrome, url, timeout):
    # 两次尝试：新/旧 headless 模式在不同 Chrome 版本上可用性不同。
    modes = ["--headless=new", "--headless"]
    last = ""
    for mode in modes:
        with tempfile.TemporaryDirectory(prefix="chrome-profile-") as profile:
            cmd = [
                chrome,
                mode,
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-sync",
                f"--user-data-dir={profile}",
                "--run-all-compositor-stages-before-draw",
                "--virtual-time-budget=15000",
                "--dump-dom",
                url,
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                continue
            out = proc.stdout + proc.stderr
            status, _ = extract(out)
            if re.match(r"\d+ 通过 / \d+ 失败", status):
                return out
            last = out
    return last


def extract(dom):
    m = re.search(r'<div id="test-status"[^>]*>(.*?)</div>', dom, re.S)
    status = m.group(1).strip() if m else ""
    m2 = re.search(r'<pre id="test-results"[^>]*>(.*?)</pre>', dom, re.S)
    body = m2.group(1) if m2 else ""
    body = body.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").replace("&quot;", '"')
    return status, body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--timeout", type=int, default=60)
    args = ap.parse_args()

    chrome = pick_chrome(args.chrome)
    if not chrome:
        print("未找到 Chrome/Chromium，可用 --chrome 指定浏览器二进制路径。", file=sys.stderr)
        return 2

    port = free_port()
    httpd = start_server(port)
    url = f"http://127.0.0.1:{port}/tests/test.html"
    print(f"[runner] 本地服务: http://127.0.0.1:{port}/")
    print(f"[runner] 浏览器: {chrome}")
    try:
        time.sleep(0.3)
        dom = run_chrome(chrome, url, args.timeout)
    finally:
        httpd.shutdown()

    status, body = extract(dom)
    if not status:
        print("[runner] 未能从页面读取测试结果。原始输出片段：", file=sys.stderr)
        print(dom[:2000], file=sys.stderr)
        return 2

    print(body.strip())
    print("-" * 72)
    print(status)
    m = re.match(r"(\d+) 通过 / (\d+) 失败", status)
    if not m:
        return 2
    return 0 if int(m.group(2)) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
