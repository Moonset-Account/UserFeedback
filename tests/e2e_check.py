#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实浏览器端到端核验（仅 Python 标准库 + 本机 Chrome/Chromium，无需联网安装任何依赖）。

运行：
    python3 tests/e2e_check.py
    CHROME_BIN=/path/to/Chrome python3 tests/e2e_check.py   # 可选：指定浏览器

它会自动：
  1. 校验 64 个合成 SVG 资产契约（32 产品 × 96/384 宽，XML 合法、根宽度正确）；
  2. 启动 tools/serve.py（127.0.0.1 随机端口，请求写 var/e2e-requests.jsonl）；
  3. 每个场景启动一个全新 headless Chrome（独立 user-data-dir、空缓存），
     通过原生 CDP WebSocket 真实加载页面、真实鼠标点击、等待图片 decode、
     用 canvas 读取解码像素 CRC 与特征色；
  4. 用服务器日志 + CDP Network 事件双路径统计图片传输次数；
  5. 输出逐项 PASS/FAIL 与 var/e2e-report.json，全部通过退出码 0，否则 1。

所有输入均为仓库内合成资产，所有访问均在 127.0.0.1，不访问任何外部目标。
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
VAR = ROOT / "var"
ASSET_DIR = ROOT / "assets" / "img"
E2E_LOG = VAR / "e2e-requests.jsonl"
REPORT_JSON = VAR / "e2e-report.json"

VIEWED_FOUR = [1, 7, 15, 32]  # 题面：读者实际查看的四件（首件/靠前/居中/末件）

# 所有本机 HTTP 探测/CDP 端点都绕过环境代理，避免代理变量影响 localhost 核验
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ---------------------------------------------------------------- 基础工具

def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_chrome() -> str | None:
    candidates = [
        os.environ.get("CHROME_BIN"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome",
    ]
    for c in candidates:
        if not c:
            continue
        if os.path.sep in c:
            if Path(c).exists() and os.access(c, os.X_OK):
                return c
        else:
            found = shutil.which(c)
            if found:
                return found
    return None


def http_get_json(url: str, timeout: float = 2.0):
    with NO_PROXY_OPENER.open(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_http_ok(url: str, proc: subprocess.Popen, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("静态服务器进程已退出，见 var/server-e2e.stderr.log")
        try:
            with NO_PROXY_OPENER.open(url, timeout=2) as r:
                if r.status == 200:
                    return
        except Exception as exc:  # 服务器还没起来
            last = exc
            time.sleep(0.1)
    raise RuntimeError("等待静态服务器就绪超时: %s (%s)" % (url, last))


def read_log_window(path: Path, pos: int):
    """从字节偏移 pos 读取完整 JSONL 记录；不完整的尾行留到下次。"""
    if not path.exists():
        return [], pos
    with open(path, "rb") as f:
        f.seek(pos)
        data = f.read()
    consumed = data
    nl = data.rfind(b"\n")
    if nl >= 0:
        complete = data[:nl + 1]
        new_pos = pos + nl + 1
    else:
        complete = b""
        new_pos = pos
    records = []
    for line in complete.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if line:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return records, new_pos


def image_counter(records) -> Counter:
    c = Counter()
    statuses = {}
    for r in records:
        p = r.get("path", "")
        if p.startswith("/assets/img/") and p.endswith(".svg"):
            name = Path(p).name
            c[name] += 1
            statuses[name] = r.get("status")
    return c, statuses


# ---------------------------------------------------------------- 极简 CDP WebSocket 客户端

class WSClient:
    def __init__(self, ws_url: str):
        assert ws_url.startswith("ws://"), ws_url
        rest = ws_url[5:]
        hostport, path = rest.split("/", 1)
        host, port_s = hostport.split(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            "GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key)
        )
        self.sock.sendall(handshake.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket 握手时连接关闭")
            buf += chunk
        head, _, leftover = buf.partition(b"\r\n\r\n")
        first = head.split(b"\r\n", 1)[0]
        if b" 101 " not in first:
            raise RuntimeError("WebSocket 握手失败: %r" % first)
        self._rbuf = leftover
        self._next_id = 0
        self.events = []

    def _need(self, n: int) -> bytes:
        while len(self._rbuf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("WebSocket 连接已关闭")
            self._rbuf += chunk
        out = self._rbuf[:n]
        self._rbuf = self._rbuf[n:]
        return out

    def _recv_frame(self):
        b0, b1 = self._need(2)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._need(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._need(8))[0]
        mask = self._need(4) if masked else b""
        payload = self._need(length) if length else b""
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        if opcode == 0x9:  # ping -> pong
            self._send_frame(0xA, payload)
            return self._recv_frame()
        if opcode == 0x8:
            raise ConnectionError("WebSocket 收到 close 帧")
        return opcode, payload

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytes([0x80 | opcode])
        n = len(payload)
        mask = os.urandom(4)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + masked)

    def call(self, method: str, params=None, timeout: float = 20.0):
        self._next_id += 1
        mid = self._next_id
        msg = json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8")
        self._send_frame(1, msg)
        deadline = time.time() + timeout
        while time.time() < deadline:
            opcode, payload = self._recv_frame()
            if opcode != 1:
                continue
            data = json.loads(payload.decode("utf-8"))
            if data.get("id") == mid:
                if "error" in data:
                    raise RuntimeError("CDP %s 错误: %s" % (method, json.dumps(data["error"])[:400]))
                return data.get("result", {})
            if "method" in data:
                self.events.append(data)
        raise TimeoutError("CDP 调用超时: %s" % method)

    def wait_event(self, name: str, timeout: float = 20.0):
        deadline = time.time() + timeout
        while True:
            for ev in list(self.events):
                if ev.get("method") == name:
                    self.events.remove(ev)
                    return ev.get("params", {})
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TimeoutError("等待 CDP 事件超时: %s" % name)
            self.sock.settimeout(min(1.0, max(0.05, remaining)))
            try:
                opcode, payload = self._recv_frame()
            except socket.timeout:
                continue
            finally:
                self.sock.settimeout(10)
            if opcode == 1:
                data = json.loads(payload.decode("utf-8"))
                if "method" in data:
                    self.events.append(data)

    def evaluate(self, expression: str, await_promise: bool = False, timeout: float = 20.0):
        res = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "timeout": int(timeout * 1000),
        }, timeout=timeout + 5)
        if "exceptionDetails" in res:
            raise RuntimeError("页面 JS 异常: " + json.dumps(res["exceptionDetails"], ensure_ascii=False)[:600])
        return res.get("result", {}).get("value")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------- Chrome 会话

class Browser:
    def __init__(self, chrome_bin: str):
        self.chrome_bin = chrome_bin
        self.tmpdir = Path(tempfile.mkdtemp(prefix="fe-e2e-chrome-"))
        VAR.mkdir(exist_ok=True)
        self.chrome_log = open(VAR / "e2e-chrome.stderr.log", "ab")
        self.proc = None
        self.ws = None
        self.debug_port = None
        self._launch()

    def _launch(self):
        last_err = None
        for headless_flag in ("--headless=new", "--headless"):
            args = [
                self.chrome_bin,
                headless_flag,
                "--disable-gpu",
                "--no-sandbox",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-popup-blocking",
                "--disable-background-networking",
                "--no-proxy-server",
                "--remote-debugging-port=0",
                "--remote-allow-origins=*",
                "--user-data-dir=" + str(self.tmpdir),
                "--window-size=430,900",
                "about:blank",
            ]
            self.proc = subprocess.Popen(
                args, stdout=self.chrome_log, stderr=self.chrome_log,
                stdin=subprocess.DEVNULL,
            )
            try:
                self.debug_port = self._wait_devtools_port()
                http_get_json("http://127.0.0.1:%d/json/version" % self.debug_port, timeout=5)
                return
            except Exception as exc:
                last_err = exc
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
                except Exception:
                    pass
        raise RuntimeError("无法启动 Chrome 远程调试: %s" % last_err)

    def _wait_devtools_port(self, timeout: float = 20.0) -> int:
        f = self.tmpdir / "DevToolsActivePort"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("Chrome 进程提前退出，日志见 var/e2e-chrome.stderr.log")
            if f.exists():
                try:
                    first = f.read_text().splitlines()[0].strip()
                    if first.isdigit():
                        return int(first)
                except (IndexError, OSError):
                    pass
            time.sleep(0.1)
        raise TimeoutError("未发现 DevToolsActivePort")

    def connect_page(self, width: int = 430, height: int = 900, dsf: int = 1, mobile: bool = True):
        targets = []
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                targets = http_get_json("http://127.0.0.1:%d/json/list" % self.debug_port)
            except Exception:
                time.sleep(0.1)
                continue
            for t in targets:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    ws = WSClient(t["webSocketDebuggerUrl"])
                    ws.call("Page.enable")
                    ws.call("Runtime.enable")
                    ws.call("Network.enable")
                    ws.call("Emulation.setDeviceMetricsOverride", {
                        "width": width, "height": height,
                        "deviceScaleFactor": dsf, "mobile": mobile,
                    })
                    return Page(ws)
            time.sleep(0.1)
        raise RuntimeError("未找到可用的 page 目标")

    def close(self):
        if self.ws is not None:
            self.ws.close()
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        try:
            self.chrome_log.close()
        except Exception:
            pass
        shutil.rmtree(str(self.tmpdir), ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Page:
    def __init__(self, ws: WSClient):
        self.ws = ws

    def navigate(self, url: str):
        self.ws.call("Page.navigate", {"url": url})
        self.ws.wait_event("Page.loadEventFired", timeout=25)
        self.wait_current()

    def wait_current(self, timeout: float = 20.0):
        return self.ws.evaluate(
            "window.__APP__ ? window.__APP__.waitForCurrent() : Promise.resolve(false)",
            await_promise=True, timeout=timeout)

    def wait_all(self, timeout: float = 30.0):
        return self.ws.evaluate("window.__APP__.waitForAll()", await_promise=True, timeout=timeout)

    def state(self):
        return self.ws.evaluate(JS_STATE)

    def tap(self, selector: str):
        """滚动到元素可见后，用真实 CDP 鼠标事件点击。"""
        rect = self.ws.evaluate(
            "(()=>{const el=document.querySelector(%s);"
            "if(!el) return null;"
            "el.scrollIntoView({block:'center',inline:'center'});"
            "const r=el.getBoundingClientRect();"
            "return {x:r.left+r.width/2,y:r.top+r.height/2,disabled:!!el.disabled};})()"
            % json.dumps(selector))
        if not rect:
            raise RuntimeError("点击目标不存在: " + selector)
        if rect.get("disabled"):
            raise RuntimeError("点击目标处于 disabled: " + selector)
        x, y = rect["x"], rect["y"]
        self.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self.ws.call("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1})
        self.ws.call("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": 1})

    def drain_events(self, seconds: float = 0.5):
        """非阻塞地排空一小段时间内到达的 CDP 帧，把事件并入队列。"""
        self.ws.sock.settimeout(0.1)
        deadline = time.time() + seconds
        try:
            while time.time() < deadline:
                try:
                    opcode, payload = self.ws._recv_frame()
                except socket.timeout:
                    continue
                if opcode == 1:
                    data = json.loads(payload.decode("utf-8"))
                    if "method" in data:
                        self.ws.events.append(data)
        finally:
            self.ws.sock.settimeout(10)

    def cdp_image_urls(self):
        urls = []
        for ev in self.ws.events:
            if ev.get("method") != "Network.requestWillBeSent":
                continue
            p = ev.get("params", {})
            url = p.get("request", {}).get("url", "")
            path = urlparse(url).path
            # 严格只统计本应用的 64 契约资产，排除 favicon 等其它 Image 请求
            if path.startswith("/assets/img/") and path.endswith(".svg"):
                urls.append(url)
        return urls

    def page_errors(self):
        errs = []
        for ev in self.ws.events:
            if ev.get("method") == "Runtime.exceptionThrown":
                d = ev["params"].get("exceptionDetails", {})
                errs.append(json.dumps(d, ensure_ascii=False)[:300])
        return errs


JS_STATE = r"""
(() => {
  const a = window.__APP__;
  if (!a) return null;
  const s = a.getState();
  const info = a.currentInfo();
  const list = Array.from(document.querySelectorAll('#product-list .product-option'))
    .map(b => b.dataset.pid);
  return {
    state: s, info: info, listCount: list.length, listIds: list,
    specsText: document.getElementById('stat-specs').textContent,
    productsText: document.getElementById('stat-products').textContent,
    prevDisabled: document.getElementById('prev-btn').disabled,
    nextDisabled: document.getElementById('next-btn').disabled,
    scrollW: document.documentElement.scrollWidth,
    innerW: window.innerWidth,
    bodyScrollW: document.body.scrollWidth
  };
})()
"""

JS_SAMPLE_COLOR = r"""
(() => {
  const img = document.querySelector('#stage img');
  if (!img || !img.naturalWidth) return null;
  const cv = document.createElement('canvas');
  cv.width = img.naturalWidth; cv.height = img.naturalHeight;
  const ctx = cv.getContext('2d');
  ctx.drawImage(img, 0, 0);
  const x = Math.max(0, Math.min(cv.width - 1, Math.round(150 * cv.width / 384)));
  const y = Math.max(0, Math.min(cv.height - 1, Math.round(34 * cv.height / 288)));
  const d = ctx.getImageData(x, y, 1, 1).data;
  return { x: x, y: y, r: d[0], g: d[1], b: d[2], nw: img.naturalWidth, nh: img.naturalHeight };
})()
"""

JS_WAIT_IMAGES = r"""
new Promise((resolve) => {
  const start = Date.now();
  const tick = () => {
    const imgs = Array.from(document.images);
    const done = imgs.filter(i => i.complete && i.naturalWidth > 0).length;
    if ((imgs.length >= 64 && done === imgs.length) || Date.now() - start > 25000) {
      resolve({ total: imgs.length, done: done });
    } else {
      setTimeout(tick, 100);
    }
  };
  tick();
})
"""


# ---------------------------------------------------------------- 报告

class Report:
    def __init__(self):
        self.results = []
        self.summaries = {}

    def check(self, suite, name, cond, detail=""):
        rec = {"suite": suite, "name": name, "ok": bool(cond), "detail": str(detail)}
        self.results.append(rec)
        print(("  \033[32mPASS\033[0m " if cond else "  \033[31mFAIL\033[0m ") +
              "[%s] %s%s" % (suite, name, (" — " + detail) if (detail and not cond) else ""))
        return cond

    @property
    def failed(self):
        return [r for r in self.results if not r["ok"]]

    def section(self, title):
        print("\n=== %s ===" % title)


def hex_to_rgb(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def color_close(sample, hexcolor, tol=6):
    if not sample:
        return False
    r, g, b = hex_to_rgb(hexcolor)
    return all(abs(sample[k] - v) <= tol for k, v in (("r", r), ("g", g), ("b", b)))


# ---------------------------------------------------------------- 场景

def check_asset_contract(rep: Report):
    rep.section("T-A 静态资产契约（64 个合成 SVG）")
    files = sorted(ASSET_DIR.glob("p*-w*.svg"))
    rep.check("T-A", "资产文件数量 = 64（32 产品 × 2 规格）", len(files) == 64,
              "实际 %d" % len(files))
    bad = []
    for pid in range(1, 33):
        for size, height in ((96, 72), (384, 288)):
            p = ASSET_DIR / ("p%02d-w%d.svg" % (pid, size))
            if not p.exists():
                bad.append("%s 缺失" % p.name)
                continue
            try:
                root = ET.fromstring(p.read_text(encoding="utf-8"))
                w = int(root.attrib.get("width", "0"))
                h = int(root.attrib.get("height", "0"))
                vb = root.attrib.get("viewBox", "")
                if w != size or h != height or vb != "0 0 384 288":
                    bad.append("%s 根尺寸 %sx%s viewBox=%s" % (p.name, w, h, vb))
            except Exception as exc:
                bad.append("%s XML 解析失败: %s" % (p.name, exc))
    rep.check("T-A", "每个 SVG 均为合法 XML 且根宽度为 96/384（高度 72/288）", not bad,
              "; ".join(bad[:8]))

    html = (ROOT / "index.html").read_text(encoding="utf-8")
    appjs = (ROOT / "assets" / "js" / "app.js").read_text(encoding="utf-8")
    rep.check("T-A", "入口 index.html 自身不含任何 <img>（图片全部按需注入）",
              "<img" not in html.lower())
    rep.check("T-A", "app.js 中 src 赋值只出现在 getShot 的唯一请求点",
              appjs.count("el.src = url") == 1 and "createElement('img')" in appjs)
    colors = re.findall(r"#([0-9a-fA-F]{6})", (ROOT / "assets" / "js" / "products.js").read_text("utf-8"))
    rep.check("T-A", "products.js 含 32 个产品配色（元数据 32 条）", len(set(colors)) == 32,
              "唯一配色 %d" % len(set(colors)))

    total_all = sum(p.stat().st_size for p in files)
    rep.summaries["asset_bytes_all_64"] = total_all
    print("  info: 64 个 SVG 合计 %d 字节（全量预加载的传输体量对照）" % total_all)


def run_t0_eager_negative(rep: Report, base: str, log_path: Path):
    rep.section("T0 负面对照：全量预加载夹具必须产生 64 次图片传输")
    chrome = find_chrome()
    if not chrome:
        rep.check("T0", "找到 Chrome/Chromium", False, "未找到浏览器")
        return
    pos = log_path.stat().st_size if log_path.exists() else 0
    with Browser(chrome) as b:
        page = b.connect_page(430, 900, 1)
        page.navigate(base + "/tests/fixtures/eager.html")
        waited = page.ws.evaluate(JS_WAIT_IMAGES, await_promise=True, timeout=30)
        page.drain_events()
        cdp_urls = page.cdp_image_urls()
        errors = page.page_errors()
    records, _ = read_log_window(log_path, pos)
    counter, statuses = image_counter(records)
    rep.check("T0", "夹具 64 张 <img> 全部由真实浏览器解码成功",
              waited and waited.get("total") == 64 and waited.get("done") == 64,
              json.dumps(waited, ensure_ascii=False))
    rep.check("T0", "服务器日志记录 64 个不同 SVG、各 1 次请求（能识别题面反模式）",
              sum(counter.values()) == 64 and len(counter) == 64 and all(v == 1 for v in counter.values()),
              "记录 %d 条 / 不同文件 %d" % (sum(counter.values()), len(counter)))
    rep.check("T0", "CDP Network 观测到 64 个图片请求", len(cdp_urls) == 64,
              "实际 %d" % len(cdp_urls))
    rep.check("T0", "夹具页面无未捕获 JS 异常", not errors, "; ".join(errors[:3]))
    rep.summaries["t0_eager"] = {"server_requests": sum(counter.values()),
                                 "distinct": len(counter), "cdp_requests": len(cdp_urls)}


def run_t2_core_four(rep: Report, base: str, log_path: Path):
    rep.section("T2 核心场景：只查看 p01/p07/p15/p32 四件，含缩放往返与重复打开")
    chrome = find_chrome()
    if not chrome:
        rep.check("T2", "找到 Chrome/Chromium", False, "未找到浏览器")
        return
    pos = log_path.stat().st_size if log_path.exists() else 0
    summary = {"actions": []}
    with Browser(chrome) as b:
        page = b.connect_page(430, 900, 1)
        page.navigate(base + "/index.html")

        st = page.state()
        rep.check("T2", "产品列表恰好 32 个可选按钮且顺序为 p01..p32",
                  st and st["listCount"] == 32 and st["listIds"] ==
                  ["p%02d" % i for i in range(1, 33)],
                  "count=%s" % (st and st["listCount"]))
        info = st["info"]
        rep.check("T2", "首张 p01 缩略态由真实浏览器解码为 96×72 并按 96px 宽显示",
                  info and info["pid"] == "p01" and info["size"] == 96
                  and info["naturalWidth"] == 96 and info["naturalHeight"] == 72
                  and info["complete"] and abs(info["rectWidth"] - 96) <= 1.5
                  and abs(info["rectHeight"] - 72) <= 1.5,
                  json.dumps(info, ensure_ascii=False))
        crc_p01_96_a = page.ws.evaluate("window.__APP__.crcCurrent()")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        expect_p01 = page.ws.evaluate("window.PRODUCTS.find(p=>p.id==='p01').color")
        rep.check("T2", "首张像素与 p01 主题色一致（canvas 实读）",
                  color_close(sample, expect_p01), "sample=%s expect=%s" % (sample, expect_p01))
        summary["crc_p01_w96_first"] = crc_p01_96_a

        # 放大 p01 -> 384
        page.tap("#zoom-toggle")
        page.wait_current()
        st = page.state()
        info = st["info"]
        crc_p01_384 = page.ws.evaluate("window.__APP__.crcCurrent()")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        rep.check("T2", "放大后切换为 p01-w384：解码 384×288、显示宽度 384",
                  info and info["size"] == 384 and info["naturalWidth"] == 384
                  and info["naturalHeight"] == 288 and abs(info["rectWidth"] - 384) <= 1.5
                  and abs(info["rectHeight"] - 288) <= 1.5 and st["state"]["mode"] == "large",
                  json.dumps(info, ensure_ascii=False))
        rep.check("T2", "放大态像素与 p01 主题色一致", color_close(sample, expect_p01),
                  "sample=%s" % sample)

        # 缩小回 96：像素必须与首次缩略完全一致
        page.tap("#zoom-toggle")
        page.wait_current()
        crc_p01_96_b = page.ws.evaluate("window.__APP__.crcCurrent()")
        info = page.state()["info"]
        rep.check("T2", "放大后再缩小：回到 96px 且解码像素指纹不变",
                  info["size"] == 96 and info["naturalWidth"] == 96 and crc_p01_96_b == crc_p01_96_a,
                  "before=%s after=%s" % (crc_p01_96_a, crc_p01_96_b))

        # 切换到 p07（列表真实点击）
        page.tap('[data-pid="p07"]')
        page.wait_current()
        info = page.state()["info"]
        crc_p07_96 = page.ws.evaluate("window.__APP__.crcCurrent()")
        expect_p07 = page.ws.evaluate("window.PRODUCTS.find(p=>p.id==='p07').color")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        rep.check("T2", "切换到 p07：缩略图真实解码 96px 且像素属于 p07",
                  info["pid"] == "p07" and info["naturalWidth"] == 96
                  and color_close(sample, expect_p07),
                  "info=%s sample=%s" % (info, sample))

        page.tap("#zoom-toggle")
        page.wait_current()
        info = page.state()["info"]
        crc_p07_384 = page.ws.evaluate("window.__APP__.crcCurrent()")
        rep.check("T2", "p07 放大：384px 解码显示",
                  info["pid"] == "p07" and info["naturalWidth"] == 384
                  and abs(info["rectWidth"] - 384) <= 1.5, json.dumps(info))
        page.tap("#zoom-toggle")
        page.wait_current()
        crc_p07_96_b = page.ws.evaluate("window.__APP__.crcCurrent()")
        rep.check("T2", "p07 缩放往返后 96px 像素保持", crc_p07_96_b == crc_p07_96,
                  "%s vs %s" % (crc_p07_96, crc_p07_96_b))

        # p15：只看缩略态
        page.tap('[data-pid="p15"]')
        page.wait_current()
        info = page.state()["info"]
        expect_p15 = page.ws.evaluate("window.PRODUCTS.find(p=>p.id==='p15').color")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        rep.check("T2", "切换到 p15（第 15 件）：96px 解码且配色正确",
                  info["pid"] == "p15" and info["naturalWidth"] == 96
                  and color_close(sample, expect_p15), "sample=%s" % sample)

        # p32：末件，完整缩放往返
        page.tap('[data-pid="p32"]')
        page.wait_current()
        crc_p32_96 = page.ws.evaluate("window.__APP__.crcCurrent()")
        page.tap("#zoom-toggle")
        page.wait_current()
        info = page.state()["info"]
        crc_p32_384 = page.ws.evaluate("window.__APP__.crcCurrent()")
        expect_p32 = page.ws.evaluate("window.PRODUCTS.find(p=>p.id==='p32').color")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        rep.check("T2", "末件 p32 放大：384px 解码显示且配色正确",
                  info["pid"] == "p32" and info["naturalWidth"] == 384
                  and abs(info["rectWidth"] - 384) <= 1.5 and color_close(sample, expect_p32),
                  "info=%s sample=%s" % (info, sample))
        page.tap("#zoom-toggle")
        page.wait_current()
        crc_p32_96_b = page.ws.evaluate("window.__APP__.crcCurrent()")
        rep.check("T2", "p32 放大后缩小：96px 像素指纹不变", crc_p32_96_b == crc_p32_96,
                  "%s vs %s" % (crc_p32_96, crc_p32_96_b))

        # 反复打开同一商品同一规格（多轮）
        for _ in range(2):
            page.tap('[data-pid="p01"]')
            page.wait_current()
            page.tap("#zoom-toggle")
            page.wait_current()
            page.tap("#zoom-toggle")
            page.wait_current()
            page.tap('[data-pid="p07"]')
            page.wait_current()
            page.tap('[data-pid="p15"]')
            page.wait_current()
            page.tap('[data-pid="p32"]')
            page.wait_current()
        page.tap('[data-pid="p01"]')
        page.wait_current()
        crc_p01_96_final = page.ws.evaluate("window.__APP__.crcCurrent()")
        st = page.state()
        rep.check("T2", "多轮重复打开后 p01 缩略像素仍与首次一致",
                  crc_p01_96_final == crc_p01_96_a,
                  "%s vs %s" % (crc_p01_96_final, crc_p01_96_a))
        rep.check("T2", "回到首张时上一款按钮在 p01 处禁用（边界）",
                  st["prevDisabled"] is True and st["nextDisabled"] is False)
        rep.check("T2", "页面统计：已请求规格 7/64、已查看产品 4/32",
                  st["specsText"] == "7" and st["productsText"] == "4",
                  "specs=%s products=%s" % (st["specsText"], st["productsText"]))
        app_state = st["state"]
        rep.check("T2", "应用层缓存键恰为 7 个 pid@size，查看集合恰为四件",
                  sorted(app_state["cacheKeys"]) ==
                  sorted(["p01@96", "p01@384", "p07@96", "p07@384", "p15@96",
                          "p32@96", "p32@384"])
                  and sorted(app_state["viewed"]) == ["p01", "p07", "p15", "p32"],
                  json.dumps(app_state, ensure_ascii=False))
        page.drain_events()
        cdp_urls = page.cdp_image_urls()
        errors = page.page_errors()
        summary["cdp_image_urls"] = cdp_urls
        summary["crc"] = {"p01_w96": crc_p01_96_a, "p01_w384": crc_p01_384,
                          "p07_w96": crc_p07_96, "p07_w384": crc_p07_384,
                          "p32_w96": crc_p32_96, "p32_w384": crc_p32_384}

    records, _ = read_log_window(log_path, pos)
    counter, statuses = image_counter(records)
    expected = Counter({
        "p01-w96.svg": 1, "p01-w384.svg": 1,
        "p07-w96.svg": 1, "p07-w384.svg": 1, "p15-w96.svg": 1,
        "p32-w96.svg": 1, "p32-w384.svg": 1,
    })
    rep.check("T2", "服务器日志：仅 7 个图片文件、每个恰好 1 次传输",
              counter == expected,
              "实际=%s" % dict(counter))
    rep.check("T2", "7 个图片请求全部 HTTP 200",
              all(statuses.get(n) == 200 for n in expected), json.dumps(statuses))
    requested_pids = set()
    for name in counter:
        m = re.match(r"p(\d{2})-w(96|384)\.svg$", name)
        if m:
            requested_pids.add(int(m.group(1)))
    unviewed = [i for i in range(1, 33) if i not in VIEWED_FOUR]
    leaked = ["p%02d" % i for i in unviewed if i in requested_pids]
    rep.check("T2", "其余 28 件未查看产品的图片传输次数为 0（题面核心回归）",
              len(unviewed) == 28 and not leaked,
              "未查看=%d 件；发生传输的未查看产品=%s" % (len(unviewed), leaked))
    cdp_paths = sorted({urlparse(u).path for u in cdp_urls})
    expected_paths = sorted("/assets/img/" + n for n in expected)
    rep.check("T2", "CDP Network 图片请求集合与服务器日志一致（7 条）",
              cdp_paths == expected_paths, "CDP=%s" % cdp_paths)
    rep.check("T2", "T2 页面无未捕获 JS 异常", not errors, "; ".join(errors[:3]))

    bytes_on_disk = sum((ASSET_DIR / n).stat().st_size for n in expected)
    summary["server_counter"] = dict(counter)
    summary["image_bytes_for_four_products_flow"] = bytes_on_disk
    summary["image_bytes_all_64"] = rep.summaries.get("asset_bytes_all_64")
    rep.summaries["t2_core"] = summary
    print("  info: 四件流程实际图片文件体量 %d 字节；若全量预加载 64 张为 %d 字节"
          % (bytes_on_disk, rep.summaries.get("asset_bytes_all_64", 0)))


def run_t3_boundary(rep: Report, base: str, log_path: Path):
    rep.section("T3 边界与竞态：320px 窄屏 / DPR2 / 快速连切 / 重复打开 / 端点禁用 / 无外部请求")
    chrome = find_chrome()
    if not chrome:
        rep.check("T3", "找到 Chrome/Chromium", False, "未找到浏览器")
        return
    pos = log_path.stat().st_size if log_path.exists() else 0
    summary = {}
    with Browser(chrome) as b:
        page = b.connect_page(320, 720, dsf=2, mobile=True)
        page.navigate(base + "/index.html")

        st = page.state()
        rep.check("T3", "320px 窄屏 + DPR2 下首张仍为 96px 解码、无横向溢出",
                  st["info"]["naturalWidth"] == 96 and st["scrollW"] <= 321
                  and st["bodyScrollW"] <= 321,
                  "info=%s scrollW=%s" % (st["info"], st["scrollW"]))

        # 快速同步连切 p02..p10（真实浏览器内执行，验证无错图/竞态）
        final_pid = page.ws.evaluate(
            "(()=>{['p02','p03','p04','p05','p06','p07','p08','p09','p10']"
            ".forEach(p=>window.__APP__.select(p));return window.__APP__.getState().pid;})()")
        page.wait_all()
        st = page.state()
        rep.check("T3", "快速连切 9 件后舞台稳定显示最后一件 p10（无竞态错图）",
                  final_pid == "p10" and st["info"]["pid"] == "p10"
                  and st["info"]["naturalWidth"] == 96 and st["info"]["complete"],
                  "final=%s info=%s" % (final_pid, st["info"]))
        crc_p10_96 = page.ws.evaluate("window.__APP__.crcOf('p10',96)")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        expect_p10 = page.ws.evaluate("window.PRODUCTS.find(p=>p.id==='p10').color")
        rep.check("T3", "快速切换后 p10 像素指纹可读且配色正确",
                  bool(crc_p10_96) and color_close(sample, expect_p10),
                  "crc=%s sample=%s" % (crc_p10_96, sample))

        # 窄屏放大：384 原图等比收敛到容器宽度，页面不横向溢出，像素仍按 384 解码
        page.tap("#zoom-toggle")
        page.wait_current()
        st = page.state()
        info = st["info"]
        crc_p10_384 = page.ws.evaluate("window.__APP__.crcCurrent()")
        rep.check("T3", "窄屏放大：naturalWidth=384，显示宽度收敛到 <=287 且无横向滚动",
                  info["naturalWidth"] == 384 and info["rectWidth"] <= 287.5
                  and st["scrollW"] <= 321 and st["bodyScrollW"] <= 321,
                  "info=%s scrollW=%s" % (info, st["scrollW"]))
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        rep.check("T3", "窄屏 CSS 缩放不改变 canvas 实读的 384 原图像素（配色正确）",
                  color_close(sample, expect_p10), "sample=%s" % sample)

        # 连续 9 次缩放切换（large->thumb 结束），像素必须保持
        mode = page.ws.evaluate("((n)=>{for(let i=0;i<n;i++)window.__APP__.toggleZoom();"
                                "return window.__APP__.getState().mode;})(9)")
        page.wait_current()
        crc_after = page.ws.evaluate("window.__APP__.crcCurrent()")
        size_after = page.state()["info"]["size"]
        rep.check("T3", "连续 9 次缩放后回到 96 态且像素指纹与首次一致",
                  mode == "thumb" and size_after == 96 and crc_after == crc_p10_96,
                  "mode=%s crc=%s vs %s" % (mode, crc_after, crc_p10_96))
        page.ws.evaluate("window.__APP__.toggleZoom()")
        page.wait_current()
        crc_large_again = page.ws.evaluate("window.__APP__.crcCurrent()")
        rep.check("T3", "再次放大 p10 的 384 节点像素指纹不变（节点复用）",
                  crc_large_again == crc_p10_384, "%s vs %s" % (crc_large_again, crc_p10_384))
        page.ws.evaluate("window.__APP__.toggleZoom()")  # 回到 thumb

        # 重复打开 p02/p03/p02 与同键多次
        page.ws.evaluate("['p02','p03','p02'].forEach(p=>window.__APP__.select(p))")
        page.wait_current()
        for _ in range(3):
            page.ws.evaluate("window.__APP__.select('p02')")
        st = page.state()
        # 缓存键：p01..p10 的 96 态（10）+ p10@384（1）= 11；重复打开不新增
        rep.check("T3", "重复打开 p02 后当前仍为 p02@96，应用缓存不新增键（共 11 个规格键）",
                  st["info"]["pid"] == "p02" and st["info"]["size"] == 96
                  and len(st["state"]["cacheKeys"]) == 11,
                  "cacheKeys=%s" % st["state"]["cacheKeys"])

        # 末件 p32 与端点 clamp
        page.ws.evaluate("window.__APP__.select('p32')")
        page.wait_current()
        page.ws.evaluate("window.__APP__.toggleZoom()")
        page.wait_current()
        info = page.state()["info"]
        expect_p32 = page.ws.evaluate("window.PRODUCTS.find(p=>p.id==='p32').color")
        sample = page.ws.evaluate(JS_SAMPLE_COLOR)
        rep.check("T3", "边界末件 p32：384 解码 + 配色正确",
                  info["pid"] == "p32" and info["naturalWidth"] == 384
                  and color_close(sample, expect_p32), "info=%s sample=%s" % (info, sample))
        page.ws.evaluate("window.__APP__.select('p32'); window.__APP__.step(1)")
        st = page.state()
        rep.check("T3", "在 p32 按“下一款”被夹在末件（不循环、不越界）",
                  st["state"]["pid"] == "p32" and st["nextDisabled"] is True)
        page.ws.evaluate("window.__APP__.select('p01'); window.__APP__.step(-1)")
        st = page.state()
        rep.check("T3", "在 p01 按“上一款”被夹在首件",
                  st["state"]["pid"] == "p01" and st["prevDisabled"] is True)

        # 真实点击“下一款”（p01 -> p02，已缓存节点）
        page.tap("#next-btn")
        page.wait_current()
        st = page.state()
        rep.check("T3", "真实点击下一款：p01 -> p02 且显示正确",
                  st["info"]["pid"] == "p02" and st["info"]["naturalWidth"] == 96)

        page.drain_events()
        cdp_urls = page.cdp_image_urls()
        errors = page.page_errors()
        hosts = set()
        for u in cdp_urls:
            hosts.add(urlparse(u).netloc)
        rep.check("T3", "所有图片请求均来自 127.0.0.1 本机（无外部目标）",
                  all(h == base.split("//")[1] for h in hosts) and hosts,
                  "hosts=%s base=%s" % (hosts, base))
        rep.check("T3", "T3 页面无未捕获 JS 异常", not errors, "; ".join(errors[:3]))
        summary["cdp_image_urls"] = cdp_urls

    records, _ = read_log_window(log_path, pos)
    counter, statuses = image_counter(records)
    dupes = {n: c for n, c in counter.items() if c > 1}
    rep.check("T3", "本场景所有图片文件传输次数均为 1（重复打开/缩放不重复传输）",
              not dupes and sum(counter.values()) == len(counter),
              "重复=%s 总请求=%d 不同文件=%d" % (dupes, sum(counter.values()), len(counter)))
    required = ["p%02d-w96.svg" % i for i in range(1, 11)] + [
        "p10-w384.svg", "p32-w96.svg", "p32-w384.svg"]
    missing = [n for n in required if counter.get(n) != 1]
    rep.check("T3", "快速连切/缩放/末件涉及的 13 个规格文件均各传输 1 次",
              not missing, "缺失或计数错误=%s；实际=%s" % (missing, dict(counter)))
    rep.check("T3", "T3 未触达的 p11..p31（除 p32）无任何图片传输",
              all(not any(n.startswith("p%02d-" % i) for n in counter)
                  for i in list(range(11, 32)) if i != 32),
              "实际请求=%s" % sorted(counter))
    rep.summaries["t3_boundary"] = {"counter": dict(counter), "cdp_count": len(cdp_urls)}


# ---------------------------------------------------------------- 主入口

def main() -> int:
    VAR.mkdir(exist_ok=True)
    print("工作区: %s" % ROOT)
    chrome = find_chrome()
    print("浏览器: %s" % (chrome or "未找到（仅资产/静态检查仍会执行）"))

    rep = Report()
    check_asset_contract(rep)

    server_proc = None
    base = None
    try:
        if E2E_LOG.exists():
            E2E_LOG.unlink()
        server_out = open(VAR / "server-e2e.stdout.log", "wb")
        server_err = open(VAR / "server-e2e.stderr.log", "wb")
        port = free_port()
        server_proc = subprocess.Popen(
            [sys.executable, str(ROOT / "tools" / "serve.py"),
             "--port", str(port), "--log", str(E2E_LOG)],
            cwd=str(ROOT), stdout=server_out, stderr=server_err,
            stdin=subprocess.DEVNULL)
        base = "http://127.0.0.1:%d" % port
        wait_http_ok(base + "/index.html", server_proc)
        print("静态服务器: %s（日志 %s）" % (base, E2E_LOG.relative_to(ROOT)))

        if chrome:
            run_t0_eager_negative(rep, base, E2E_LOG)
            run_t2_core_four(rep, base, E2E_LOG)
            run_t3_boundary(rep, base, E2E_LOG)
        else:
            rep.check("E2E", "本机可用 Chrome/Chromium", False,
                      "设置 CHROME_BIN 后重跑；或安装 Chrome")
    except Exception as exc:  # 框架级异常也要落报告
        import traceback
        traceback.print_exc()
        rep.check("RUNNER", "测试运行器未发生框架异常", False, repr(exc))
    finally:
        if server_proc is not None:
            try:
                server_proc.terminate()
                server_proc.wait(timeout=5)
            except Exception:
                try:
                    server_proc.kill()
                except Exception:
                    pass

    total = len(rep.results)
    passed = total - len(rep.failed)
    print("\n================ 汇总 ================")
    print("通过 %d / %d，失败 %d" % (passed, total, len(rep.failed)))
    for r in rep.failed:
        print("  FAIL [%s] %s %s" % (r["suite"], r["name"], r["detail"]))

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "base_url": base,
        "chrome": chrome,
        "total": total, "passed": passed, "failed": len(rep.failed),
        "results": rep.results,
        "summaries": rep.summaries,
    }
    REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("报告已写入: %s" % REPORT_JSON.relative_to(ROOT))
    return 1 if rep.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
