#!/usr/bin/env python3
"""scripts/serve.py — 本题专用的零依赖本地静态服务器。

用途：以 http://127.0.0.1:<port>/ 提供 workspace 根目录的静态文件，
使 ES Module、Cache Storage 与 crypto.subtle 都运行在 localhost 安全上下文中。

用法：
    python3 scripts/serve.py [port] [root] [host]
默认：port=8123 root=脚本所在目录的上一级（workspace） host=127.0.0.1

仅监听本机回环地址；不访问网络、不安装依赖、不读取任何凭据。
响应默认带 Cache-Control: no-store，避免核验过程中拿到旧的模块/页面缓存
（浏览器 Cache Storage 中由应用写入的合成缓存不受此响应头影响）。
"""

import sys
import os
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class NoStoreHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        # 本地核验台始终校验最新源码；静态资源本身不被 HTTP 缓存。
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def guess_type(self, path):
        ctype = super().guess_type(path)
        low = path.lower()
        if low.endswith((".mjs", ".js")):
            # 保证 module 脚本拿到合法的 JavaScript MIME。
            return "text/javascript; charset=utf-8"
        if low.endswith(".json"):
            return "application/json; charset=utf-8"
        if low.endswith(".svg"):
            return "image/svg+xml; charset=utf-8"
        if low.endswith(".html") or low.endswith(".htm"):
            return "text/html; charset=utf-8"
        if low.endswith(".css"):
            return "text/css; charset=utf-8"
        if low.endswith(".md"):
            return "text/markdown; charset=utf-8"
        return ctype

    def log_message(self, fmt, *args):
        # 简洁的单行访问日志，便于核验时确认入口与测试页被打开。
        sys.stderr.write("[serve] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    root = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent
    host = sys.argv[3] if len(sys.argv) > 3 else "127.0.0.1"

    if not (root / "index.html").is_file():
        print(f"[serve] 错误：根目录 {root} 下没有 index.html", file=sys.stderr)
        return 2

    handler = functools.partial(NoStoreHandler, directory=str(root))
    httpd = ThreadingHTTPServer((host, port), handler)
    url = f"http://localhost:{port}/" if host in ("127.0.0.1", "localhost") else f"http://{host}:{port}/"
    print(f"[serve] 根目录: {root}")
    print(f"[serve] 入口:   {url}")
    print(f"[serve] 测试页: {url}tests/browser-tests.html")
    print("[serve] 按 Ctrl+C 停止。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] 已停止。")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
