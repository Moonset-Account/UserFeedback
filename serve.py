#!/usr/bin/env python3
"""晨钟日报 · 本地静态服务（仅标准库，Python 3.8+）。

用法：
    python3 serve.py [port]        # 默认 127.0.0.1:8000

与 `python3 -m http.server` 相比，对 /assets/ 下的合成封面资源
追加 immutable 长缓存头，保证“窄→宽→折回”时窄图命中缓存或 304，
整次访问封面响应正文合计不超过 16 KiB。
"""
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class CoverStaticHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/assets/"):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "public, max-age=60")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("[serve] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(__import__("os").environ.get("PORT", "8000"))
    host = "127.0.0.1"
    httpd = ThreadingHTTPServer((host, port), CoverStaticHandler)
    print("")
    print("  晨钟日报 · 阅读窗封面核验服务已启动（Python）")
    print("  入口（浏览器打开）: http://%s:%d/" % (host, port))
    print("  窄栏样例: http://%s:%d/?w=240 或 ?w=280" % (host, port))
    print("  按 Ctrl+C 停止服务")
    print("")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] 已停止")
        httpd.server_close()


if __name__ == "__main__":
    main()
