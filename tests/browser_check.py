#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实浏览器核验（Python Playwright，复用本机已安装的 playwright 与缓存 Chromium）。
- 自行在 127.0.0.1 上启动零依赖静态服务（服务仓库根）
- 原型层注入绘制探针，独立核验“换原点 -> #output-canvas 仅 1 次 putImageData”
- 直接 getImageData 复核公开样例
- 打开 tests/verify.html 读取完整断言套件结果
不联网、不安装任何东西；缺少 playwright/浏览器时退出码 2（skip）。
"""
import json
import os
import sys
import time
import glob
import threading
import functools
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PORT = int(os.environ.get("BROWSER_PORT", "8142"))

SPY_INIT = r"""
(() => {
  const methods = ['putImageData','drawImage','fillRect','strokeRect','fillText','strokeText'];
  const entries = [];
  const counts = {};
  for (const m of methods) {
    const proto = CanvasRenderingContext2D.prototype;
    const orig = proto[m];
    proto[m] = function (...args) {
      counts[m] = (counts[m] || 0) + 1;
      entries.push({ method: m, canvasId: this.canvas ? (this.canvas.id || '') : '', at: performance.now() });
      return orig.apply(this, args);
    };
  }
  window.__paintSpy = {
    counts,
    mark: () => entries.length,
    since: (n) => entries.slice(n),
    all: () => entries.slice()
  };
})();
"""


class QuietHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass  # 安静；核验输出由脚本统一打印


def start_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), QuietHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, "http://127.0.0.1:%d/" % PORT


def find_cached_chromium():
    home = os.path.expanduser("~")
    patterns = [
        os.path.join(home, "Library/Caches/ms-playwright/chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),
        os.path.join(home, ".cache/ms-playwright/chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),
        os.path.join(home, "Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-mac/headless_shell"),
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return None


def main():
    failures = []
    console_errors = []
    httpd, base = start_server()
    print("[server] %s (root: %s)" % (base, ROOT), flush=True)

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        print("[skip] Python Playwright 不可用：%s" % e, flush=True)
        httpd.shutdown()
        return 2

    launch_attempts = [
        {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]},
        {"headless": True, "channel": "chrome", "args": ["--no-sandbox", "--disable-dev-shm-usage"]},
    ]
    cached = find_cached_chromium()
    if cached:
        launch_attempts.append({"headless": True, "executable_path": cached,
                                "args": ["--no-sandbox", "--disable-dev-shm-usage"]})

    browser = None
    launch_errors = []
    with sync_playwright() as p:
        for kw in launch_attempts:
            try:
                print("[launch] 尝试 %s" % {k: (v if k != "executable_path" else os.path.basename(os.path.dirname(os.path.dirname(v)))) for k, v in kw.items() if k != "args"}, flush=True)
                browser = p.chromium.launch(**kw)
                break
            except Exception as e:  # noqa: BLE001
                launch_errors.append(str(e).splitlines()[0])
        if browser is None:
            print("[skip] Chromium 启动失败：\n  " + "\n  ".join(launch_errors), flush=True)
            httpd.shutdown()
            return 2

        report = {}
        context = browser.new_context()
        context.add_init_script(SPY_INIT)

        # ---------- A. 入口页直接核验 ----------
        page = context.new_page()
        page.on("console", lambda msg: console_errors.append("console.error: " + msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: console_errors.append("pageerror: " + str(err)))

        page.goto(base + "index.html", wait_until="load")
        page.wait_for_function("() => window.TileRoller && window.TileRoller.ready", timeout=15000)
        page.evaluate("() => window.TileRoller.ready")

        sample = page.evaluate(
            """() => {
              const c = document.getElementById('output-canvas');
              const ctx = c.getContext('2d');
              const d = ctx.getImageData(0, 0, c.width, 1).data;
              return { width: c.width, height: c.height,
                       first3Reds: [d[0], d[4], d[8]],
                       alphaOk: [3,7,11].every(i => d[i] === 255) };
            }"""
        )
        print("[A] 默认样例画布读回: %s" % json.dumps(sample, ensure_ascii=False), flush=True)
        if sample["first3Reds"] != [160, 100, 130]:
            failures.append("样例首三红度不符: %s" % sample["first3Reds"])
        if not sample["alphaOk"]:
            failures.append("样例行 Alpha 非全 255")

        mark = page.evaluate("() => window.__paintSpy.mark()")
        page.evaluate("() => window.TileRoller.setOrigin(-2, 1)")
        calls = page.evaluate("(m) => window.__paintSpy.since(m)", mark)
        output_calls = [c for c in calls if c.get("canvasId") == "output-canvas"]
        print("[A] 一次换原点后输出画布绘制调用: %s" % json.dumps(output_calls), flush=True)
        if len(output_calls) != 1 or output_calls[0].get("method") != "putImageData":
            failures.append("输出画布绘制预算违反: %s" % json.dumps(output_calls))

        budget = page.evaluate("() => window.TileRoller.getDrawBudget()")
        print("[A] 应用内绘制预算: %s" % json.dumps(budget, ensure_ascii=False), flush=True)
        if budget.get("lastOriginChangeCalls") != 1:
            failures.append("应用内绘制计数异常: %s" % budget)

        event_check = page.evaluate(
            """() => {
              const input = document.getElementById('origin-x');
              input.value = '4';
              input.dispatchEvent(new Event('input', { bubbles: true }));
              const c = document.getElementById('output-canvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, 1).data;
              return { ox: window.TileRoller.getState().ox, reds: [d[0], d[4], d[8]] };
            }"""
        )
        print("[A] 输入事件 ox=4（与 -2 同相位）: %s" % json.dumps(event_check, ensure_ascii=False), flush=True)
        if event_check.get("ox") != 4 or event_check.get("reds") != [160, 100, 130]:
            failures.append("真实输入事件路径核验失败: %s" % event_check)

        perf = page.evaluate("() => window.TileRoller.benchmark(200)")
        print("[A] 画布提交+读回性能 200 次: %s" % json.dumps(perf, ensure_ascii=False), flush=True)
        if perf.get("avgMs", 999) > 5:
            failures.append("画布性能异常 avgMs=%s" % perf.get("avgMs"))

        # ---------- 视觉留证（真实截图，供人工/Read 核验布局与相位） ----------
        artifacts = os.path.join(HERE, "artifacts")
        os.makedirs(artifacts, exist_ok=True)
        page.evaluate("() => window.TileRoller.resetSample()")
        page.wait_for_timeout(200)
        full_shot = os.path.join(artifacts, "index-sample-full.png")
        page.screenshot(path=full_shot, full_page=True)
        print("[shot] %s" % full_shot, flush=True)

        page.evaluate("() => { window.TileRoller.resetSample(); window.TileRoller.setZoom(16); }")
        page.wait_for_timeout(150)
        stage_shot = os.path.join(artifacts, "stage-sample-zoom16.png")
        page.locator("#output-wrap").screenshot(path=stage_shot)
        print("[shot] %s" % stage_shot, flush=True)

        page.close()

        # ---------- B. verify.html 完整套件 ----------
        test_page = context.new_page()
        test_page.on("console", lambda msg: console_errors.append("verify console.error: " + msg.text) if msg.type == "error" else None)
        test_page.on("pageerror", lambda err: console_errors.append("verify pageerror: " + str(err)))
        test_page.goto(base + "tests/verify.html", wait_until="load")

        result = None
        for _ in range(240):  # 最多约 48s
            result = test_page.evaluate("() => window.__VERIFY_RESULT__ || null")
            if result:
                break
            time.sleep(0.2)
        if not result:
            failures.append("verify.html 套件超时未产出 __VERIFY_RESULT__")
        else:
            print("[B] verify.html 套件：%s passed / %s failed / %s total"
                  % (result.get("passed"), result.get("failed"), result.get("total")), flush=True)
            for r in result.get("results", []):
                if not r.get("ok"):
                    print("    ✗ %s\n      %s" % (r.get("name"), (r.get("detail") or "").split("\n")[:4] and "\n      ".join((r.get("detail") or "").split("\n")[:4])), flush=True)
            if result.get("failed", 0) > 0:
                failures.append("verify.html 有 %s 条断言失败" % result.get("failed"))
        try:
            verify_shot = os.path.join(HERE, "artifacts", "verify-suite.png")
            test_page.screenshot(path=verify_shot, full_page=True)
            print("[shot] %s" % verify_shot, flush=True)
        except Exception as shot_err:  # noqa: BLE001
            print("[shot] verify 截图失败: %s" % shot_err, flush=True)
        test_page.close()

        if console_errors:
            print("[console] 浏览器错误/页面异常:\n  " + "\n  ".join(console_errors), flush=True)
            failures.append("浏览器控制台存在错误（%d 条）" % len(console_errors))

        report = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "base": base,
            "launchErrors": launch_errors,
            "sample": sample,
            "outputCallsAfterOriginChange": output_calls,
            "budget": budget,
            "eventCheck": event_check,
            "perf": perf,
            "verify": None if not result else {
                "passed": result.get("passed"), "failed": result.get("failed"),
                "total": result.get("total"), "results": result.get("results")
            },
            "consoleErrors": console_errors,
            "failures": failures,
        }
        with open(os.path.join(HERE, "browser-check-result-py.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("[report] 已写入 tests/browser-check-result-py.json", flush=True)

        context.close()
        browser.close()

    httpd.shutdown()

    if failures:
        print("\n结果：FAIL\n- " + "\n- ".join(failures), flush=True)
        return 1
    print("\n结果：PASS（样例像素、单次绘制预算、真实事件路径、verify.html 全套件、控制台均通过）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
