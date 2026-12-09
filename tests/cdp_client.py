#!/usr/bin/env python3
"""最小化 Chrome DevTools Protocol 客户端（仅依赖 Python 标准库）。

支持：启动本机 Chrome（headless）、WebSocket 帧收发、Runtime/Page/Network 域、
截图落盘。仅连接 127.0.0.1，不访问任何外部地址。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]


def find_chrome() -> str:
    env = os.environ.get("CHROME_BIN")
    candidates = [env] + CHROME_CANDIDATES if env else CHROME_CANDIDATES
    for c in candidates:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return c
    raise RuntimeError("未找到 Chrome/Chromium，可设置环境变量 CHROME_BIN 指定路径")


class Chrome:
    def __init__(self, chrome_bin: str | None = None) -> None:
        self.bin = chrome_bin or find_chrome()
        self.user_dir = tempfile.mkdtemp(prefix="stage-cdp-")
        self.proc: subprocess.Popen | None = None
        self.port: int = 0
        self.ws_url: str = ""
        self._sock: socket.socket | None = None
        self._msg_id = 0
        self._buf = b""

    # ---- 进程与连接管理 -------------------------------------------------
    def start(self) -> None:
        port_file = Path(self.user_dir) / "DevToolsActivePort"
        args = [
            self.bin,
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={self.user_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-translate",
            "--mute-audio",
            "--window-size=1100,900",
            "about:blank",
        ]
        self.proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if port_file.is_file():
                try:
                    lines = port_file.read_text().splitlines()
                    if lines:
                        self.port = int(lines[0])
                        break
                except (ValueError, OSError):
                    pass
            time.sleep(0.05)
        else:
            raise RuntimeError("Chrome 启动超时：未出现 DevToolsActivePort")

        info = self._http_json("/json/version")
        self.ws_url = info["webSocketDebuggerUrl"]
        self._connect_ws(self.ws_url)
        self.send("Page.enable")
        self.send("Runtime.enable")

    def close(self) -> None:
        try:
            if self._sock:
                self._sock.close()
        finally:
            self._sock = None
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _http_json(self, path: str) -> dict:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}{path}", timeout=5
        ) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _connect_ws(self, url: str) -> None:
        assert url.startswith("ws://127.0.0.1:")
        prefix = "ws://127.0.0.1:"
        rest = url[len(prefix):]
        port_str, path = rest.split("/", 1)
        host = "127.0.0.1"
        port = int(port_str)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        sock = socket.create_connection((host, port), timeout=10)
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        resp = b""
        while b"\r\n\r\n" not in resp:
            resp += sock.recv(4096)
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            raise RuntimeError("WebSocket 握手失败: " + resp.decode("latin1"))
        self._sock = sock

    # ---- WebSocket 帧 ---------------------------------------------------
    def _send_frame(self, payload: bytes) -> None:
        assert self._sock is not None
        header = bytearray([0x81])  # FIN + text
        mask = os.urandom(4)
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> bytes:
        assert self._sock is not None

        def recv_n(n: int) -> bytes:
            out = b""
            while len(out) < n:
                chunk = self._sock.recv(n - len(out))
                if not chunk:
                    raise ConnectionError("CDP 连接已关闭")
                out += chunk
            return out

        b1, b2 = recv_n(2)
        opcode = b1 & 0x0F
        masked = b2 & 0x80
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", recv_n(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", recv_n(8))[0]
        mask_key = recv_n(4) if masked else b""
        payload = recv_n(length) if length else b""
        if masked:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        if opcode == 0x8:  # close
            raise ConnectionError("CDP 对端关闭连接")
        if opcode == 0x9:  # ping -> pong
            self._send_ctrl(0xA, payload)
            return self._recv_frame()
        return payload

    def _send_ctrl(self, opcode: int, payload: bytes) -> None:
        assert self._sock is not None
        self._sock.sendall(bytes([0x80 | opcode, len(payload)]) + payload)

    # ---- CDP 命令与事件 -------------------------------------------------
    def send(self, method: str, params: dict | None = None) -> dict:
        self._msg_id += 1
        msg_id = self._msg_id
        self._send_frame(json.dumps(
            {"id": msg_id, "method": method, "params": params or {}}
        ).encode("utf-8"))
        while True:
            data = json.loads(self._recv_frame().decode("utf-8"))
            if data.get("id") == msg_id:
                if "error" in data:
                    raise RuntimeError(f"CDP {method} 报错: {data['error']}")
                return data.get("result", {})
            # 其它 id 的响应或事件：本客户端串行使用，忽略无关事件。

    def navigate(self, url: str) -> None:
        self.send("Page.navigate", {"url": url})

    def eval(self, expression: str, await_promise: bool = False) -> object:
        result = self.send("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
        })
        if "exceptionDetails" in result:
            raise RuntimeError(f"页面 JS 异常: {result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def wait_for(self, expression: str, timeout: float = 10.0,
                 interval: float = 0.05) -> object:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = self.eval(expression)
            if value:
                return value
            time.sleep(interval)
        raise TimeoutError(f"等待条件超时: {expression}")

    def screenshot(self, path: str | Path) -> Path:
        result = self.send("Page.captureScreenshot", {"format": "png"})
        out = Path(path)
        out.write_bytes(base64.b64decode(result["data"]))
        return out

    def metrics(self) -> dict:
        value = self.eval("JSON.stringify(window.__perfMetrics || null)")
        return json.loads(value) if value else {}
