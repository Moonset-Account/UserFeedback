#!/usr/bin/env python3
"""仅用于本项目前端核验的本地静态文件服务器（Python 标准库，零依赖）。

与 `python3 -m http.server` 相比，这里显式把 .js/.mjs 标记为
text/javascript，避免某些操作系统 mime 数据库把 JS 判成非 JS 类型而导致
浏览器拒绝 ES 模块；同时给 HTML/CSS/JSON 补上 charset。

用法：
    python3 scripts/static-server.py [端口]      # 默认 8000，绑定 127.0.0.1
    PORT=8123 python3 scripts/static-server.py
服务根目录固定为仓库根目录（本脚本的上一级）。只监听 loopback，不访问网络。
"""

import os
import sys
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", "8000"))
BIND = os.environ.get("BIND", "127.0.0.1")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def guess_type(self, path):
        lower = path.split("?", 1)[0].lower()
        if lower.endswith((".js", ".mjs")):
            return "text/javascript; charset=utf-8"
        if lower.endswith((".html", ".htm")):
            return "text/html; charset=utf-8"
        if lower.endswith(".css"):
            return "text/css; charset=utf-8"
        if lower.endswith(".json"):
            return "application/json; charset=utf-8"
        if lower.endswith(".svg"):
            return "image/svg+xml"
        if lower.endswith(".png"):
            return "image/png"
        if lower.endswith(".jpg") or lower.endswith(".jpeg"):
            return "image/jpeg"
        return super().guess_type(path)

    def end_headers(self):
        # 核验期间避免缓存旧模块；静态资源本身不变也无妨。
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("[static] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    os.chdir(ROOT)
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    print("Serving %s at http://%s:%d/ (Ctrl+C to stop)" % (ROOT, BIND, PORT), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
