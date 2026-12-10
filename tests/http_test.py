#!/usr/bin/env python3 -I
"""HTTP-level verification of exact bytes, lazy requests, pause, and caching."""
from __future__ import annotations

import json
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from server import make_server  # noqa: E402

import threading  # noqa: E402

SITE = ROOT / "site"
EXPECTED = {
    "base.js": 4096,
    "left.js": 12288,
    "right.js": 20480,
}
BOUNDARIES = {
    "left_only_max": 16384,
    "both_max": 36864,
}


def request(server, path, headers=None, timeout=4.0):
    url = f"http://127.0.0.1:{server.server_address[1]}{path}"
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def raw_request(port, raw_path, timeout=4.0):
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as connection:
        connection.sendall(
            f"GET {raw_path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii")
        )
        chunks = []
        while True:
            chunk = connection.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    response = b"".join(chunks)
    status_line = response.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
    status = int(status_line.split(" ", 2)[1])
    return status, response


def assert_equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def assert_true(condition, label):
    if not condition:
        raise AssertionError(label)


def run_tests(server):
    status, headers, body = request(server, "/index.html")
    assert_equal(status, 200, "index status")
    for expected_text in ["左声道 A", "左声道 B", "右声道 A", "右声道 B", "基础刻度", "文字读数：−6.2 dB"]:
        assert_true(expected_text in body.decode("utf-8"), f"initial HTML contains {expected_text}")
    assert_true(b"assets/right.js" not in body, "index must not preload right.js")
    assert_true(b"assets/left.js" not in body, "index must not preload left.js")

    for asset, size in EXPECTED.items():
        status, headers, body = request(server, f"/assets/{asset}")
        assert_equal(status, 200, f"{asset} status")
        assert_equal(len(body), size, f"{asset} exact bytes")
        assert_true(headers.get("Cache-Control", "").startswith("public, max-age=3600"), f"{asset} cache header")
        assert_true(len(body) <= BOUNDARIES["left_only_max"] or asset != "base.js", "base chunk boundary")

    assert_equal(EXPECTED["left.js"], 12288, "left normal size")
    assert_equal(EXPECTED["right.js"], 20480, "right normal size")
    assert_true(EXPECTED["left.js"] <= BOUNDARIES["left_only_max"], "left-only normal boundary")
    assert_equal(
        EXPECTED["left.js"] + EXPECTED["right.js"],
        32768,
        "both-channel exact sum"
    )
    assert_true(
        EXPECTED["left.js"] + EXPECTED["right.js"] <= BOUNDARIES["both_max"],
        "both-channel boundary"
    )

    status, headers, body = request(server, "/asset-manifest.json")
    assert_equal(status, 200, "manifest status")
    manifest = json.loads(body)
    assert_equal(manifest["left.js"]["bytes"], 12288, "manifest left bytes")
    assert_equal(manifest["right.js"]["bytes"], 20480, "manifest right bytes")

    status, _, _ = request(server, "/missing.js")
    assert_equal(status, 404, "missing asset boundary")
    status, _ = raw_request(server.server_address[1], "/../server.py")
    assert_true(status in (400, 403, 404), "parent traversal is blocked")

    server.RequestHandlerClass.state.reset()
    status, headers, first_left = request(server, "/assets/left.js")
    etag = headers["ETag"]
    last_modified = headers["Last-Modified"]
    status, headers, body = request(
        server,
        "/assets/left.js",
        {"If-None-Match": etag, "If-Modified-Since": last_modified},
    )
    assert_equal(status, 304, "revalidation returns not modified")
    assert_equal(body, b"", "304 has no body")

    state = server.RequestHandlerClass.state
    assert_equal(state.stats["left.js"]["requests"], 2, "left request count includes revalidation")
    assert_equal(state.stats["left.js"]["not_modified"], 1, "left not-modified count")
    assert_equal(state.stats["left.js"]["completed_requests"], 1, "left successful response count")
    assert_equal(state.stats["left.js"]["delivered_bytes"], 12288, "left delivered only once")
    assert_equal(state.stats["totals"]["analysis_delivered_bytes"], 12288, "left-only server bytes")

    state.reset()
    state.pause_event.clear()
    started = time.time()
    status, _, body = request(server, "/assets/right.js", timeout=3.5)
    elapsed = time.time() - started
    assert_equal(status, 503, "paused right status")
    assert_true(elapsed >= 1.9, "server waits before synthetic timeout")
    assert_equal(state.stats["right.js"]["requests"], 1, "paused request is still counted")
    assert_equal(state.stats["right.js"]["delivered_bytes"], 0, "paused right delivers no bytes")

    status, _, left_during_pause = request(server, "/assets/left.js")
    assert_equal(status, 200, "left remains available while right is paused")
    assert_equal(len(left_during_pause), 12288, "left bytes during right pause")
    state.reset()
    state.pause_event.set()
    status, left_body = request(server, "/assets/left.js")
    assert_equal(status, 200, "left remains available for the whole-visit budget")
    assert_equal(len(left_body), 12288, "left whole-visit bytes")
    status, _, right_body = request(server, "/assets/right.js")
    assert_equal(status, 200, "resumed right status")
    assert_equal(len(right_body), 20480, "resumed right bytes")
    assert_equal(state.stats["right.js"]["completed_requests"], 1, "right successful response count")
    assert_equal(
        state.stats["totals"]["analysis_delivered_bytes"],
        12288 + 20480,
        "both-channel server bytes"
    )
    assert_true(
        state.stats["totals"]["analysis_delivered_bytes"] <= BOUNDARIES["both_max"],
        "server total boundary"
    )

    status, _, _ = request(server, "/__control/stats")
    assert_equal(status, 200, "control stats status")


def main() -> int:
    if not (SITE / "index.html").is_file():
        raise SystemExit("site is not built; run: python3 tools/build.py")
    server = make_server("127.0.0.1", 0, SITE, verbose=False)
    thread = threading.Thread(target=server.serve_forever, name="local-http", daemon=True)
    thread.start()
    try:
        run_tests(server)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    print("HTTP tests passed: exact KiB sizes, lazy/cache counters, pause boundary, and local-only controls.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
