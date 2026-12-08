#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
headless_check.py —— 零第三方依赖的 Chrome DevTools Protocol 驱动。

用途：在本机无头 Chrome 中打开一个 localhost 页面，轮询页面上的
机器可读结果变量（window.__LAB_TEST_RESULTS__ / window.__APP_SELFTEST__），
打印 JSON 并以退出码表达通过与否。

用法：
  python3 scripts/headless_check.py <url> <globalVar> [timeoutSec] [chromeBin]

仅访问 127.0.0.1 与本机 Chrome，不联网、不安装任何东西。
"""

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def find_chrome(explicit):
    candidates = [
        explicit,
        os.environ.get("CHROME_BIN"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for path in candidates:
        if path and Path(path).is_file() and os.access(path, os.X_OK):
            return path
    return None


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def http_json(url, timeout=2):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class MiniWebSocket:
    """最小 RFC6455 客户端：握手 + 掩码发送 + 帧接收/组装。"""

    def __init__(self, ws_url):
        assert ws_url.startswith("ws://")
        rest = ws_url[5:]
        host_port, path = rest.split("/", 1)
        path = "/" + path
        if ":" in host_port:
            host, port_s = host_port.rsplit(":", 1)
            port = int(port_s)
        else:
            host, port = host_port, 80
        self.sock = socket.create_connection((host, port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket 握手失败：连接关闭")
            response += chunk
        head = response.split(b"\r\n\r\n", 1)[0].decode("ascii", "replace")
        if "101" not in head.splitlines()[0]:
            raise RuntimeError(f"WebSocket 握手失败：{head.splitlines()[0]}")
        self.sock.settimeout(1.0)
        self._frag = b""

    def _send_frame(self, payload, opcode=0x1):
        data = payload if isinstance(payload, bytes) else payload.encode("utf-8")
        mask = os.urandom(4)
        length = len(data)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += length.to_bytes(2, "big")
        else:
            header.append(0x80 | 127)
            header += length.to_bytes(8, "big")
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def send_json(self, obj):
        self._send_frame(json.dumps(obj), 0x1)

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise RuntimeError("WebSocket 连接已关闭")
            buf += chunk
        return buf

    def recv_message(self):
        """返回一条完整文本消息（自动处理分片与 ping/pong）。"""
        while True:
            b0, b1 = self._recv_exact(2)
            fin = b0 & 0x80
            opcode = b0 & 0x0F
            length = b1 & 0x7F
            if length == 126:
                length = int.from_bytes(self._recv_exact(2), "big")
            elif length == 127:
                length = int.from_bytes(self._recv_exact(8), "big")
            payload = self._recv_exact(length) if length else b""
            if opcode == 0x9:  # ping -> pong
                self._send_frame(payload, 0xA)
                continue
            if opcode == 0x8:  # close
                raise RuntimeError("WebSocket 收到 close 帧")
            if opcode == 0x1 or opcode == 0x0:
                self._frag += payload
                if fin:
                    msg = self._frag
                    self._frag = b""
                    return msg.decode("utf-8", "replace")
            # 其它控制帧忽略

    def close(self):
        try:
            self._send_frame(b"", 0x8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class CdpClient:
    def __init__(self, ws_url):
        self.ws = MiniWebSocket(ws_url)
        self.next_id = 1
        self.events = []
        self.console_errors = []
        self.exceptions = []

    def call(self, method, params=None, timeout=15):
        msg_id = self.next_id
        self.next_id += 1
        self.ws.send_json({"id": msg_id, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                raw = self.ws.recv_message()
            except socket.timeout:
                continue
            data = json.loads(raw)
            if data.get("id") == msg_id:
                if "error" in data:
                    raise RuntimeError(f"CDP {method} 错误：{data['error']}")
                return data.get("result", {})
            self._handle_event(data)
        raise TimeoutError(f"CDP 调用超时：{method}")

    def _handle_event(self, data):
        method = data.get("method")
        params = data.get("params", {})
        self.events.append(data)
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails", {})
            text = details.get("text") or ""
            exc = details.get("exception", {})
            desc = exc.get("description") or text
            self.exceptions.append(desc)
            print(f"[page-exception] {desc}", file=sys.stderr)
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") in ("error", "warning"):
                args = params.get("args", [])
                text = " ".join(
                    a.get("description") or a.get("value") or a.get("type") or ""
                    for a in args
                ).strip()
                if text:
                    self.console_errors.append(text)
                    print(f"[console-{params.get('type')}] {text[:500]}", file=sys.stderr)

    def evaluate_json(self, expression):
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": False,
            },
            timeout=10,
        )
        value = result.get("result", {})
        if "value" in value:
            return value["value"]
        return None

    def close(self):
        self.ws.close()


def wait_for_devtools(port, timeout=20):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            version = http_json(f"http://127.0.0.1:{port}/json/version")
            if version.get("webSocketDebuggerUrl"):
                return True
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(0.3)
    raise RuntimeError(f"Chrome 远程调试端口未就绪：{last_error}")


def find_page_ws(port, url):
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            targets = http_json(f"http://127.0.0.1:{port}/json")
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
            continue
        pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        for target in pages:
            if url.split("?")[0].rstrip("/") in target.get("url", "").rstrip("/") or target.get("url", "").startswith("about:"):
                return target["webSocketDebuggerUrl"], target.get("url", "")
        if pages:
            return pages[0]["webSocketDebuggerUrl"], pages[0].get("url", "")
        time.sleep(0.3)
    raise RuntimeError("未找到页面 target")


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    url = sys.argv[1]
    var_name = sys.argv[2]
    timeout_sec = float(sys.argv[3]) if len(sys.argv) > 3 else 90
    chrome_bin = find_chrome(sys.argv[4] if len(sys.argv) > 4 else None)
    if not chrome_bin:
        print("未找到 Chrome/Chromium，请用第 4 个参数或 CHROME_BIN 指定。", file=sys.stderr)
        return 2

    port = free_port()
    profile_dir = tempfile.mkdtemp(prefix="frame-lab-chrome-")
    log_path = Path(profile_dir) / "chrome.log"
    args = [
        chrome_bin,
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile_dir}",
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--window-size=1280,900",
        "about:blank",
    ]
    if os.environ.get("CHROME_NO_SANDBOX") == "1":
        args.insert(1, "--no-sandbox")

    log_file = open(log_path, "wb")
    proc = subprocess.Popen(args, stdout=log_file, stderr=subprocess.STDOUT)
    cdp = None
    try:
        wait_for_devtools(port)
        ws_url, page_url = find_page_ws(port, url)
        cdp = CdpClient(ws_url)
        cdp.call("Runtime.enable")
        cdp.call("Log.enable")
        # 导航到目标页面（复用已连接 target）。
        cdp.call("Page.enable")
        cdp.call("Page.navigate", {"url": url}, timeout=15)

        expression = f"JSON.stringify(window.{var_name} || null)"
        deadline = time.time() + timeout_sec
        payload = None
        last_raw = None
        while time.time() < deadline:
            time.sleep(0.7)
            try:
                raw = cdp.evaluate_json(expression)
            except Exception as exc:  # noqa: BLE001
                last_raw = f"evaluate error: {exc}"
                continue
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                last_raw = raw
                continue
            if isinstance(payload, dict) and payload.get("status") in ("pass", "fail"):
                break

        print(json.dumps(payload, ensure_ascii=False, indent=2) if payload else json.dumps(
            {"status": "timeout", "var": var_name, "last": last_raw}, ensure_ascii=False))

        if payload and payload.get("status") == "pass":
            if cdp.exceptions:
                print(f"[warn] 页面存在 {len(cdp.exceptions)} 个未捕获异常（见 stderr）", file=sys.stderr)
            return 0
        return 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "infra-error", "error": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        try:
            print("---- Chrome log tail ----", file=sys.stderr)
            print(log_path.read_text(errors="replace")[-4000:], file=sys.stderr)
        except Exception:
            pass
        return 2
    finally:
        if cdp is not None:
            cdp.close()
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        log_file.close()
        shutil.rmtree(profile_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
