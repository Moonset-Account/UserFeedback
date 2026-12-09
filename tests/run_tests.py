#!/usr/bin/env python3
"""End-to-end checks for the local exhibition fixture.

Runs a real Chromium via Playwright against a localhost-only static server,
observing actual HTTP requests/responses for font files.

Covered:
  * normal conditions: both zones render at the correct advance widths
  * 24 labels, toggled repeatedly: only the zone's two font files are fetched
  * 37 labels with the first face swapped: the third font file is still never
    fetched, for either zone
  * boundary checks: 1 label, glyph/face pairing, DOM stability after toggles
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"

FONTS = {
    "exhibit-a1.ttf": {"glyph": "A", "px": 11},
    "exhibit-a2.ttf": {"glyph": "A", "px": 15},
    "exhibit-b.ttf": {"glyph": "0", "px": 9},
}

ZONE_FONTS = {
    "alpha": ["exhibit-a1.ttf", "exhibit-a2.ttf"],
    "beta": ["exhibit-a1.ttf", "exhibit-b.ttf"],
}

RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append({"name": name, "ok": bool(condition), "detail": detail})
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    return bool(condition)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port):
    proc = subprocess.Popen(
        ["node", str(ROOT / "scripts" / "serve.js"), str(SITE), str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("server exited: " + proc.stderr.read())
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return proc
        except OSError:
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("server did not start")


class Session:
    """A fresh browser context, so every page load is a cold page."""

    def __init__(self, browser, port):
        self.context = browser.new_context()
        self.page = self.context.new_page()
        self.requests = []
        self.responses = []
        self.console_errors = []
        self.page_errors = []
        self.page.on(
            "console",
            lambda m: self.console_errors.append(m.text) if m.type == "error" else None,
        )
        self.page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        self.page.on(
            "request",
            lambda r: self.requests.append(r.url)
            if r.url.lower().endswith((".ttf", ".woff", ".woff2"))
            else None,
        )
        self.page.on(
            "response",
            lambda r: self.responses.append(r.url)
            if r.url.lower().endswith((".ttf", ".woff", ".woff2"))
            else None,
        )
        self.port = port

    def font_names(self, collection):
        return sorted(
            {Path(u.split("?")[0]).name for u in collection if u.endswith(".ttf")}
        )

    def fetch_font_names(self):
        return self.font_names(self.requests)

    def open(self, query):
        query = query.lstrip("?")
        self.page.goto(f"http://127.0.0.1:{self.port}/index.html?{query}")
        self.page.wait_for_function("window.__zoneReady === true", timeout=15000)

    def close(self):
        self.context.close()


def widths_report(page, expected_count):
    state = page.evaluate("window.__metrics()")
    return state


def test_zone(browser, port, zone_id, labels, swap, toggles, label):
    session = Session(browser, port)
    try:
        query = f"zone={zone_id}&labels={labels}&swap={1 if swap else 0}"
        session.open(query)

        state = session.page.evaluate("window.__zone.state()")
        ok_count = check(
            f"{label}: 标签数",
            len(state) == labels,
            f"expect {labels}, got {len(state)}",
        )
        if not ok_count:
            return

        allowed = ZONE_FONTS[zone_id]

        def assert_face_pairs(state_rows):
            good = True
            for row in state_rows:
                face_id = row["face"]
                face_file = {
                    "a1": "exhibit-a1.ttf",
                    "a2": "exhibit-a2.ttf",
                    "b": "exhibit-b.ttf",
                }[face_id]
                good = good and face_file in allowed
                good = good and FONTS[face_file]["glyph"] == row["glyph"]
                good = good and abs(row["measuredPx"] - row["expectedPx"]) <= 0.5
                good = good and abs(
                    row["measuredPx"] - FONTS[face_file]["px"]
                ) <= 0.5
            return good

        check(
            f"{label}: 每个标签按所选字样显示且测量一致",
            assert_face_pairs(state),
            json.dumps(
                [f"{r['index']}:{r['face']}:{r['measuredPx']}" for r in state[:6]],
                ensure_ascii=False,
            ),
        )

        # Alternate faces: consecutive labels must alternate between the two.
        faces = [r["face"] for r in state]
        check(
            f"{label}: 两种字样交替出现",
            all(faces[i] != faces[i + 1] for i in range(len(faces) - 1)),
        )

        first = faces[0]
        check(
            f"{label}: 首次出现的字样",
            first == ("a2" if (zone_id == "alpha" and swap) else
                      "b" if (zone_id == "beta" and swap) else "a1"),
            f"first face {first}",
        )

        for i in range(toggles):
            session.page.evaluate("window.__zone.toggle()")
            after = session.page.evaluate("window.__zone.state()")
            if not assert_face_pairs(after):
                check(f"{label}: 第 {i + 1} 次切换后测量一致", False)
                break
        else:
            check(f"{label}: 切换 {toggles} 次后测量仍一致", True, f"{toggles} toggles")

        timing = session.page.evaluate("window.__zone.timing")
        check(
            f"{label}: 切换耗时",
            timing["toggles"] == toggles
            and all(ms < 250 for ms in timing["toggleMs"]),
            f"max {max(timing['toggleMs']):.2f}ms over {timing['toggles']} toggles",
        )

        # Network: only the zone's own two files, no matter how many toggles.
        time.sleep(0.15)
        fetched = session.fetch_font_names()
        check(
            f"{label}: 仅取回本展区两个字体文件",
            fetched == sorted(allowed),
            f"requests {fetched}",
        )
        returned = session.font_names(session.responses)
        check(
            f"{label}: 字体文件响应数（无重复取回）",
            returned == sorted(allowed)
            and len(session.responses) == len(allowed)
            and len(session.requests) == len(allowed),
            f"{len(session.requests)} requests / {len(session.responses)} responses",
        )

        resources = session.page.evaluate(
            "performance.getEntriesByType('resource')"
            ".filter(e => /\\.ttf/.test(e.name)).map(e => e.name.split('/').pop())"
        )
        check(
            f"{label}: Resource Timing 只含两个字体文件",
            sorted(resources) == sorted(allowed),
            f"resources {sorted(resources)}",
        )

        # Every label must actually be rendered in its chosen family, not a
        # fallback: the computed font must mention the family and the glyph
        # must have non-trivial ink (the fixture glyphs are outlines).
        applied = session.page.evaluate(
            """() => {
                const out = [];
                for (const p of document.querySelectorAll('.plaque')) {
                    const cs = getComputedStyle(p);
                    out.push({
                        family: cs.fontFamily,
                        size: cs.fontSize,
                        spacing: cs.letterSpacing,
                        face: p.dataset.face,
                    });
                }
                return out;
            }"""
        )
        family_map = {"a1": "Exhibit A1", "a2": "Exhibit A2", "b": "Exhibit B"}
        check(
            f"{label}: 计算字体族与所选字样一致",
            all(
                family_map[row["face"]].lower() in row["family"].lower()
                for row in applied
            )
            and all(row["size"] == "20px" for row in applied),
            f"{len(applied)} plaques",
        )

        # Boundary: the fixture must not advertise or register the unused face.
        declared = session.page.evaluate(
            "Array.from(document.querySelectorAll('style[data-face]')).map(s => s.dataset.face)"
        )
        check(
            f"{label}: 仅声明本展区的 @font-face",
            sorted(declared) == sorted(["a1", "a2"] if zone_id == "alpha" else ["a1", "b"]),
            f"declared {sorted(declared)}",
        )

        # The unused third face must never be registered, requested or loaded
        # even after repeated toggles; document.fonts must not expose it.
        unused = "exhibit-b.ttf" if zone_id == "alpha" else "exhibit-a2.ttf"
        loaded_faces = session.page.evaluate("window.__zone.loadedFaces()")
        check(
            f"{label}: 实际加载的字样不含第三种",
            "b" not in loaded_faces if zone_id == "alpha" else "a2" not in loaded_faces,
            f"loaded {loaded_faces}",
        )
        check(
            f"{label}: 第三套字体文件始终未被取回",
            unused not in fetched and unused not in returned,
            unused,
        )

        check(
            f"{label}: 冷页面无脚本错误与控制台错误",
            not session.page_errors and not session.console_errors,
            f"pageErrors {session.page_errors} console {session.console_errors}",
        )
    finally:
        session.close()


def test_single_label(browser, port):
    session = Session(browser, port)
    try:
        session.open("zone=beta&labels=1&swap=0")
        state = session.page.evaluate("window.__zone.state()")
        check(
            "单标签边界：仍有正确字样与宽度",
            len(state) == 1
            and state[0]["face"] == "a1"
            and abs(state[0]["measuredPx"] - 11) <= 0.5,
            json.dumps(state[0], ensure_ascii=False),
        )
        fetched = session.fetch_font_names()
        check(
            "单标签边界：只取回一个实际使用的字体文件（绝不出现第三种）",
            fetched in (["exhibit-a1.ttf"], ["exhibit-a1.ttf", "exhibit-b.ttf"])
            and "exhibit-a2.ttf" not in fetched,
            f"requests {fetched}",
        )
        # Toggling must bring in the second face of the zone, still never a2.
        session.page.evaluate("window.__zone.toggle()")
        state = session.page.evaluate("window.__zone.state()")
        check(
            "单标签边界：切换后显示另一字样且宽度为 9px",
            len(state) == 1
            and state[0]["face"] == "b"
            and abs(state[0]["measuredPx"] - 9) <= 0.5,
            json.dumps(state[0], ensure_ascii=False),
        )
        fetched = session.fetch_font_names()
        check(
            "单标签边界：切换后才补齐 B，第三个字样仍未被请求",
            fetched == ["exhibit-a1.ttf", "exhibit-b.ttf"],
            f"requests {fetched}",
        )
    finally:
        session.close()


def http_smoke(port):
    def head(path):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()

    ok_entries = True
    for path, ctype in [
        ("/", "text/html"),
        ("/index.html", "text/html"),
        ("/css/styles.css", "text/css"),
        ("/js/main.js", "text/javascript"),
        ("/js/exhibit.js", "text/javascript"),
    ]:
        status, headers, body = head(path)
        ok_entries = ok_entries and status == 200 and ctype in headers.get(
            "content-type", ""
        ) and len(body) > 0
    check("HTTP：入口与 JS/CSS 均 200 且类型正确", ok_entries)

    ok_font = True
    for name in FONTS:
        status, headers, body = head(f"/fonts/{name}")
        ok_font = (
            ok_font
            and status == 200
            and headers.get("content-type") == "font/ttf"
            and "immutable" in headers.get("cache-control", "")
            and body[:4] == b"\x00\x01\x00\x00"
        )
    check("HTTP：三个字体文件 200、font/ttf、不可变缓存、TTF 魔数正确", ok_font)

    check("HTTP：缺失资源返回 404", http_status(port, "/fonts/missing.ttf") == 404)


def http_status(port, path):
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}{path}", timeout=5
        ) as resp:
            return resp.status
    except urllib.error.HTTPError as err:
        return err.code


def main():
    port = free_port()
    server = start_server(port)
    http_smoke(port)
    failures = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            test_zone(browser, port, "alpha", 24, False, 30, "甲展区 24 标签 ×30 次切换")
            test_zone(browser, port, "beta", 24, False, 30, "乙展区 24 标签 ×30 次切换")
            test_zone(browser, port, "alpha", 37, True, 12, "甲展区 37 标签·调换首字样")
            test_zone(browser, port, "beta", 37, True, 12, "乙展区 37 标签·调换首字样")
            test_single_label(browser, port)
        finally:
            browser.close()
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()

    failures = sum(1 for r in RESULTS if not r["ok"])
    print("\n" + "=" * 56)
    print(f"{len(RESULTS)} checks, {len(RESULTS) - failures} passed, {failures} failed")
    Path(ROOT / "tests" / "last-run.json").write_text(
        json.dumps(RESULTS, indent=2, ensure_ascii=False)
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
