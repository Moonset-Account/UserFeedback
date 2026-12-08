#!/usr/bin/env python3
"""零依赖本地静态文件服务器（仅绑定 127.0.0.1，不联网）。

用法：
  python3 -I scripts/serve.py [端口，默认 8123]
"""
import http.server
import socketserver
import sys
import os
import functools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("[serve] " + (fmt % args) + "\n")


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    handler = functools.partial(NoCacheHandler, directory=ROOT)
    with socketserver.ThreadingTCPServer(('127.0.0.1', port), handler) as httpd:
        httpd.allow_reuse_address = True
        print('静态服务已启动: http://127.0.0.1:%d/' % port)
        print('  演示入口: http://127.0.0.1:%d/index.html' % port)
        print('  测试入口: http://127.0.0.1:%d/tests/test.html' % port)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print('\n已停止')


if __name__ == '__main__':
    main()
