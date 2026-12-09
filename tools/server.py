#!/usr/bin/env python3
"""本地静态服务，仅供功能与性能核验使用。

- 只监听 127.0.0.1，不对外暴露；
- 全部响应带 Cache-Control: no-store，确保主文档与工作线程的
  每一次请求都是真实网络响应（计时与解码字节可重复核验）；
- 不访问任何外部目标，不读取凭据。
"""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import functools
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


class NoStoreHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("[local-server] %s\n" % (fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    handler = functools.partial(NoStoreHandler, directory=ROOT)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"serving {ROOT} at http://127.0.0.1:{port}  (Ctrl+C 停止)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
