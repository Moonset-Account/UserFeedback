#!/usr/bin/env python3
"""零依赖本地静态服务器，仅绑定 localhost，用于打开显微页面与测试页。

用法：
    python3 tools/serve.py            # 默认 http://localhost:8123
    python3 tools/serve.py 9000       # 指定端口

安全约束：
- 只绑定 127.0.0.1，不监听任何外部网卡；
- 只服务工作区目录内的文件，拒绝路径穿越；
- 不发起任何出站连接。
"""
import http.server
import os
import sys
import functools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LocalOnlyHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def log_message(self, fmt, *args):
        sys.stderr.write("[localhost] %s\n" % (fmt % args))

    def translate_path(self, path):
        # 额外的路径穿越防护：规范化后必须仍在 ROOT 内
        candidate = os.path.normpath(os.path.join(ROOT, path.lstrip("/")))
        if not (candidate == ROOT or candidate.startswith(ROOT + os.sep)):
            return os.path.join(ROOT, "__forbidden__")
        return candidate


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    address = ("127.0.0.1", port)
    handler = functools.partial(LocalOnlyHandler)
    httpd = http.server.HTTPServer(address, handler)
    print(f"静态服务已启动（仅 localhost）：")
    print(f"  显微页面: http://localhost:{port}/index.html")
    print(f"  测试页面: http://localhost:{port}/tests.html")
    print("按 Ctrl+C 停止。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


if __name__ == "__main__":
    main()
