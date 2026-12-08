#!/usr/bin/env python3
"""离线素材卡核验台的本地静态服务器（零依赖，仅绑定 127.0.0.1）。

用法：python3 scripts/serve.py [端口] [根目录]
默认端口 8000、根目录为仓库根（脚本所在目录的上一级）。
显式设置 ES 模块所需的 JavaScript MIME 与 UTF-8 编码，避免不同系统
mimetypes 数据库把 .js 映射成 application/octet-stream 而被浏览器拒绝。
"""
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
        ".svg": "image/svg+xml",
    }

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):  # 简洁日志
        sys.stderr.write("[serve] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    root = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent
    if not (root / "index.html").exists():
        raise SystemExit(f"根目录缺少 index.html: {root}")
    handler = lambda *args, **kwargs: Handler(*args, directory=str(root), **kwargs)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"静态服务根目录: {root}")
    print(f"浏览器入口: http://localhost:{port}/index.html")
    print(f"浏览器测试: http://localhost:{port}/tests.html")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
