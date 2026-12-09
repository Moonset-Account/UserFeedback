#!/usr/bin/env python3
"""Localhost-only static server for the calibrator console.

Serves the workspace root with an explicit application/wasm MIME type so
WebAssembly.compileStreaming works. Binds to 127.0.0.1 only; no network
targets beyond localhost are ever contacted.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import os
import socketserver

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoCacheHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def end_headers(self):
        if self.path.endswith(".wasm"):
            self.send_header("Content-Type", "application/wasm")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):  # quieter logs
        pass


class ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


def main() -> int:
    parser = argparse.ArgumentParser(description="Localhost static server for the calibrator app")
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    handler = functools.partial(NoCacheHTTPRequestHandler)
    with ReusableTCPServer((args.host, args.port), handler) as httpd:
        print(f"Serving {ROOT}")
        print(f"Console:  http://{args.host}:{args.port}/index.html")
        print(f"Tests:    http://{args.host}:{args.port}/test/browser.html")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nServer stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
