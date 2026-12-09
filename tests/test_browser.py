#!/usr/bin/env python3
"""真实浏览器端到端测试（本机 headless Chrome + CDP，纯 localhost）。

核验题面的关键用户可见行为：
1. head 阶段（尾块尚未放行）页面已真实绘制出可读标题，而非白屏：
   - paint 时序：first-paint / first-contentful-paint 早于 tailArrivedAt；
   - 标题元素有非零布局尺寸、文本正确；
   - 该时刻不存在终稿与终止标记节点；
   - 截图落盘留存人工证据。
2. 尾块到达后，同一场次的完整终稿与终止标记出现，标题仍在原位置（边界坐标不变）。
3. 多场次与中文字符（含 4 字节生僻字、emoji、HTML 特殊字符）原样呈现。
4. 连续打开 5 次，每次首绘都先于尾块：因等待整份响应而错过首绘的次数为 0。
5. 服务端等待回执的实际时长不超过 400ms 上限。
"""

from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import server  # noqa: E402
from cdp_client import Chrome  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(exist_ok=True)

BASE = ""  # main() 中赋值
CHROME: Chrome | None = None


def perf_url(perf_id: str) -> str:
    return f"{BASE}/performance/{perf_id}"


def title_rect() -> dict:
    expr = """(function () {
      var el = document.getElementById('perf-title');
      var r = el.getBoundingClientRect();
      return {top: r.top, left: r.left, width: r.width, height: r.height,
              text: el.textContent};
    })()"""
    return CHROME.eval(expr)  # type: ignore[union-attr]


class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        global CHROME
        CHROME = Chrome()
        CHROME.start()

    @classmethod
    def tearDownClass(cls) -> None:
        if CHROME:
            CHROME.close()

    # ---- 核心：尾块放行前已经真实首绘，页面有可读内容 -------------------
    def test_01_title_paints_before_tail_released(self) -> None:
        # 阻断 ack：服务端将在 400ms 窗口内持续按住尾块，
        # 从而得到一个稳定、可重复取证的“标题已绘制而终稿未放行”状态。
        CHROME.send("Network.enable")
        CHROME.send("Network.setBlockedURLs", {"urls": ["*/ack/*"]})
        try:
            CHROME.navigate(perf_url("night-mulberry"))
            # 等待 head 脚本运行且标题已布局（此时 ack 被阻断，不会真正发出）
            CHROME.wait_for(
                "(window.__perfMetrics && window.__perfMetrics.headParsedAt !== null) ? true : false",
                timeout=10,
            )
            # 等待浏览器实际提交 first-contentful-paint（题目所说“真正完成一次屏幕绘制”）
            CHROME.wait_for(
                "(window.__perfMetrics && window.__perfMetrics.firstContentfulPaintAt !== null) ? true : false",
                timeout=10,
            )
            # 留足观测窗口：远小于 400ms 服务端等待上限，确认尾块确实仍被按住
            time.sleep(0.15)
            metrics = CHROME.metrics()
            self.assertIsNone(metrics["tailArrivedAt"], "截图取证时尾块不应已经到达")
            self.assertIsNotNone(metrics["firstPaintAt"])
            self.assertIsNotNone(metrics["firstContentfulPaintAt"])
            self.assertLess(metrics["firstPaintAt"], 1000,
                            "首绘应在 head 解析后很快发生，而不是等整份响应")
            self.assertLess(metrics["firstContentfulPaintAt"], 1000)

            rect = title_rect()
            self.assertEqual(rect["text"], "夜场·桑中语")
            self.assertGreater(rect["width"], 0)
            self.assertGreater(rect["height"], 0)

            # 终稿/终止标记节点尚不存在
            self.assertFalse(CHROME.eval("!!document.getElementById('final-draft')"))
            self.assertFalse(CHROME.eval("!!document.getElementById('end-mark')"))
            # 状态提示可读
            self.assertIn("终稿尚未放行", CHROME.eval(
                "document.getElementById('tail-status').textContent"))

            shot = CHROME.screenshot(ARTIFACTS / "01-head-painted-before-tail.png")
            self.assertTrue(shot.is_file() and shot.stat().st_size > 0)
        finally:
            # 解除阻断并立即手动补发回执，让该流正常走完，避免空等 800ms 兜底
            CHROME.send("Network.setBlockedURLs", {"urls": []})
        CHROME.eval(
            "fetch('/ack/' + encodeURIComponent(window.__perfMetrics.perfId), {"
            "method:'POST', headers:{'Content-Type':'application/json'},"
            "body: JSON.stringify({token: window.__perfMetrics.token, at: performance.now()})})",
            await_promise=True,
        )
        CHROME.wait_for("!!document.getElementById('end-mark')", timeout=10)
        # 首绘严格早于尾块到达这一核心断言在完整流上再确认一次
        metrics = CHROME.metrics()
        self.assertIsNotNone(metrics["tailArrivedAt"])
        self.assertLess(metrics["firstContentfulPaintAt"], metrics["tailArrivedAt"])

    # ---- 尾块到达：终稿与终止标记就位，标题留在原位置 -------------------
    def test_02_tail_renders_final_in_place(self) -> None:
        # 先阻断 ack，稳定停在 head 阶段，再取样标题位置；随后放行并补发回执。
        CHROME.send("Network.enable")
        CHROME.send("Network.setBlockedURLs", {"urls": ["*/ack/*"]})
        try:
            CHROME.navigate(perf_url("night-mulberry"))
            CHROME.wait_for(
                "(window.__perfMetrics && window.__perfMetrics.firstContentfulPaintAt !== null) ? true : false"
            )
            self.assertIsNone(CHROME.metrics()["tailArrivedAt"])
            before = title_rect()
        finally:
            CHROME.send("Network.setBlockedURLs", {"urls": []})
        CHROME.eval(
            "fetch('/ack/' + encodeURIComponent(window.__perfMetrics.perfId), {"
            "method:'POST', headers:{'Content-Type':'application/json'},"
            "body: JSON.stringify({token: window.__perfMetrics.token, at: performance.now()})})",
            await_promise=True,
        )
        CHROME.wait_for(
            "(window.__perfMetrics && window.__perfMetrics.tailArrivedAt !== null) ? true : false",
            timeout=10,
        )
        # 等终止分块后脚本执行完
        CHROME.wait_for("!!document.getElementById('end-mark')", timeout=10)
        after = title_rect()

        self.assertEqual(before["text"], after["text"])
        self.assertAlmostEqual(before["top"], after["top"], places=6,
                               msg="终稿插入后标题不得移位")
        self.assertAlmostEqual(before["left"], after["left"], places=6)
        self.assertEqual(before["width"], after["width"])
        self.assertEqual(before["height"], after["height"])

        final_text = CHROME.eval("document.getElementById('final-draft').textContent")
        self.assertIn("期我乎桑中，要我乎上宫", final_text)
        self.assertIn("谢幕", final_text)
        self.assertEqual(
            CHROME.eval("document.getElementById('end-mark').textContent"),
            "—— 本场次响应终止标记 ——",
        )
        self.assertEqual(
            CHROME.eval("document.getElementById('tail-status').dataset.state"),
            "ready",
        )
        metrics = CHROME.metrics()
        self.assertLess(metrics["firstContentfulPaintAt"], metrics["tailArrivedAt"],
                        "首绘必须严格早于尾块到达")
        CHROME.screenshot(ARTIFACTS / "02-final-in-place.png")

    # ---- 服务端等待不超过 400ms，且本场景由 ack 提前放行 ----------------
    def test_03_server_wait_within_400ms(self) -> None:
        CHROME.navigate(perf_url("matinee-lantern"))
        CHROME.wait_for(
            "(window.__perfMetrics && window.__perfMetrics.tailArrivedAt !== null) ? true : false",
            timeout=10,
        )
        CHROME.wait_for("!!document.getElementById('end-mark')")
        # 拉取服务端时序日志，找到该流的 wait-end 记录
        log = json.loads(_http_get(f"{BASE}/server-log"))["events"]
        waits = [e for e in log if e["kind"] == "wait-end" and e["perfId"] == "matinee-lantern"]
        self.assertTrue(waits)
        latest = waits[-1]
        self.assertLessEqual(latest["waitedMs"], 400 + 50,
                             "服务端回执等待不得超过 400ms（含调度抖动余量）")
        self.assertTrue(latest["acked"], "浏览器回执应在超时前到达并放行尾块")

    # ---- 多场次互不串内容，标题各自正确 ---------------------------------
    def test_04_multiple_sessions_distinct(self) -> None:
        for perf_id, expected_title in [
            ("night-mulberry", "夜场·桑中语"),
            ("matinee-lantern", "午后场·灯火阑珊处"),
        ]:
            CHROME.navigate(perf_url(perf_id))
            CHROME.wait_for("!!document.getElementById('end-mark')", timeout=10)
            self.assertEqual(CHROME.eval("document.title"), expected_title)
            self.assertEqual(title_rect()["text"], expected_title)
            self.assertTrue(CHROME.eval(
                "document.getElementById('final-draft').textContent.length > 20"))

    # ---- 中文/生僻字/emoji/HTML 特殊字符原样呈现且不被执行 --------------
    def test_05_unicode_and_escaped_script(self) -> None:
        CHROME.navigate(perf_url("gala-unicode"))
        CHROME.wait_for("!!document.getElementById('end-mark')", timeout=10)
        self.assertEqual(
            CHROME.eval("document.getElementById('perf-title').textContent"),
            "压轴场·万象团圆（字符核验专场）",
        )
        final_text = CHROME.eval("document.getElementById('final-draft').textContent")
        self.assertIn("𠮷（jí）、𩽾（ān）、🎉🎭", final_text)
        self.assertIn("<script> 必须以文本显示", final_text)
        # 若被当作真实标签执行，文档中会出现 SCRIPT 元素；这里必须没有
        self.assertFalse(CHROME.eval(
            "Array.from(document.scripts).some(function(s){return s.textContent.indexOf('必须以文本显示')>=0;})"))
        self.assertIn("中文标点（，。！？；：）", final_text)

    # ---- 连续打开 5 次：错过首绘次数为 0 --------------------------------
    def test_06_repeated_opens_zero_first_paint_misses(self) -> None:
        misses = 0
        rounds = 5
        details = []
        for i in range(rounds):
            CHROME.navigate(perf_url("night-mulberry"))
            CHROME.wait_for(
                "(window.__perfMetrics && window.__perfMetrics.firstContentfulPaintAt !== null) ? true : false",
                timeout=10,
            )
            m = CHROME.metrics()
            CHROME.wait_for(
                "(window.__perfMetrics && window.__perfMetrics.tailArrivedAt !== null) ? true : false",
                timeout=10,
            )
            m = CHROME.metrics()
            ok = (m["firstContentfulPaintAt"] is not None
                  and m["tailArrivedAt"] is not None
                  and m["firstContentfulPaintAt"] < m["tailArrivedAt"])
            details.append({"round": i + 1, "metrics": m, "paintedBeforeTail": ok})
            if not ok:
                misses += 1
        (ARTIFACTS / "repeated-open-metrics.json").write_text(
            json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8")
        self.assertEqual(misses, 0,
                         f"{rounds} 次打开中 {misses} 次首绘晚于尾块，详情见 artifacts/repeated-open-metrics.json")

    # ---- 无回执的边界：400ms 后仍能拿到完整终稿（页面不卡死） -----------
    def test_07_timeout_path_completes(self) -> None:
        # 用一个会拦截 /ack 的页面环境：直接导航后立刻断点禁用 fetch 不易，
        # 这里改为协议层验证过的超时路径在浏览器中同样可完成——
        # 普通导航会正常 ack，因此用 CDP 拦截 ack 请求并中止，强制走 400ms 超时。
        CHROME.send("Network.enable")
        CHROME.send("Network.setBlockedURLs", {"urls": ["*/ack/*"]})
        try:
            t0 = time.monotonic()
            CHROME.navigate(perf_url("matinee-lantern"))
            CHROME.wait_for("!!document.getElementById('end-mark')", timeout=15)
            elapsed = time.monotonic() - t0
            self.assertGreaterEqual(elapsed, 0.35, "无回执时应在约 400ms 后才完成")
            self.assertIn("雨声", CHROME.eval(
                "document.getElementById('final-draft').textContent"))
        finally:
            CHROME.send("Network.setBlockedURLs", {"urls": []})


def _http_get(url: str) -> bytes:
    import urllib.request
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.read()


if __name__ == "__main__":
    import threading

    srv = server.make_server("127.0.0.1", 0)
    BASE = f"http://127.0.0.1:{srv.server_address[1]}"  # noqa: N806
    globals()["BASE"] = BASE
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"测试服务: {BASE}")
    try:
        unittest.main(verbosity=2, exit=False)
    finally:
        srv.shutdown()
