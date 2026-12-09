#!/usr/bin/env python3
"""本地静态服务器：仅服务 public/，绑定 127.0.0.1，记录全部请求，禁缓存便于冷打开核验。

用法：python3 server.py [端口]     （默认 8000）
  入口  http://localhost:8000/         图册公开页
  测试  http://localhost:8000/tests/   浏览器自动验收测试
请求日志追加写入当前目录 requests.log，可用 tools/check_log.py 核验。
"""
import functools
import http.server
import sys
import time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
LOG = "requests.log"


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        # no-store：每次打开都是冷打开，且不影响同页内 preload → img 的内存复用
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        line = "%s %s" % (time.strftime("%H:%M:%S"), fmt % args)
        print(line, flush=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def main():
    handler = functools.partial(Handler, directory="public")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler)
    print(f"图册静态服务已启动: http://localhost:{PORT}/  （测试页 /tests/，Ctrl-C 停止）")
    server.serve_forever()


if __name__ == "__main__":
    main()
