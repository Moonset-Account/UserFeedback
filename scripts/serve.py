#!/usr/bin/env python3
"""仅服务当前工作区的本地静态 HTTP 服务（localhost，不访问任何外部地址）。"""
import argparse
import functools
import http.server
import os
import socketserver

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def log_message(self, fmt, *args):
        print(f"[http] {self.address_string()} {fmt % args}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer((args.host, args.port), Handler) as httpd:
        print(f"Serving {ROOT}")
        print(f"  预览入口:   http://{args.host}:{args.port}/index.html")
        print(f"  测试入口:   http://{args.host}:{args.port}/tests/test.html")
        print("Ctrl+C 停止。")
        httpd.serve_forever()


if __name__ == "__main__":
    main()
