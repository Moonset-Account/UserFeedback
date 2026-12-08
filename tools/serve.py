#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地静态文件服务器（仅绑定 127.0.0.1），并把每个 HTTP 请求追加为一行 JSON：
  var/requests.jsonl  ->  {"ts":..., "method":"GET","path":"/assets/img/p01-w96.svg",
                           "status":200,"wire_bytes":1234}

用途：为“未查看产品图片传输次数为 0 / 同一规格只传一次”提供服务器侧客观计数。
页面自身的节点缓存保证应用层不重复发起；日志用于独立核验。

手动运行：
  python3 tools/serve.py                 # 默认 http://127.0.0.1:8123/
  python3 tools/serve.py --port 8123 --root .
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import mimetypes

mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")

ROOT_DEFAULT = Path(__file__).resolve().parent.parent
LOG_LOCK = threading.Lock()


class CountingWriter:
    """包装 wfile，统计实际写出的字节数（含响应头与响应体）。"""

    def __init__(self, raw):
        self.raw = raw
        self.bytes = 0

    def write(self, data):
        try:
            self.bytes += len(data)
        except TypeError:
            self.bytes += len(data.encode("utf-8"))
        return self.raw.write(data)

    def flush(self):
        return self.raw.flush()

    @property
    def closed(self):
        return bool(getattr(self.raw, "closed", False))

    def close(self):
        try:
            self.raw.close()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self.raw, name)


class LoggingStaticHandler(SimpleHTTPRequestHandler):
    log_path: Path = ROOT_DEFAULT / "var" / "requests.jsonl"
    log_fp = None  # 由 main() 注入

    def setup(self):
        super().setup()
        self.wfile = CountingWriter(self.wfile)
        self._status_code = 0

    def log_message(self, fmt, *args):
        # 保持控制台简洁；详细计数走 JSONL
        sys.stderr.write("[serve] %s\n" % (fmt % args))

    def log_request(self, code="-", size="-"):
        self._status_code = int(code) if isinstance(code, int) else 0
        # 不调用默认的 stderr 日志，避免重复；请求记录在 do_GET/do_HEAD 后写

    def end_headers(self):
        # 真实静态资源的常规缓存策略；去重由前端缓存节点保证，不依赖缓存
        self.send_header("Cache-Control", "public, max-age=3600")
        super().end_headers()

    def _write_json_log(self):
        if self.log_fp is None:
            return
        record = {
            "ts": round(time.time(), 3),
            "method": self.command,
            "path": self.path.split("?", 1)[0],
            "status": self._status_code,
            "wire_bytes": getattr(self.wfile, "bytes", 0),
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with LOG_LOCK:
            self.log_fp.write(line)
            self.log_fp.flush()

    def do_GET(self):  # noqa: N802 - 标准库命名
        try:
            super().do_GET()
        finally:
            self._write_json_log()

    def do_HEAD(self):  # noqa: N802
        try:
            super().do_HEAD()
        finally:
            self._write_json_log()


def main() -> int:
    parser = argparse.ArgumentParser(description="本地静态服务器 + JSONL 请求日志")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--root", default=str(ROOT_DEFAULT))
    parser.add_argument("--log", default=str(ROOT_DEFAULT / "var" / "requests.jsonl"))
    args = parser.parse_args()

    root = Path(args.root).resolve()
    log_path = Path(args.log).resolve()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fp = open(log_path, "a", encoding="utf-8", buffering=1)

    handler = type(
        "BoundLoggingStaticHandler",
        (LoggingStaticHandler,),
        {"log_path": log_path, "log_fp": log_fp},
    )
    # SimpleHTTPRequestHandler 用 directory 关键字指定根目录（Python 3.7+）
    server = ThreadingHTTPServer((args.host, args.port), lambda *a, **kw: handler(*a, directory=str(root), **kw))
    actual_port = server.server_address[1]
    print("LISTENING http://%s:%d/  root=%s  log=%s" % (args.host, actual_port, root, log_path),
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log_fp.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
