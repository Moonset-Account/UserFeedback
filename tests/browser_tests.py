"""Real-browser tests with headless Google Chrome over localhost only.

Each launch uses a brand-new temporary user-data-dir (cold load) against an
ephemeral 127.0.0.1 server. The rotation counter is pre-warmed over real HTTP
so the browser's single page load receives a chosen transport:
    warm-up 0 -> identity, 1 -> gzip level 1, 2 -> gzip level 9.

Run from the repository root:
    python3 -I tests/browser_tests.py
Override the binary with CAL_CHROME=/path/to/chrome when needed.
"""
from __future__ import annotations

import http.client
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build as build_mod  # noqa: E402
from tools.server import ROTATION, make_server  # noqa: E402

CURRENT_RELEASE = "cal-2026-12-09"
PREVIOUS_RELEASE = "cal-2026-11-11"
INTEGRITY_RE = re.compile(rb"integrity=\"(sha256-[A-Za-z0-9+/=]+)\"")


def find_chrome() -> str | None:
    env = os.environ.get("CAL_CHROME")
    candidates = [
        env,
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    for name in ("google-chrome", "chromium", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


CHROME = find_chrome()


class DomSummary(HTMLParser):
    def __init__(self):
        super().__init__()
        self.markers = []
        self.script_integrity = 0
        self.html_status = None
        self.text_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div" and attrs.get("id") == "cal-marker":
            self.markers.append(attrs.get("data-cal-release"))
        if tag == "script" and "integrity" in attrs:
            self.script_integrity += 1
        if tag == "html":
            self.html_status = attrs.get("data-script-status")

    def handle_data(self, data):
        self.text_parts.append(data)

    @property
    def text(self):
        return "".join(self.text_parts)


class BrowserHarness:
    def __init__(self, dist_dir: Path, serve_stale: bool):
        self.dist_dir = dist_dir
        self.server = make_server(
            "127.0.0.1", 0,
            dist_dir=dist_dir,
            stale_dir=ROOT / "stale-fixture",
            serve_stale=serve_stale,
        )
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    @property
    def port(self):
        return self.server.server_port

    def warm_up(self, natural_requests: int):
        """Advance the rotation so the next natural response is chosen."""
        for _ in range(natural_requests):
            conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                              timeout=10)
            conn.request("GET", "/calibration.js")
            resp = conn.getresponse()
            resp.read()
            conn.close()
        return ROTATION[natural_requests % len(ROTATION)]

    def load_page_cold(self, page_path: str = "/"):
        profile = tempfile.mkdtemp(prefix="cal-cold-profile-")
        base_args = [
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--no-proxy-server",
            f"--user-data-dir={profile}",
            "--virtual-time-budget=8000",
            "--dump-dom",
            f"http://127.0.0.1:{self.port}{page_path}",
        ]
        try:
            proc = None
            for headless_flag in ("--headless=new", "--headless"):
                candidate = subprocess.run(
                    [CHROME, headless_flag, *base_args],
                    capture_output=True, timeout=45,
                )
                # A non-zero launch with no DOM means the flag itself failed;
                # an SRI-blocked page still exits 0 and emits a DOM, so it is
                # a valid run and must not be retried.
                if candidate.returncode == 0 and candidate.stdout.strip():
                    proc = candidate
                    break
                if proc is None:
                    proc = candidate
        except subprocess.TimeoutExpired as exc:
            self.close()
            raise AssertionError("chrome cold load timed out") from exc
        finally:
            shutil.rmtree(profile, ignore_errors=True)
        summary = DomSummary()
        summary.feed(proc.stdout.decode("utf-8", errors="replace"))
        stderr = proc.stderr.decode("utf-8", errors="replace")
        return proc.returncode, summary, stderr

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def write_stale_page(token: str) -> Path:
    """Test-only page whose script URL asks for the stale fixture."""
    tmp = Path(tempfile.mkdtemp(prefix="cal-stale-site-"))
    shutil.copyfile(ROOT / "dist" / "calibration.js", tmp / "calibration.js")
    html = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<script defer src=\"/calibration.js?fixture=stale\" "
        f"integrity=\"{token}\" "
        "onerror=\"document.documentElement.setAttribute("
        "'data-script-status','blocked')\"></script></head>"
        "<body><main>stale-node simulation</main></body></html>"
    )
    (tmp / "index.html").write_text(html, encoding="utf-8")
    return tmp


@unittest.skipUnless(CHROME, "no local Chrome/Chromium binary found")
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build_mod.build()
        cls.page_bytes = (ROOT / "dist" / "index.html").read_bytes()
        cls.token = INTEGRITY_RE.search(cls.page_bytes).group(1).decode()
        cls.chrome_version = subprocess.run(
            [CHROME, "--version"], capture_output=True, text=True,
            timeout=15).stdout.strip()

    def _assert_current_marker_once(self, summary, transport):
        self.assertEqual(summary.markers, [CURRENT_RELEASE],
                         f"exactly one current marker required ({transport})")
        self.assertEqual(summary.script_integrity, 1)
        self.assertNotIn(PREVIOUS_RELEASE, summary.text)
        self.assertIsNone(summary.html_status,
                          "onerror flag must not be set on success")

    def test_01_current_release_loads_under_all_three_transports(self):
        print(f"\nbrowser: {self.chrome_version}")
        for warm_up, transport in enumerate(ROTATION):
            harness = BrowserHarness(ROOT / "dist", serve_stale=False)
            try:
                chosen = harness.warm_up(warm_up)
                self.assertEqual(chosen, transport)
                code, summary, stderr = harness.load_page_cold()
                self.assertEqual(code, 0, stderr[-500:])
                self._assert_current_marker_once(summary, transport)
            finally:
                harness.close()

    def test_02_previous_release_blocked_under_all_three_transports(self):
        stale_site = write_stale_page(self.token)
        try:
            for warm_up, transport in enumerate(ROTATION):
                harness = BrowserHarness(stale_site, serve_stale=True)
                try:
                    chosen = harness.warm_up(warm_up)
                    self.assertEqual(chosen, transport)
                    code, summary, stderr = harness.load_page_cold()
                    self.assertEqual(code, 0, stderr[-500:])
                    self.assertEqual(
                        summary.markers, [],
                        f"no marker may mount when SRI fails ({transport})")
                    self.assertEqual(summary.html_status, "blocked")
                    self.assertNotIn(PREVIOUS_RELEASE, summary.text,
                                     "previous release string must never "
                                     "reach the rendered DOM")
                    self.assertNotIn(CURRENT_RELEASE, summary.text)
                    lowered = stderr.lower()
                    self.assertTrue(
                        "integrity" in lowered or "blocked" in lowered,
                        "expected an SRI block message in chrome stderr")
                finally:
                    harness.close()
        finally:
            shutil.rmtree(stale_site, ignore_errors=True)

    def test_03_each_cold_load_is_a_fresh_profile(self):
        # Two independent cold loads of the same page must each mount once.
        results = []
        for _ in range(2):
            harness = BrowserHarness(ROOT / "dist", serve_stale=False)
            try:
                harness.warm_up(0)  # identity for both
                _, summary, _ = harness.load_page_cold()
                results.append(summary.markers)
            finally:
                harness.close()
        self.assertEqual(results, [[CURRENT_RELEASE], [CURRENT_RELEASE]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
