#!/usr/bin/env python3
"""Minimal localhost static server for the verification workspace.

Primary documented entry is still the stdlib one-liner:
    python3 -m http.server 8123 --directory web
This helper adds explicit SVG/JS/JSON MIME types and no-store headers so
repeated automated runs cannot be masked by caching.

Usage:
    python3 tools/serve.py [port] [--root web] [--bind 127.0.0.1]
"""
from __future__ import annotations

import argparse
import functools
import http.server
import mimetypes
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

EXTRA_TYPES = {
    ".svg": "image/svg+xml",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def guess_type(self, path):  # noqa: D401 - stdlib hook
        suffix = Path(path.split("?", 1)[0]).suffix.lower()
        if suffix in EXTRA_TYPES:
            return EXTRA_TYPES[suffix]
        return mimetypes.guess_type(path)[0] or "application/octet-stream"

    def log_message(self, fmt, *args):  # concise stderr logs
        sys.stderr.write(f"[serve] {self.address_string()} - {fmt % args}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the web/ directory over localhost")
    parser.add_argument("port", nargs="?", type=int, default=8123)
    parser.add_argument("--root", default=str(REPO / "web"), help="static root (default: web/)")
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not (root / "index.html").exists():
        print(f"error: index.html not found under {root}", file=sys.stderr)
        return 2

    handler = functools.partial(NoCacheHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer((args.bind, args.port), handler)
    actual_port = server.server_address[1]
    print(f"[serve] root={root}", file=sys.stderr)
    print(f"[serve] open http://{args.bind}:{actual_port}/index.html", file=sys.stderr)
    print(f"SERVE_READY {actual_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
