#!/usr/bin/env python3
"""
发布预检台的零依赖 Python 静态服务（备用入口）。

与 `node scripts/serve.mjs` 等价：
  - 以工作区根目录为静态根；
  - 仅绑定 127.0.0.1，不对外暴露；
  - 显式保证 .mjs/.js 以 JavaScript MIME 提供（浏览器 ES Module 校验要求）；
  - 目录请求自动返回 index.html 或目录清单（预检引擎可递归解析）。

用法：
  python3 scripts/serve.py [端口]      # 默认 8123
然后打开：http://127.0.0.1:8123/index.html

仅使用 Python 标准库；不联网、不读取凭据、不访问外部目标。
"""
import functools
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXTRA_MIME = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".cjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
}


class PrecheckHandler(SimpleHTTPRequestHandler):
    extensions_map = dict(SimpleHTTPRequestHandler.extensions_map)
    extensions_map.update(EXTRA_MIME)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Precheck-Synthetic", "local-sample")
        super().end_headers()

    def log_message(self, fmt, *args):
        # 简洁的本地访问日志；不记录任何查询参数之外的敏感信息（样例中也无敏感数据）。
        sys.stdout.write("[serve-py] %s\n" % (fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", "8123"))
    handler = functools.partial(PrecheckHandler, directory=WORKSPACE_ROOT)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = "http://127.0.0.1:%d/" % port
    print("[serve-py] %s root=%s" % (url, WORKSPACE_ROOT))
    print("浏览器入口：%sindex.html" % url)
    print("按 Ctrl+C 停止服务。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n停止服务。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
