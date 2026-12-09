#!/usr/bin/env python3
"""
图版浏览器 · 本地合成后端（仅 Python 标准库，无需联网安装）。

职责：
  1. 同时作为静态 HTTP 服务器，把工作区根目录（index.html / assets / src / data）
     提供给浏览器 —— 即「可用本地 HTTP 静态服务打开的浏览器入口」；
  2. 提供两条互相独立的地址：
        GET /api/v1/plates/<plateId>/coordinates
        GET /api/v1/plates/<plateId>/annotations
     每个响应信封都携带 plateId / plateName / revision；
  3. 用确定性延迟复现题面场景：坐标先到（约 60ms），注名较慢（约 300ms），
     一组两个请求在 450ms 汇合窗口内到齐；
  4. 提供请求台账 /api/v1/_ledger，供核验「只打开两张时未选图版请求数为零」；
  5. 提供合成故障场景 ?fault=... 用于边界测试（超时 / 修订不一致）。

所有数据均来自 data/ 下的合成 JSON，只监听 127.0.0.1。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
PLATE_IDS = ("amber", "blue", "green")
CONTENT_KINDS = ("coordinates", "annotations")
CONVERGENCE_WINDOW_MS = 450

# 默认延迟（秒）。坐标快、注名慢，并发后一组约 150~200ms 到齐，
# 相对 450ms 汇合窗口留有充足余量（即使在无头浏览器 + 高负载核验环境下也稳定）；
# 需要复现「逼近半秒」的慢注名边界时使用 ?fault=slow-labels（700ms，超过窗口）。
DEFAULT_DELAY = {
    "coordinates": 0.04,
    "annotations": 0.16,
}
FAULT_SLOW_LABELS_SECONDS = 0.70  # 超过 450ms 窗口，用于汇合超时边界

MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

ledger_lock = threading.Lock()
ledger = {
    "service": "plate-atlas-mock",
    "windowMs": CONVERGENCE_WINDOW_MS,
    "counts": {},  # "amber:coordinates" -> n
    "events": [],  # 最近事件（环形，最多 200 条）
}

# 可选的逐请求 JSONL 日志（核验脚本通过 PLATE_REQUEST_LOG 指定），用于性能/竞态取证。
REQUEST_LOG_PATH = os.environ.get("PLATE_REQUEST_LOG")


def append_request_log(record: dict) -> None:
    if not REQUEST_LOG_PATH:
        return
    try:
        with open(REQUEST_LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def reset_ledger() -> None:
    with ledger_lock:
        ledger["counts"] = {}
        ledger["events"] = []


def record_event(plate_id: str, kind: str, status: str, elapsed_ms: int, revision: str | None) -> None:
    key = f"{plate_id}:{kind}"
    event = {
        "ts": int(time.time() * 1000),
        "plateId": plate_id,
        "content": kind,
        "status": status,
        "elapsedMs": elapsed_ms,
        "revision": revision,
    }
    with ledger_lock:
        ledger["counts"][key] = ledger["counts"].get(key, 0) + 1
        ledger["events"].append(event)
        if len(ledger["events"]) > 200:
            del ledger["events"][: len(ledger["events"]) - 200]
    append_request_log(event)


def load_json(relative_path: str) -> dict:
    full = os.path.join(DATA_DIR, relative_path)
    with open(full, "r", encoding="utf-8") as handle:
        return json.load(handle)


def clamp_delay(value: float) -> float:
    return max(0.0, min(value, 10.0))


class PlateHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PlateAtlasMock/1.0"

    # 静默默认访问日志；核验证据走台账与测试输出。
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - 基类约定
        if os.environ.get("PLATE_SERVER_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- 响应工具 ----------

    def _send_bytes(self, body: bytes, status: int, content_type: str, extra_headers=None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端在汇合超时 / 切换时主动 abort —— 合成后端的正常边界行为。
            pass

    def _send_json(self, payload: dict | list, status: int = 200, extra_headers=None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, status, "application/json; charset=utf-8", extra_headers)

    def _send_error_json(self, status: int, code: str, message: str) -> None:
        self._send_json({"ok": False, "error": {"code": code, "message": message}}, status=status)

    # ---------- 路由 ----------

    def do_GET(self) -> None:  # noqa: N802 - 基类约定
        try:
            self._route_get()
        except Exception as exc:  # noqa: BLE001 - 合成服务器需把错误以 500 信封返回
            sys.stderr.write(f"[plate-server] handler error: {type(exc).__name__}: {exc}\n")
            try:
                self._send_error_json(500, "INTERNAL_ERROR", f"{type(exc).__name__}: {exc}")
            except Exception:  # noqa: BLE001
                pass
            raise

    def _route_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/v1/health":
            self._send_json(
                {
                    "ok": True,
                    "service": "plate-atlas-mock",
                    "windowMs": CONVERGENCE_WINDOW_MS,
                    "plates": list(PLATE_IDS),
                    "time": int(time.time() * 1000),
                }
            )
            return

        if path == "/api/v1/catalog":
            try:
                catalog = load_json("catalog.json")
                self._send_json(catalog, extra_headers={"X-Convergence-Window-Ms": str(CONVERGENCE_WINDOW_MS)})
            except FileNotFoundError:
                self._send_error_json(500, "CATALOG_MISSING", "data/catalog.json 不存在")
            return

        if path == "/api/v1/_ledger":
            with ledger_lock:
                snapshot = {
                    "service": ledger["service"],
                    "windowMs": ledger["windowMs"],
                    "counts": dict(ledger["counts"]),
                    "events": list(ledger["events"]),
                }
            self._send_json(snapshot)
            return

        if path == "/api/v1/_reset":
            reset_ledger()
            self._send_json({"ok": True, "reset": True})
            return

        if path.startswith("/api/v1/plates/"):
            self._handle_plate(path, query)
            return

        if path.startswith("/api/"):
            self._send_error_json(404, "UNKNOWN_API", f"未知 API 地址: {path}")
            return

        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/v1/_reset":
            reset_ledger()
            self._send_json({"ok": True, "reset": True})
            return
        self._send_error_json(405, "METHOD_NOT_ALLOWED", "仅支持 GET")

    # ---------- 图版两条独立内容地址 ----------

    def _handle_plate(self, path: str, query: dict[str, list[str]]) -> None:
        parts = [p for p in path.split("/") if p]
        # /api/v1/plates/<plateId>/<kind>
        if len(parts) != 5 or parts[0] != "api" or parts[1] != "v1" or parts[2] != "plates":
            self._send_error_json(404, "BAD_PLATE_PATH", "地址应为 /api/v1/plates/<plateId>/<coordinates|annotations>")
            return

        plate_id = parts[3]
        kind = parts[4]
        if plate_id not in PLATE_IDS:
            self._send_error_json(404, "UNKNOWN_PLATE", f"未知图版: {plate_id}（合成集合：{', '.join(PLATE_IDS)}）")
            record_event(plate_id, kind if kind in CONTENT_KINDS else "unknown", "404", 0, None)
            return
        if kind not in CONTENT_KINDS:
            self._send_error_json(404, "UNKNOWN_CONTENT", f"内容类型应为 coordinates 或 annotations，收到 {kind}")
            record_event(plate_id, kind, "404", 0, None)
            return

        fault = (query.get("fault", [None])[0] or "").strip()
        delay_ms_raw = query.get("delayMs", [None])[0]
        try:
            extra_delay = clamp_delay(int(delay_ms_raw) / 1000.0) if delay_ms_raw is not None else 0.0
        except ValueError:
            self._send_error_json(400, "BAD_DELAY", "delayMs 必须是整数毫秒")
            return

        delay = max(DEFAULT_DELAY[kind], extra_delay)
        if fault == "slow-labels" and kind == "annotations":
            delay = max(delay, FAULT_SLOW_LABELS_SECONDS)

        started = time.perf_counter()
        time.sleep(delay)

        try:
            envelope = load_json(os.path.join("plates", plate_id, f"{kind}.json"))
        except FileNotFoundError:
            self._send_error_json(500, "DATA_MISSING", f"缺少合成数据: plates/{plate_id}/{kind}.json")
            return

        # 合成故障场景：用于边界测试，不影响正常路径的数据真实性。
        if fault == "stale-revision":
            envelope["revision"] = "R0-LEGACY"
            envelope["faultInjected"] = "stale-revision"
        elif fault == "split-revision":
            if kind == "annotations":
                envelope["revision"] = "R9-STALE"
                envelope["faultInjected"] = "split-revision"
            else:
                envelope["faultInjected"] = "split-revision-coordinates-ok"
        elif fault == "slow-labels":
            # 延迟已在上方按场景施加（注名 700ms，超过 450ms 窗口）；信封保持真实。
            envelope["faultInjected"] = "slow-labels"
        elif fault in ("", "none"):
            pass
        else:
            self._send_error_json(400, "UNKNOWN_FAULT", f"未知故障场景: {fault}")
            return

        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        record_event(plate_id, kind, "200", elapsed_ms, envelope.get("revision"))

        headers = {
            "X-Plate-Id": envelope.get("plateId", ""),
            # HTTP 头按 latin-1 编码，中文图版名需百分号编码；权威值以 JSON 信封为准。
            "X-Plate-Name": quote(envelope.get("plateName", ""), safe=""),
            "X-Plate-Revision": envelope.get("revision", ""),
            "X-Content-Kind": kind,
            "X-Convergence-Window-Ms": str(CONVERGENCE_WINDOW_MS),
        }
        self._send_json(envelope, status=200, extra_headers=headers)

    # ---------- 静态文件 ----------

    def _serve_static(self, path: str) -> None:
        relative = path.lstrip("/")
        if relative == "":
            relative = "index.html"
        # 去掉 query 后 urlparse 已分离；拒绝任何逃逸根目录的路径。
        full = os.path.normpath(os.path.join(ROOT, relative))
        if full != ROOT and not full.startswith(ROOT + os.sep):
            self._send_error_json(403, "FORBIDDEN", "路径越界")
            return
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            self._send_bytes(
                b"<!doctype html><meta charset='utf-8'><h1>404</h1><p>%s</p>" % path.encode("utf-8"),
                404,
                "text/html; charset=utf-8",
            )
            return

        ext = os.path.splitext(full)[1].lower()
        content_type = MIME_OVERRIDES.get(ext, "application/octet-stream")
        try:
            with open(full, "rb") as handle:
                body = handle.read()
        except OSError as exc:
            self._send_error_json(500, "READ_FAILED", str(exc))
            return
        self._send_bytes(body, 200, content_type, {"Cache-Control": "no-cache" if ext in (".html", ".js", ".css") else "no-store"})


def main() -> int:
    parser = argparse.ArgumentParser(description="图版浏览器合成本地服务器（静态 + 汇合 API + 台账）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8123)
    args = parser.parse_args()

    os.chdir(ROOT)  # 让相对数据路径与静态根保持稳定
    server = ThreadingHTTPServer((args.host, args.port), PlateHandler)
    actual_port = server.server_address[1]
    print(f"PLATE_ATLAS_SERVER ready at http://{args.host}:{actual_port}/", flush=True)
    print(f"  entry:  http://{args.host}:{actual_port}/index.html", flush=True)
    print(f"  api:    http://{args.host}:{actual_port}/api/v1/catalog", flush=True)
    print(f"  ledger: http://{args.host}:{actual_port}/api/v1/_ledger", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down…", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
