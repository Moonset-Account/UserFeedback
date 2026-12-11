"""Local-only static file server with request accounting.

Serves the generated ``site/`` directory on 127.0.0.1. Every response carries
Cache-Control: no-store so each headless run is a genuine cold load. The
server records every request path; the test harness uses this log to prove
that a cold page load fetches exactly one PNG image body rather than both
density candidates.

Run directly for manual checks:  python3 server.py  (then open the printed URL)
"""

from __future__ import annotations

import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from build_fixtures import SITE_DIR

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}


class RecordingHandler(SimpleHTTPRequestHandler):
    request_log: list[str] = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=SITE_DIR, **kwargs)

    def log_message(self, fmt, *args):  # keep stderr quiet in tests
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def guess_type(self, path):
        _, ext = os.path.splitext(path)
        return CONTENT_TYPES.get(ext.lower(), "application/octet-stream")

    def do_GET(self):
        type(self).request_log.append(self.path)
        super().do_GET()


class LocalServer:
    """Context-managed server bound to an ephemeral localhost port."""

    def __init__(self):
        handler = RecordingHandler
        handler.request_log = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def png_requests(self) -> list[str]:
        return [p for p in RecordingHandler.request_log if p.endswith(".png")]

    def all_requests(self) -> list[str]:
        return list(RecordingHandler.request_log)

    def reset_log(self) -> None:
        RecordingHandler.request_log = []

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def main():
    with LocalServer() as server:
        print("serving", SITE_DIR)
        print("entry:", server.base_url + "/index.html")
        print("Ctrl-C to stop")
        try:
            server.thread.join()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
