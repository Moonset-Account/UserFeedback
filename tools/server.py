#!/usr/bin/env python3
"""Local static server for the binding-station demo.

- Serves only files under web/ (path traversal rejected).
- .gz / .zbe are returned as raw application/octet-stream bytes so the
  browser never transparently decompresses them.
- Optional ?delay=<ms> on any request sleeps first, to emulate slow links.
- Cache-Control: no-store keeps fetch-count tests deterministic.

Usage:  python3 -I tools/server.py [port]
"""
import os
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.join(os.path.dirname(__file__), "..", "web")
ROOT = os.path.abspath(ROOT)

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".gz": "application/octet-stream",
    ".zbe": "application/octet-stream",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.command, self.path))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        delay = qs.get("delay", ["0"])[0]
        try:
            time.sleep(min(float(delay) / 1000.0, 10.0))
        except ValueError:
            pass

        rel = urllib.parse.unquote(parsed.path.lstrip("/")) or "index.html"
        full = os.path.abspath(os.path.join(ROOT, rel))
        if not full.startswith(ROOT + os.sep) and full != ROOT:
            self.send_error(403, "forbidden")
            return
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            self.send_error(404, "not found")
            return
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError:
            self.send_error(500, "read error")
            return
        ext = os.path.splitext(full)[1]
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("binding-station on http://127.0.0.1:%d/  (Ctrl-C to stop)" % port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
