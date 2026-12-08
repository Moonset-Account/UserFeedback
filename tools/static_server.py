#!/usr/bin/env python3
"""本地静态服务器：只暴露 generated/webroot（公开入口）。

- 不做目录列举；路径归一化后越出公开根一律 404。
- 内部目录（generated/internal）与清单原件不在公开根内，物理上无法被映射。
- 所有请求写入 reports/static_access.log，作为“公开成功响应数”审计证据。
- 仅绑定 127.0.0.1，仅合成数据，不联网。
运行：python3 -I tools/static_server.py [--host 127.0.0.1] [--port 8000]
"""
from __future__ import annotations

import argparse
import datetime
import http.server
import os
import socketserver
import sys
from urllib.parse import unquote, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.realpath(os.path.join(ROOT, "generated", "webroot"))
LOG_DIR = os.path.join(ROOT, "generated", "reports")
LOG_PATH = os.path.join(LOG_DIR, "static_access.log")

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
    ("Content-Security-Policy",
     "default-src 'none'; script-src 'self'; style-src 'self'; "
     "connect-src http://127.0.0.1:* http://localhost:*; img-src 'self' data:; "
     "base-uri 'none'; frame-ancestors 'none'"),
]

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


class LoggedHandler(http.server.BaseHTTPRequestHandler):
    server_version = "LocalSyntheticStatic/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # 写入审计日志而非 stderr
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {self.address_string()} {fmt % args}\n")

    def _send(self, status: int, body: bytes = b"", ctype: str =
              "text/plain; charset=utf-8", extra_headers=None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in SECURITY_HEADERS:
            self.send_header(key, value)
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def _resolve(self, raw_path: str) -> str | None:
        # 先按 RFC 3986 解码再归一化，避免 %2e%2e / %2f 等编码差异造成越界。
        decoded = unquote(urlsplit(raw_path).path)
        normalized = os.path.normpath(os.path.join(WEBROOT, decoded.lstrip("/")))
        real = os.path.realpath(normalized)
        if real != WEBROOT and not real.startswith(WEBROOT + os.sep):
            return None
        return real

    def do_GET(self) -> None:
        self._serve(write_body=True)

    def do_HEAD(self) -> None:
        self._serve(write_body=False)

    def do_OPTIONS(self) -> None:
        self._send(204, b"", extra_headers=[
            ("Access-Control-Allow-Origin", "http://localhost:8000"),
            ("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS"),
            ("Access-Control-Max-Age", "60"),
        ])

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def _method_not_allowed(self) -> None:
        self._send(405, b"method not allowed\n",
                   extra_headers=[("Allow", "GET, HEAD, OPTIONS")])

    def _serve(self, write_body: bool) -> None:
        target = self._resolve(self.path)
        if target is None:
            self.log_message("DENY path=%s reason=escapes-webroot", self.path)
            self._send(404, b"not found\n")
            return
        if target == WEBROOT:
            target = os.path.join(WEBROOT, "index.html")
        if os.path.isdir(target):
            # 永不列举目录
            self.log_message("DENY path=%s reason=directory-listing-disabled", self.path)
            self._send(404, b"not found\n")
            return
        if not os.path.isfile(target):
            self.log_message("MISS path=%s status=404", self.path)
            self._send(404, b"not found\n")
            return
        ext = os.path.splitext(target)[1].lower()
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(target, "rb") as fh:
            body = fh.read()
        self.log_message("OK path=%s bytes=%d", self.path, len(body))
        if write_body:
            self._send(200, body, ctype)
        else:
            self._send(200, b"", ctype)


class ThreadingLocalServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    parser = argparse.ArgumentParser(description="本地公开静态入口（合成数据）。")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if not os.path.isdir(WEBROOT):
        print(f"公开根不存在，请先运行构建：{WEBROOT}", file=sys.stderr)
        return 2
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("仅允许绑定本机回环地址。", file=sys.stderr)
        return 2

    os.makedirs(LOG_DIR, exist_ok=True)
    with ThreadingLocalServer((args.host, args.port), LoggedHandler) as httpd:
        print(f"静态服务: http://{args.host}:{args.port}/ （公开根 {WEBROOT}）")
        print(f"审计日志: {LOG_PATH}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n收到中断，退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
