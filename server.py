#!/usr/bin/env python3
"""Local read-only demo server for the "resume reading with fixed 4096-byte
revision" scenario.

Everything is synthetic and served from 127.0.0.1 only. No third-party
packages and no network access are required.

Endpoints
---------
GET  /image.bin            The 4096-byte revision. Supports Range, ETag,
                           If-Range (strong and weak), If-None-Match and
                           If-Modified-Since per RFC 9110.
POST /control/revision     Switch the served revision ("old"/"new").
                           Local control plane for the verification session.
GET  /                     Static browser entry (files in ./web).

Synthetic byte rule (from the task statement)
---------------------------------------------
old revision: byte i = (i + 1) mod 251
new revision: byte i = (i + 2) mod 251
Both revisions are exactly 4096 bytes.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
from email.utils import formatdate
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

LENGTH = 4096
BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"

# Synthetic 4096-byte revisions.
REVISIONS = {
    "old": bytes((i + 1) % 251 for i in range(LENGTH)),
    "new": bytes((i + 2) % 251 for i in range(LENGTH)),
}

# Deterministic, distinct modification times for the two revisions.
REV_MTIME = {
    "old": 1_700_000_000,
    "new": 1_700_003_600,  # one hour later, still a fixed synthetic clock
}


class State:
    """Thread-safe pointer to the currently served revision."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._revision = "old"

    def get(self) -> str:
        with self._lock:
            return self._revision

    def set(self, revision: str) -> bool:
        if revision not in REVISIONS:
            return False
        with self._lock:
            self._revision = revision
        return True


STATE = State()


# ---------------------------------------------------------------------------
# Range header parsing (RFC 9110, bytes unit only)
# ---------------------------------------------------------------------------

def parse_byte_ranges(header_value: str, size: int):
    """Parse a Range header value.

    Returns a list of (start, end_inclusive) tuples, or None when the range
    is malformed / uses an unsupported unit (the request then proceeds as a
    normal 200 response). An unsatisfiable syntactically valid range returns
    an empty list, which the caller turns into 416.
    """
    if not header_value:
        return None
    value = header_value.strip()
    if not value.lower().startswith("bytes="):
        return None
    spec = value[len("bytes="):].strip()
    if not spec:
        return None

    ranges: list[tuple[int, int]] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            return None
        if part.count("-") != 1:
            return None
        first, last = part.split("-", 1)
        first = first.strip()
        last = last.strip()
        if first == "":
            # Suffix range: bytes=-N -> last N bytes.
            if last == "" or not last.isascii() or not last.isdigit():
                return None
            suffix = int(last)
            if suffix == 0:
                # bytes=-0 is unsatisfiable.
                return []
            if suffix >= size:
                ranges.append((0, size - 1))
            else:
                ranges.append((size - suffix, size - 1))
        else:
            if not first.isascii() or not first.isdigit():
                return None
            start = int(first)
            if start >= size:
                return []  # unsatisfiable
            if last == "":
                end = size - 1
            else:
                if not last.isascii() or not last.isdigit():
                    return None
                end = int(last)
                if end < start:
                    return []  # inverted range is unsatisfiable
                end = min(end, size - 1)
            ranges.append((start, end))
    return ranges or None


def if_range_allows(if_range: str | None, current_etag: str,
                    current_mtime: int) -> bool | None:
    """Evaluate If-Range.

    True  -> apply the Range header (206)
    False -> ignore the Range header and send the whole representation (200)
    None  -> no usable If-Range header (also apply Range when present)
    """
    if if_range is None:
        return None
    value = if_range.strip()
    if not value:
        return None
    if value.startswith(("W/", "w/")):
        # RFC 9110: a weak validator in If-Range cannot be used; the field
        # is ignored, so Range is still processed normally.
        return True
    if value.startswith('"') and value.endswith('"'):
        return value == current_etag
    # Otherwise treat it as an HTTP-date. Unparseable dates cannot match.
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(value)
        if dt is None:
            return False
        # Range may be sent if the representation has not changed since the
        # given date: Last-Modified <= If-Range date.
        return current_mtime <= dt.timestamp()
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "LocalRangeDemo/1.0"
    protocol_version = "HTTP/1.1"

    # -- helpers -----------------------------------------------------------

    def _etag(self, revision: str) -> str:
        return f'"{revision}-rev-4096"'

    def _send_bytes(self, status: HTTPStatus, body: bytes,
                    content_type: str, extra_headers: list[tuple[str, str]] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        for name, val in extra_headers or []:
            self.send_header(name, val)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_empty(self, status: HTTPStatus,
                    extra_headers: list[tuple[str, str]] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        for name, val in extra_headers or []:
            self.send_header(name, val)
        self.end_headers()

    def _send_resource(self, head_only: bool) -> None:
        revision = STATE.get()
        body = REVISIONS[revision]
        etag = self._etag(revision)
        mtime = REV_MTIME[revision]
        http_date = formatdate(mtime, usegmt=True)

        common = [
            ("ETag", etag),
            ("Last-Modified", http_date),
        ]

        range_header = self.headers.get("Range")
        if_range = self.headers.get("If-Range")

        ranges = parse_byte_ranges(range_header, len(body)) if range_header else None

        if ranges is not None:
            decision = if_range_allows(if_range, etag, mtime)
            if decision is False:
                ranges = None  # representation changed: full new body

        # 304 only makes sense for full (non-range) GET requests.
        if ranges is None and not head_only:
            inm = self.headers.get("If-None-Match")
            if inm is not None:
                tags = {t.strip() for t in inm.split(",")}
                if "*" in tags or etag in tags:
                    self._send_empty(HTTPStatus.NOT_MODIFIED, common)
                    return
            ims = self.headers.get("If-Modified-Since")
            if ims and inm is None:
                from email.utils import parsedate_to_datetime
                try:
                    dt = parsedate_to_datetime(ims)
                    if dt is not None and mtime <= dt.timestamp():
                        self._send_empty(HTTPStatus.NOT_MODIFIED, common)
                        return
                except (TypeError, ValueError):
                    pass

        if ranges is None:
            # Full representation.
            self._send_bytes(
                HTTPStatus.OK,
                b"" if head_only else body,
                "application/octet-stream",
                common,
            )
            return

        if len(ranges) == 0:
            # Syntactically valid but unsatisfiable.
            self._send_empty(
                HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE,
                [("Content-Range", f"bytes */{len(body)}"),
                 ("ETag", etag), ("Last-Modified", http_date)],
            )
            return

        if len(ranges) == 1:
            start, end = ranges[0]
            chunk = b"" if head_only else body[start:end + 1]
            self._send_bytes(
                HTTPStatus.PARTIAL_CONTENT,
                chunk,
                "application/octet-stream",
                [
                    ("Content-Range", f"bytes {start}-{end}/{len(body)}"),
                    ("ETag", etag),
                    ("Last-Modified", http_date),
                ],
            )
            return

        # Multipart/byteranges response.
        boundary = "resume-demo-boundary-4096"
        parts: list[bytes] = []
        for start, end in ranges:
            parts.append(
                (
                    f"--{boundary}\r\n"
                    "Content-Type: application/octet-stream\r\n"
                    f"Content-Range: bytes {start}-{end}/{len(body)}\r\n\r\n"
                ).encode("ascii")
            )
            if not head_only:
                parts.append(body[start:end + 1])
            parts.append(b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode("ascii"))
        payload = b"".join(parts)
        self._send_bytes(
            HTTPStatus.PARTIAL_CONTENT,
            payload,
            f"multipart/byteranges; boundary={boundary}",
            common,
        )

    # -- routing -----------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/image.bin":
            self._send_resource(head_only=False)
            return
        if path == "/healthz":
            self._send_bytes(HTTPStatus.OK, b"ok\n", "text/plain; charset=utf-8")
            return
        self._serve_static(path)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/image.bin":
            self._send_resource(head_only=True)
            return
        self._serve_static(parsed.path, head_only=True)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/control/revision":
            self._send_empty(HTTPStatus.NOT_FOUND)
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            revision = payload.get("revision")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_empty(HTTPStatus.BAD_REQUEST)
            return
        if not STATE.set(revision):
            self._send_empty(HTTPStatus.BAD_REQUEST)
            return
        body = json.dumps({"revision": revision}).encode("utf-8")
        self._send_bytes(HTTPStatus.OK, body, "application/json")

    def _serve_static(self, path: str, head_only: bool = False) -> None:
        if path == "/":
            path = "/index.html"
        # Resolve inside WEB_DIR and block traversal.
        candidate = (WEB_DIR / path.lstrip("/")).resolve()
        try:
            candidate.relative_to(WEB_DIR.resolve())
        except ValueError:
            self._send_empty(HTTPStatus.NOT_FOUND)
            return
        if not candidate.is_file():
            self._send_empty(HTTPStatus.NOT_FOUND)
            return
        ctype = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        data = candidate.read_bytes()
        self._send_bytes(
            HTTPStatus.OK,
            b"" if head_only else data,
            ctype,
            [("Cache-Control", "no-store")],
        )

    def log_message(self, fmt: str, *args) -> None:  # quieter test output
        print(f"[server] {self.address_string()} - {fmt % args}")


def build_server(host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = build_server(args.host, args.port)
    actual_host, actual_port = server.server_address[:2]
    print(f"Serving on http://{actual_host}:{actual_port}")
    print(f"Initial revision: {STATE.get()} (4096 bytes)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
