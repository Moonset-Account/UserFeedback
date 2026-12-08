#!/usr/bin/env python3
"""Tiny localhost-only static file server (stdlib only, no network installs).

Usage: python3 -I tools/serve.py [port]
Serves the workspace root at http://127.0.0.1:<port>/.
"""
import http.server
import os
import socketserver
import sys

HOST = "127.0.0.1"


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        # Prevent browser disk-cache shortcuts so the app-level cache is what
        # the meter actually measures. Revalidation still produces 304s only
        # when the browser chooses to; our JS cache avoids the request at all.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("[http] %s\n" % (fmt % args))


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(root)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    with socketserver.TCPServer((HOST, port), NoCacheHandler) as httpd:
        print(f"Serving {root} at http://{HOST}:{port}/")
        print("  demo : http://%s:%d/index.html" % (HOST, port))
        print("  tests: http://%s:%d/tests.html" % (HOST, port))
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")


if __name__ == "__main__":
    main()
