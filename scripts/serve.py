#!/usr/bin/env python3
"""仅绑定 127.0.0.1 的本地静态文件服务器，用于打开本题浏览器入口。

用法:
    python3 scripts/serve.py [port]
默认端口 8123，根目录为本脚本所在目录的上一级（workspace）。
不访问网络、不安装依赖；Ctrl+C 停止。
"""

import http.server
import os
import socketserver
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIND = "127.0.0.1"
DEFAULT_PORT = 8123


class LocalStaticHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def guess_type(self, path):
        lower = path.lower().split("?", 1)[0]
        if lower.endswith(".js"):
            return "text/javascript; charset=utf-8"
        if lower.endswith(".mjs"):
            return "text/javascript; charset=utf-8"
        if lower.endswith(".json"):
            return "application/json; charset=utf-8"
        if lower.endswith(".html") or lower.endswith(".htm"):
            return "text/html; charset=utf-8"
        if lower.endswith(".css"):
            return "text/css; charset=utf-8"
        if lower.endswith(".md"):
            return "text/markdown; charset=utf-8"
        return super().guess_type(path)

    def end_headers(self):
        # 本地核验用：明确不缓存，避免修改文件后浏览器拿到旧产物
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("[serve] %s - %s\n" % (self.address_string(), fmt % args))


class ReusableThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    port = DEFAULT_PORT
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            print("port must be an integer", file=sys.stderr)
            return 2
    if not (1 <= port <= 65535):
        print("port out of range", file=sys.stderr)
        return 2

    try:
        server = ReusableThreadingServer((BIND, port), LocalStaticHandler)
    except OSError as exc:
        print("cannot bind %s:%d: %s" % (BIND, port, exc), file=sys.stderr)
        print("try another port: python3 scripts/serve.py 8124", file=sys.stderr)
        return 1

    print("workspace root: %s" % ROOT)
    print("browser entry : http://%s:%d/index.html" % (BIND, port))
    print("test page     : http://%s:%d/test/browser-tests.html" % (BIND, port))
    print("public JSON   : http://%s:%d/dist/hit-windows.json" % (BIND, port))
    print("serving only on localhost; Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
