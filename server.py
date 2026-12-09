#!/usr/bin/env python3
"""
server.py — 本地回执 HTTP 服务（仅绑定 127.0.0.1，仅使用标准库，不联网）

接口：
  GET  /                       静态页面
  GET  /js/*、/tests/*         静态资源
  POST /api/receipts           新建回执（幂等键 clientToken；可故障注入：存储后直接断连）
  GET  /api/receipts/<token>   按幂等键取回回执（断连恢复后“最多一次额外请求”使用）
  GET  /api/receipts           列出全部回执（只读核对，回执总数用）
  POST /api/fault/next         对下一次 POST /api/receipts 注入“已保存但确认前断连”
  GET  /api/stats              诊断：请求计数 / 按 token 的请求数
  POST /api/reset              清空全部内存状态（测试隔离用）
"""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8123"))
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_NAME_LEN = 128
MAX_VALUE_LEN = 4096
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

# 内部/隐藏字段命名约定（与 js/core.js 的内部判定对齐，作为服务端独立防线）：
#   - "internal." 前缀名；
#   - 名字以 "_token" 结尾或包含 ".hidden_" 的隐藏控件名；
#   - 名字以 ".shadow" 结尾的 data-internal 控件名。
def is_internal_name(name: str) -> bool:
    if name.startswith("internal."):
        return True
    if name.endswith("_token") or ".hidden_" in name:
        return True
    if name.endswith(".shadow"):
        return True
    return False


class Store:
    """线程安全的内存回执存储；不持久化、不含任何真实数据。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.receipts: dict[str, dict] = {}
        self.order: list[str] = []
        self.fault_next_post = False
        self.request_count = 0
        self.token_requests: dict[str, int] = {}

    def reset(self) -> None:
        with self.lock:
            self.receipts.clear()
            self.order.clear()
            self.fault_next_post = False
            self.request_count = 0
            self.token_requests.clear()

    def count_request(self, token: str | None) -> None:
        with self.lock:
            self.request_count += 1
            if token:
                self.token_requests[token] = self.token_requests.get(token, 0) + 1


STORE = Store()


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalReceipt/1.0"

    # ---- 基础工具 ----
    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> tuple[dict | None, str | None]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return None, "missing body"
        if length > MAX_BODY_BYTES:
            return None, "body too large"
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, "invalid JSON"
        if not isinstance(data, dict):
            return None, "body must be a JSON object"
        return data, None

    def log_message(self, fmt: str, *args) -> None:  # 安静输出
        pass

    # ---- 路由 ----
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            STORE.count_request(None)
            if path == "/api/stats":
                with STORE.lock:
                    return self._json(200, {
                        "requestCount": STORE.request_count,
                        "tokenRequests": dict(STORE.token_requests),
                        "receiptCount": len(STORE.order),
                    })
            if path == "/api/receipts":
                with STORE.lock:
                    items = [STORE.receipts[t] for t in STORE.order]
                return self._json(200, {"receipts": items})
            if path.startswith("/api/receipts/"):
                token = path[len("/api/receipts/"):]
                STORE.count_request(token)
                with STORE.lock:
                    receipt = STORE.receipts.get(token)
                if receipt is None:
                    return self._json(404, {"error": "receipt not found", "clientToken": token})
                return self._json(200, {"receipt": receipt})
            return self._json(404, {"error": "unknown endpoint"})
        self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            return self._json(404, {"error": "unknown endpoint"})

        if path == "/api/reset":
            STORE.reset()
            return self._json(200, {"ok": True})
        if path == "/api/fault/next":
            with STORE.lock:
                STORE.fault_next_post = True
            return self._json(200, {"ok": True, "faultArmed": True})
        if path != "/api/receipts":
            return self._json(404, {"error": "unknown endpoint"})

        data, err = self._read_json()
        if err is not None:
            # 读取失败也无法确定 token，仅计入全局请求数
            STORE.count_request(None)
            return self._json(400, {"error": err})
        token = data.get("clientToken")
        STORE.count_request(token if isinstance(token, str) else None)

        if not isinstance(token, str) or not token or len(token) > 200:
            return self._json(400, {"error": "clientToken must be a non-empty string"})
        entries = data.get("entries")
        if not isinstance(entries, list):
            return self._json(400, {"error": "entries must be an array"})
        if len(entries) > MAX_ENTRIES:
            return self._json(400, {"error": "too many entries"})

        clean: list[dict] = []
        for i, pair in enumerate(entries):
            if not isinstance(pair, dict):
                return self._json(400, {"error": f"entry {i} must be an object"})
            name, value = pair.get("name"), pair.get("value")
            if not isinstance(name, str) or not name or len(name) > MAX_NAME_LEN:
                return self._json(400, {"error": f"entry {i} has invalid name"})
            if not isinstance(value, str) or len(value) > MAX_VALUE_LEN:
                return self._json(400, {"error": f"entry {i} has invalid value"})
            # 防御性数据最小化（第二道防线，独立于浏览器序列化）：
            # 即使客户端越权提交，内部/隐藏字段也绝不入库。
            if is_internal_name(name):
                continue
            clean.append({"name": name, "value": value})

        with STORE.lock:
            existing = STORE.receipts.get(token)
            if existing is not None:
                # 幂等：同一 token 永不新增第二份回执
                receipt = existing
                created = False
            else:
                receipt = {
                    "receiptId": "R-" + format(len(STORE.order) + 1, "06d"),
                    "clientToken": token,
                    "entries": clean,
                    "entryCount": len(clean),
                }
                STORE.receipts[token] = receipt
                STORE.order.append(token)
                receipt = dict(receipt)
                created = True
            inject_fault = STORE.fault_next_post
            if inject_fault:
                STORE.fault_next_post = False

        if inject_fault:
            # 题面场景：回执“已保存”，但浏览器收到确认前连接断开 → 不发送任何响应，直接关连接
            self.close_connection = True
            try:
                self.wfile.flush()
            except OSError:
                pass
            self.connection.shutdown(1)  # SHUT_WR
            self.connection.close()
            return

        self._json(200 if created else 200, {"receipt": receipt, "created": created})

    # ---- 静态资源 ----
    def _serve_static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        target = (ROOT / path.lstrip("/")).resolve()
        # 严格限定在静态根目录内，阻止路径穿越（ROOT 自身或其下文件才放行）
        if target != ROOT and ROOT not in target.parents:
            self._simple_404()
            return
        # 扩展名白名单：静态服务只下发前端资源，拒绝 .py 等任何其他文件，
        # 即使 URL 被客户端规范化后直接指向源码文件也不泄露。
        if target.suffix not in CONTENT_TYPES:
            self._simple_404()
            return
        if not target.is_file():
            self._simple_404()
            return
        body = target.read_bytes()
        ctype = CONTENT_TYPES.get(target.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _simple_404(self) -> None:
        body = b"not found"
        self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"local receipt server on http://{HOST}:{PORT}  (synthetic data only, no network egress)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
