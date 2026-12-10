#!/usr/bin/env python3
"""Local-only static server with deterministic test controls and counters."""
from __future__ import annotations

import argparse
import functools
import json
import threading
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SITE = ROOT / "site"
ANALYSIS_ASSETS = {"left.js", "right.js"}


@dataclass
class ServerState:
    stats: dict[str, dict[str, int]] = field(default_factory=dict)
    pause_event: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.pause_event.set()
        self.stats = {
            "base.js": {"requests": 0, "delivered_bytes": 0, "not_modified": 0, "completed_requests": 0},
            "left.js": {"requests": 0, "delivered_bytes": 0, "not_modified": 0, "completed_requests": 0},
            "right.js": {"requests": 0, "delivered_bytes": 0, "not_modified": 0, "completed_requests": 0}
        }
        self.stats["totals"] = {
            "analysis_requests": 0,
            "analysis_delivered_bytes": 0
        }


class LocalStaticHandler(SimpleHTTPRequestHandler):
    server_version = "LocalFeedbackServer/1.0"
    state = ServerState()
    stats_lock = threading.Lock()

    def log_message(self, format: str, *args: object) -> None:
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send_json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _handle_control(self, action: str) -> None:
        state = self.state
        if action == "pause-right":
            state.pause_event.clear()
            self._send_json({"paused": True, "asset": "right.js"})
            return
        if action == "resume-right":
            state.pause_event.set()
            self._send_json({"paused": False, "asset": "right.js"})
            return
        if action == "stats":
            self._send_json({"stats": state.stats, "right_paused": not state.pause_event.is_set()})
            return
        if action == "reset":
            state.reset()
            self._send_json({"reset": True, "stats": state.stats})
            return
        self._send_json({"error": "unknown control action"}, HTTPStatus.NOT_FOUND)

    def do_GET(self) -> None:  # noqa: N802 (stdlib API)
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/__control/"):
            self._handle_control(path.rsplit("/", 1)[-1])
            return
        super().do_GET()

    def end_headers(self) -> None:
        parsed_path = urlparse(self.path).path
        if parsed_path.startswith("/assets/") and not parsed_path.startswith("/__control/"):
            self.send_header("Cache-Control", "public, max-age=3600, immutable")
        super().end_headers()

    def send_head(self):  # type: ignore[override]
        path = urlparse(self.path).path
        asset_name = Path(path).name

        if asset_name == "right.js" and not self.state.pause_event.wait(timeout=2.0):
            self.send_error(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "Synthetic pause: right-channel analysis is temporarily unavailable"
            )
            return None

        if asset_name in self.state.stats:
            with self.stats_lock:
                self.state.stats[asset_name]["requests"] += 1
                if asset_name in ANALYSIS_ASSETS:
                    self.state.stats["totals"]["analysis_requests"] += 1

        site_root = Path(self.directory).resolve()
        requested_path = Path(self.translate_path(path))
        try:
            requested_path.relative_to(site_root)
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN, "Synthetic static server rejects paths outside site")
            return None

        result = super().send_head()
        if asset_name in self.state.stats:
            if self.response_code == HTTPStatus.NOT_MODIFIED:
                with self.stats_lock:
                    self.state.stats[asset_name]["not_modified"] += 1
                return result
            if self.response_code != HTTPStatus.OK:
                return result

            try:
                size = requested_path.stat().st_size
            except OSError:
                size = 0
            with self.stats_lock:
                self.state.stats[asset_name]["completed_requests"] += 1
                self.state.stats[asset_name]["delivered_bytes"] += size
                if asset_name in ANALYSIS_ASSETS:
                    self.state.stats["totals"]["analysis_delivered_bytes"] += size
        return result


def make_server(host: str, port: int, site: Path, verbose: bool) -> ThreadingHTTPServer:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("This synthetic test server may only bind to localhost.")
    handler = functools.partial(LocalStaticHandler, directory=str(site.resolve()))
    server = ThreadingHTTPServer((host, port), handler)
    server.verbose = verbose  # type: ignore[attr-defined]
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve synthetic feedback-studio static files.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--site", type=Path, default=DEFAULT_SITE)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    site = args.site.resolve()
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("This synthetic test server may only bind to localhost.")
    if not (site / "index.html").is_file():
        raise SystemExit(f"missing {site / 'index.html'}; run python3 tools/build.py first")
    server = make_server(args.host, args.port, site, args.verbose)
    print(f"Serving {site} on http://{args.host}:{server.server_address[1]}")
    print(f"Browser entry: http://{args.host}:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping server")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
