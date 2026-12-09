#!/usr/bin/env python3
"""Local-only static host that rotates transfer encodings.

For the calibration script every natural request rotates through
identity -> gzip (level 1) -> gzip (level 9) -> identity ... while the
DECODED entity body stays byte-identical. The host page itself is always
served uncompressed so its single SRI token is trivially inspectable.

Test-only controls (never needed by normal visitors, never remote-enabled):
  * start the server with --serve-stale, then request
    /calibration.js?fixture=stale to receive the previous release body;
  * /calibration.js?encoding=identity|gzip1|gzip9 forces one transport
    without advancing the rotation counter.

Binds 127.0.0.1 only. Stdlib-only; no third-party packages, no network.
"""
from __future__ import annotations

import argparse
import gzip
import http.server
import socketserver
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIST = ROOT / "dist"
DEFAULT_STALE = ROOT / "stale-fixture"

SCRIPT_PATH = "/calibration.js"
ROTATION = ("identity", "gzip1", "gzip9")
ENCODING_HEADER = {
    "identity": None,
    "gzip1": "gzip",
    "gzip9": "gzip",
}
GZIP_LEVEL = {"gzip1": 1, "gzip9": 9}


class CalibrationHandler(http.server.BaseHTTPRequestHandler):
    server_version = "LocalCalHost/1.0"
    protocol_version = "HTTP/1.1"

    # Populated by CalibrationServer; dist holds the current release,
    # stale_dir optionally holds the previous release fixture.
    dist_dir: Path = DEFAULT_DIST
    stale_dir: Path | None = None

    # -- helpers ---------------------------------------------------------
    def _send_bytes(self, body: bytes, content_type: str,
                    encoding: str, status: int = 200) -> None:
        headers = [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("Vary", "Accept-Encoding"),
        ]
        if ENCODING_HEADER[encoding]:
            headers.append(("Content-Encoding", ENCODING_HEADER[encoding]))
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _gzip(self, body: bytes, level: int) -> bytes:
        # mtime=0 keeps the wire bytes deterministic for repeatable tests.
        return gzip.compress(body, compresslevel=level, mtime=0)

    def _serve_script(self, fixture: str, forced_encoding: str | None) -> None:
        if fixture == "stale":
            if self.stale_dir is None:
                self._send_bytes(b"stale fixture disabled\n", "text/plain",
                                 "identity", status=404)
                return
            body = (self.stale_dir / "calibration.js").read_bytes()
        else:
            body = (self.dist_dir / "calibration.js").read_bytes()

        if forced_encoding is not None:
            encoding = forced_encoding
        else:
            with self.server.rotation_lock:
                index = self.server.rotation_index % len(ROTATION)
                self.server.rotation_index += 1
                encoding = ROTATION[index]

        if encoding == "identity":
            payload = body
        else:
            payload = self._gzip(body, GZIP_LEVEL[encoding])
        self._send_bytes(payload, "application/javascript; charset=utf-8",
                         encoding)

    # -- routing ---------------------------------------------------------
    def do_GET(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle()

    def _handle(self) -> None:
        parsed = self._parse()
        if parsed is None:
            return
        path, query = parsed

        if path == SCRIPT_PATH:
            fixture = query.get("fixture", ["current"])[-1]
            if fixture not in ("current", "stale"):
                self._send_bytes(b"unknown fixture\n", "text/plain",
                                 "identity", status=400)
                return
            forced = query.get("encoding", [None])[-1]
            if forced is not None and forced not in ROTATION:
                self._send_bytes(b"unknown encoding\n", "text/plain",
                                 "identity", status=400)
                return
            self._serve_script(fixture, forced)
            return

        # Only two explicit static pages exist; no directory listing.
        if path in ("/", "/index.html"):
            page = (self.dist_dir / "index.html").read_bytes()
            self._send_bytes(page, "text/html; charset=utf-8", "identity")
            return
        if path == "/SHA256SUMS":
            data = (self.dist_dir / "SHA256SUMS").read_bytes()
            self._send_bytes(data, "text/plain; charset=utf-8", "identity")
            return
        self._send_bytes(b"not found\n", "text/plain", "identity", status=404)

    def _parse(self):
        from urllib.parse import urlparse, parse_qs

        parsed = urlparse(self.path)
        try:
            parse_qs(parsed.query, strict_parsing=True)
        except ValueError:
            self._send_bytes(b"bad query\n", "text/plain",
                             "identity", status=400)
            return None
        return parsed.path, parse_qs(parsed.query)

    def log_message(self, fmt: str, *args) -> None:
        # Keep test output clean; stderr logging can be re-enabled by callers.
        if getattr(self.server, "quiet", True):
            return
        super().log_message(fmt, *args)


class CalibrationServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, dist_dir: Path,
                 stale_dir: Path | None, quiet: bool = True):
        super().__init__(addr, handler)
        self.dist_dir = dist_dir
        self.stale_dir = stale_dir
        self.rotation_index = 0
        self.rotation_lock = threading.Lock()
        self.quiet = quiet
        handler.dist_dir = dist_dir
        handler.stale_dir = stale_dir


def make_server(host: str = "127.0.0.1", port: int = 0, *,
                dist_dir: Path = DEFAULT_DIST,
                stale_dir: Path | None = DEFAULT_STALE,
                serve_stale: bool = False,
                quiet: bool = True) -> CalibrationServer:
    """Factory used by both the CLI entry point and the test-suite."""
    return CalibrationServer(
        (host, port),
        CalibrationHandler,
        dist_dir=dist_dir,
        stale_dir=stale_dir if serve_stale else None,
        quiet=quiet,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Local calibration host")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--dist", type=Path, default=DEFAULT_DIST)
    parser.add_argument("--serve-stale", action="store_true",
                        help="enable the ?fixture=stale test-only route")
    args = parser.parse_args()
    if not (args.dist / "index.html").exists():
        raise SystemExit("dist/ missing; run: python3 -I tools/build.py")
    server = make_server(args.host, args.port, dist_dir=args.dist,
                         serve_stale=args.serve_stale, quiet=False)
    print(f"serving {args.dist} on http://{args.host}:{server.server_port}")
    print("rotation per script request:", " -> ".join(ROTATION))
    if args.serve_stale:
        print("test-only stale route enabled: /calibration.js?fixture=stale")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
