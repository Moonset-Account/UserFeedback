#!/usr/bin/env python3
"""Run the in-page browser checks with the locally installed Chrome/Chromium."""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = [
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    Path("/usr/bin/google-chrome"),
    Path("/usr/bin/chromium"),
    Path("/usr/bin/chromium-browser"),
]


def find_browser(explicit: str | None) -> Path:
    candidates = [Path(explicit)] if explicit else CANDIDATES
    for candidate in candidates:
        if candidate.is_file() and candidate.exists():
            return candidate
    raise SystemExit(
        "No Chrome/Chromium/Edge executable found. Open the same URL manually or pass --browser."
    )


def wait_for_server(url: str, timeout_seconds: float = 8.0) -> None:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"server did not become ready: {last_error}")


def dump_dom(browser: Path, url: str, profile: Path, timeout_seconds: int) -> str:
    command = [
        str(browser),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--user-data-dir=" + str(profile),
        "--virtual-time-budget=30000",
        "--dump-dom",
        url,
    ]
    completed = subprocess.run(
        command,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout_seconds,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"browser exit {completed.returncode}\n{completed.stderr[-2000:]}")
    return completed.stdout


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080/browser-test.html")
    parser.add_argument("--browser")
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args()
    parsed = urlparse(args.url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("The browser runner only accepts http URLs on localhost.")

    browser = find_browser(args.browser)
    index_url = parsed._replace(path="/index.html", params="", query="", fragment="").geturl()
    wait_for_server(index_url)
    with tempfile.TemporaryDirectory(prefix="feedback-browser-profile-") as profile:
        dom = dump_dom(browser, args.url, Path(profile), args.timeout)

    if 'data-result="passed"' not in dom or "BROWSER_TESTS_PASSED" not in dom:
        print(dom)
        print("Browser checks failed", file=sys.stderr)
        return 1

    marker_start = dom.find("<ol")
    marker_end = dom.find("</ol>", marker_start)
    print(dom[marker_start:marker_end + 5].replace("<li", "\n<li"))
    print("\nAll browser checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
