#!/usr/bin/env python3
"""Real-browser differential matrix for the synthetic proof legend app.

This runner uses the installed Python Playwright package and the local Chromium
cache. It starts a zero-dependency localhost static server, exercises two
themes, four viewport widths (including breakpoint boundaries), and two CSS
response orders, then compares the public page with review.html.

No network services or external sites are used.
"""

from __future__ import annotations

import json
import re
import sys
import time
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
LEGEND_PATH = ROOT / "assets" / "data" / "legends.json"

VIEWPORTS = [
    {"name": "wide-1280", "width": 1280, "height": 800},
    {"name": "narrow-390", "width": 390, "height": 844},
    {"name": "boundary-max-760", "width": 760, "height": 900},
    {"name": "boundary-min-761", "width": 761, "height": 900},
]
THEMES = ["light", "dark"]
ORDERS = ["base-first", "theme-first"]

SNAPSHOT_JS = r"""
() => {
  const decodeCssContent = (value) => {
    if (!value || value === 'none' || value === 'normal') return value || '';
    try {
      const parsed = JSON.parse(value);
      if (typeof parsed === 'string') return parsed;
    } catch (error) {
      // Computed CSS strings are normally JSON-compatible here.
    }
    const quoted = value.match(/^(["'])([\s\S]*)\1$/);
    if (quoted) return quoted[2].replace(/\\(.)/g, '$1');
    return value;
  };

  return Array.from(document.querySelectorAll('.legend-item[data-legend-id]')).map((item) => {
    const id = item.dataset.legendId;
    const textElement = item.querySelector('[data-role="visible-text"]');
    const probe = item.querySelector('[data-role="css-probe"]');
    const textStyle = getComputedStyle(textElement);
    const probeStyle = getComputedStyle(probe, '::before');
    return {
      id,
      text: textElement.textContent,
      color: textStyle.color,
      probeText: decodeCssContent(probeStyle.content),
      probeRawContent: probeStyle.content,
      narrowMediaMatches: window.matchMedia('(max-width: 760px)').matches,
      wideMediaMatches: window.matchMedia('(min-width: 761px)').matches,
      viewportWidth: window.innerWidth
    };
  });
}
"""

CSS_AUDIT_JS = r"""
async (selectedTheme) => {
  const urls = [
    'assets/css/base.css',
    `assets/css/themes/${selectedTheme}.css`
  ];
  return Promise.all(urls.map(async (url) => {
    const response = await fetch(url, { cache: 'no-store' });
    const text = await response.text();
    return {
      url,
      status: response.status,
      hasInternalBatch: /INTERNAL[-_ ]?BATCH|内部打样批号|BATCH[-_]?20\d{6}[-_]?\d+/i.test(text),
      hasInternalCommentMarker: text.includes('内部打样')
    };
  }));
}
"""

READY_JS = """
() => window.__proofState && window.__proofState.ready === true
"""

LEGEND_COUNT_JS = """
() => document.querySelectorAll('.legend-item[data-legend-id]').length === 6
"""

THEME_STATE_JS = """
(wanted) => window.__proofState && window.__proofState.theme === wanted
"""


class LocalStaticHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, fmt, *args):
        return


def start_server() -> tuple[ThreadingHTTPServer, str, Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalStaticHandler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def classify_css(url: str) -> dict[str, str | None]:
    path = urlparse(url).path
    if path == "/assets/css/base.css" or path == "/proof/internal/base.internal.css":
        return {"role": "base", "theme": None}
    match = re.fullmatch(r"/assets/css/themes/(light|dark)\.css", path)
    if match:
        return {"role": "theme", "theme": match.group(1)}
    match = re.fullmatch(r"/proof/internal/themes/(light|dark)\.internal\.css", path)
    if match:
        return {"role": "theme", "theme": match.group(1)}
    return {"role": "other", "theme": None}


def count_public_theme_requests(urls: list[str]) -> dict[str, int]:
    counts = {"light": 0, "dark": 0, "base": 0}
    for url in urls:
        path = urlparse(url).path
        if path == "/assets/css/base.css":
            counts["base"] += 1
        match = re.fullmatch(r"/assets/css/themes/(light|dark)\.css", path)
        if match:
            counts[match.group(1)] += 1
    return counts


def rgb_to_hex(color: str) -> str:
    match = re.search(r"rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)", color, re.IGNORECASE)
    if not match:
        return color
    return "#" + "".join(f"{int(value):02x}" for value in match.groups())


def wait_for_ready(page) -> None:
    page.wait_for_function(READY_JS, timeout=20000)
    page.wait_for_function(LEGEND_COUNT_JS, timeout=5000)


def run_scenario(browser, server_url: str, legends: list[dict], scenario: dict) -> None:
    theme = scenario["theme"]
    viewport = scenario["viewport"]
    order = scenario["order"]
    narrow = viewport["width"] <= 760
    unselected = "dark" if theme == "light" else "light"

    context = browser.new_context(
        viewport={"width": viewport["width"], "height": viewport["height"]},
        device_scale_factor=1,
        locale="zh-CN",
    )
    page_errors: list[str] = []
    css_requests: list[str] = []
    all_request_urls: list[str] = []

    page = context.new_page()
    server_port = urlparse(server_url).port
    started_at = time.perf_counter()

    def on_page_error(error) -> None:
        page_errors.append(str(error))

    def on_request(request) -> None:
        all_request_urls.append(request.url)
        path = urlparse(request.url).path
        if request.resource_type == "stylesheet" and re.search(r"\.css(?:\?|$)", path):
            css_requests.append(request.url)

    page.on("pageerror", on_page_error)
    page.on("request", on_request)

    def handle_route(route) -> None:
        info = classify_css(route.request.url)
        delay_ms = 0
        if order == "base-first" and info["role"] == "theme":
            delay_ms = 350
        if order == "theme-first" and info["role"] == "base":
            delay_ms = 350
        if delay_ms:
            time.sleep(delay_ms / 1000.0)
        route.continue_()

    page.route("**/*.css", handle_route)

    try:
        public_url = f"{server_url}/index.html?theme={theme}&order={order}"
        page.goto(public_url, wait_until="domcontentloaded", timeout=30000)
        wait_for_ready(page)
        public_ready_ms = round((time.perf_counter() - started_at) * 1000)
        assert public_ready_ms < 15000, f"public page ready too slowly: {public_ready_ms}ms"
        public_snapshot = page.evaluate(SNAPSHOT_JS)

        reference_page = context.new_page()
        reference_errors: list[str] = []
        reference_page.on("pageerror", lambda error: reference_errors.append(str(error)))
        reference_page.goto(
            f"{server_url}/review.html?theme={theme}",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        wait_for_ready(reference_page)
        reference_snapshot = reference_page.evaluate(SNAPSHOT_JS)

        assert len(public_snapshot) == len(legends) == 6
        assert not page_errors, f"public page errors: {page_errors}"
        assert not reference_errors, f"reference page errors: {reference_errors}"

        for index, legend in enumerate(legends):
            actual = public_snapshot[index]
            expected_reference = reference_snapshot[index]
            expected_hex = legend["colors"][theme]["narrow" if narrow else "wide"]

            assert actual["id"] == legend["id"] == expected_reference["id"]
            assert actual["text"] == legend["text"], f"visible text {legend['id']}"
            assert actual["probeText"] == legend["text"], (
                f"CSS content probe {legend['id']}: decoded={actual['probeText']!r} "
                f"raw={actual['probeRawContent']!r}"
            )
            assert actual["text"] == expected_reference["text"], f"public/internal text {legend['id']}"
            assert actual["probeText"] == expected_reference["probeText"], (
                f"public/internal CSS content {legend['id']}"
            )
            assert actual["color"] == expected_reference["color"], (
                f"computed color mismatch {legend['id']} at {viewport['name']}/{order}: "
                f"{actual['color']} != {expected_reference['color']}"
            )
            assert rgb_to_hex(actual["color"]).lower() == expected_hex.lower(), (
                f"expected {theme} {'narrow' if narrow else 'wide'} {expected_hex} "
                f"for {legend['id']}, got {actual['color']}"
            )
            assert actual["narrowMediaMatches"] is narrow
            assert actual["wideMediaMatches"] is not narrow

        initial_counts = count_public_theme_requests(css_requests)
        assert initial_counts["base"] == 1, f"base request count {initial_counts}"
        assert initial_counts[theme] == 1, f"selected theme count {initial_counts}"
        assert initial_counts[unselected] == 0, f"unselected theme requested: {initial_counts}"

        css_audit = page.evaluate(CSS_AUDIT_JS, theme)
        for audit in css_audit:
            assert audit["status"] == 200, audit
            assert not audit["hasInternalBatch"], f"batch marker in {audit['url']}"
            assert not audit["hasInternalCommentMarker"], f"internal marker in {audit['url']}"

        page.click(f'[data-theme-choice="{unselected}"]')
        page.wait_for_function(THEME_STATE_JS, arg=unselected, timeout=15000)

        switched_snapshot = page.evaluate(SNAPSHOT_JS)
        switched_counts = count_public_theme_requests(css_requests)
        assert switched_counts[unselected] == initial_counts[unselected] + 1, (
            f"switch request count {switched_counts} vs {initial_counts}"
        )
        assert switched_counts[theme] == initial_counts[theme], (
            f"previous theme re-requested: {switched_counts}"
        )

        for index, legend in enumerate(legends):
            actual = switched_snapshot[index]
            expected_hex = legend["colors"][unselected]["narrow" if narrow else "wide"]
            assert actual["text"] == legend["text"], f"text after switch {legend['id']}"
            assert rgb_to_hex(actual["color"]).lower() == expected_hex.lower(), (
                f"switched {unselected} color for {legend['id']}: "
                f"{actual['color']} != {expected_hex}"
            )

        for request_url in all_request_urls:
            parsed_request = urlparse(request_url)
            assert parsed_request.hostname == "127.0.0.1", (
                f"non-local request is forbidden by the synthetic-only test: {request_url}"
            )
            assert parsed_request.port == server_port, (
                f"request did not use the ephemeral localhost test server: {request_url}"
            )

        reference_page.close()
        return {"public_ready_ms": public_ready_ms}
    finally:
        context.close()


def main() -> int:
    legends = json.loads(LEGEND_PATH.read_text(encoding="utf-8"))
    server, server_url, _thread = start_server()
    passed = 0
    failures: list[dict[str, str]] = []
    ready_times_ms: list[int] = []

    scenarios = [
        {"theme": theme, "viewport": viewport, "order": order}
        for theme in THEMES
        for viewport in VIEWPORTS
        for order in ORDERS
    ]
    print(f"Python Playwright browser matrix: {len(scenarios)} scenarios "
          "(2 themes x 4 widths x 2 response orders)")

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                args=["--disable-dev-shm-usage"],
            )
            try:
                for scenario in scenarios:
                    name = (
                        f"{scenario['theme']}/{scenario['viewport']['name']}/"
                        f"{scenario['order']}"
                    )
                    try:
                        timing = run_scenario(browser, server_url, legends, scenario)
                        passed += 1
                        ready_ms = timing["public_ready_ms"]
                        ready_times_ms.append(ready_ms)
                        print(f"PASS {name} (public-ready {ready_ms}ms)")
                    except Exception as error:  # noqa: BLE001 - report matrix failure
                        failures.append({"name": name, "message": str(error)})
                        print(f"FAIL {name}", file=sys.stderr)
                        traceback.print_exc()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    print(json.dumps({
        "runner": "python-playwright",
        "status": "passed" if not failures else "failed",
        "passed": passed,
        "total": len(scenarios),
        "public_ready_ms": {
            "min": min(ready_times_ms) if ready_times_ms else None,
            "avg": round(sum(ready_times_ms) / len(ready_times_ms)) if ready_times_ms else None,
            "max": max(ready_times_ms) if ready_times_ms else None,
            "budget_max": 15000
        },
        "failures": failures,
    }, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
