#!/usr/bin/env python3
"""Local static file server for the exhibit-label demo.

Stdlib only; run with:  python3 -I server/server.py [port]

Features used by the tests:
  * Serves site/ with correct MIME types and long-lived Cache-Control headers.
  * Conditional GET via ETag/If-None-Match (304 transfers no style body).
  * Optional ?delay=<ms> query on stamp.svg to reproduce late responses.
  * GET /__stats   -> per-path body bytes / status counts / request counts
  * POST /__stats/reset -> zero the counters
Only pathnames inside site/ are served (traversal attempts -> 403).
"""
from __future__ import annotations

import json
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SITE_ROOT = Path(__file__).resolve().parent.parent / "site"

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

_stats_lock = threading.Lock()
# path -> {"bytes": int, "status": {code: count}, "requests": int}
STATS: dict[str, dict] = {}


def _record(path: str, status: int, body_bytes: int) -> None:
    with _stats_lock:
        entry = STATS.setdefault(
            path, {"bytes": 0, "status": {}, "requests": 0}
        )
        entry["requests"] += 1
        entry["bytes"] += body_bytes
        entry["status"][str(status)] = entry["status"].get(str(status), 0) + 1


class Handler(BaseHTTPRequestHandler):
    server_version = "ExhibitLocal/1.0"

    def log_message(self, fmt: str, *args) -> None:  # compact one-line log
        sys.stderr.write("[server] %s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        path = parts.path
        query = parse_qs(parts.query)

        if path == "/__stats":
            with _stats_lock:
                snapshot = {k: dict(v) for k, v in STATS.items()}
            self._send_json(HTTPStatus.OK, {"files": snapshot})
            return

        if path == "/":
            path = "/index.html"

        # Reject any traversal / absolute attempts before touching the FS.
        rel = path.lstrip("/")
        target = (SITE_ROOT / rel).resolve()
        if not (target == SITE_ROOT or str(target).startswith(str(SITE_ROOT) + "/")):
            _record(path, HTTPStatus.FORBIDDEN, 0)
            self.send_error(HTTPStatus.FORBIDDEN, "forbidden")
            return
        if not target.is_file():
            _record(path, HTTPStatus.NOT_FOUND, 0)
            self.send_error(HTTPStatus.NOT_FOUND, "not found")
            return

        # Artificial latency for stamp race tests (capped, synthetic only).
        if target.name == "stamp.svg" and "delay" in query:
            try:
                delay_ms = max(0, min(int(query["delay"][0]), 3000))
            except (ValueError, IndexError):
                delay_ms = 0
            time.sleep(delay_ms / 1000.0)

        body = target.read_bytes()
        etag = f'"{len(body):x}-{int(target.stat().st_mtime):x}"'
        mime = MIME_TYPES.get(target.suffix, "application/octet-stream")

        if self.headers.get("If-None-Match") == etag:
            _record(path, HTTPStatus.NOT_MODIFIED, 0)
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "max-age=300")
            self.end_headers()
            return

        _record(path, HTTPStatus.OK, len(body))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=300")
        self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        if urlsplit(self.path).path == "/__stats/reset":
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length:
                self.rfile.read(length)
            with _stats_lock:
                STATS.clear()
            self._send_json(HTTPStatus.OK, {"reset": True})
        else:
            self.send_error(HTTPStatus.NOT_FOUND, "not found")


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"serving {SITE_ROOT} on http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
