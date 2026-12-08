#!/usr/bin/env python3
"""本地静态服务（仅绑定 127.0.0.1，不访问外网）。

用法：
    python3 serve.py [端口]        # 默认 8080
然后打开 http://localhost:8080/

显式修正 .js 的 MIME 为 text/javascript，避免某些环境下
ES module 因 MIME 为 text/plain 被浏览器拒绝加载。
"""
import http.server
import mimetypes
import sys

mimetypes.add_type('text/javascript', '.js')
mimetypes.add_type('text/javascript', '.mjs')

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
server = http.server.ThreadingHTTPServer(
    ('127.0.0.1', port), http.server.SimpleHTTPRequestHandler
)
print(f'serving http://localhost:{port}/ (Ctrl+C 停止)')
server.serve_forever()
