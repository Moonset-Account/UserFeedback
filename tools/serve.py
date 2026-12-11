#!/usr/bin/env python3
"""零依赖本地静态服务（备选）：仅绑定 127.0.0.1，服务仓库根目录。

用法：python3 tools/serve.py [端口]
"""
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer

ROOT = Path(__file__).resolve().parent.parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
HOST = "127.0.0.1"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):  # 精简日志
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main():
    with TCPServer((HOST, PORT), Handler) as httpd:
        print(f"静态服务已启动（仅本机）: http://{HOST}:{PORT}")
        print(f"  试映页入口: http://{HOST}:{PORT}/index.html")
        print(f"  测试运行器: http://{HOST}:{PORT}/tests/runner.html")
        print("按 Ctrl+C 停止。")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
