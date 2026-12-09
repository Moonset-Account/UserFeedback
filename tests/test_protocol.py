#!/usr/bin/env python3
"""协议级测试：不依赖浏览器，用原始 socket 精确核验分块流式行为。

覆盖：
- 正常路径：head 块先到且只含标题；ack 后尾块放行，含终稿、终止标记与 0 分块。
- 边界 1：不发 ack 时尾块被按住，约 400ms 超时后才放行。
- 边界 2：ack 提前到达时等待显著短于 400ms。
- 边界 3：未知场次 404；伪造/迟到 ack 不影响在途流。
- 边界 4：多场次并发互不干扰（只回执其中一个）。
- 边界 5：中文与生僻字符（含 4 字节 UTF-8、emoji、HTML 特殊字符）原样往返。
- 边界 6：每个分块单独按 UTF-8 严格解码成立（不存在多字节字符被切断）。
- 重复 10 次“整份响应等待”模拟：每次都是 head 先于尾块，错过首绘次数 = 0。
- 静态入口与 JSON 接口可用；head 块不含外链/阻塞型资源。
"""

from __future__ import annotations

import http.client
import json
import socket
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402

HOST = "127.0.0.1"
TIMEOUT_MS = server.ACK_WAIT_MS  # 400
ADDR: tuple[str, int] = ("127.0.0.1", 0)  # main() 中替换为实际端口


class SocketStream:
    """最小化的分块响应读取器，全部基于原始 socket。"""

    def __init__(self, sock: socket.socket) -> None:
        self.s = sock
        self.buf = b""

    def _recv_more(self) -> bytes:
        chunk = self.s.recv(65536)
        if not chunk:
            raise ConnectionError("连接已关闭")
        self.buf += chunk
        return chunk

    def read_line(self) -> bytes:
        while b"\r\n" not in self.buf:
            self._recv_more()
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line

    def read_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._recv_more()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def read_headers(self) -> tuple[int, dict[str, str]]:
        status = self.read_line().decode("ascii")
        code = int(status.split()[1])
        headers: dict[str, str] = {}
        while True:
            line = self.read_line()
            if not line:
                break
            k, v = line.decode("ascii").split(":", 1)
            headers[k.lower()] = v.strip()
        return code, headers

    def read_chunk(self) -> bytes:
        size_line = self.read_line()
        size = int(size_line.decode("ascii").split(";", 1)[0], 16)
        if size == 0:
            self.read_line()  # 结尾 CRLF
            return b""
        data = self.read_exact(size)
        self.read_line()  # 数据后的 CRLF
        return data

    def silence(self, window_ms: int) -> bool:
        """在给定窗口内是否收不到任何字节（尾块确实被按住）。"""
        self.s.settimeout(window_ms / 1000.0)
        try:
            data = self.s.recv(4096)
            if data:
                self.buf += data
                return False
            raise ConnectionError("连接意外关闭")
        except socket.timeout:
            return True
        finally:
            self.s.settimeout(None)

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


def open_stream(path: str) -> SocketStream:
    sock = socket.create_connection(ADDR, timeout=10)
    sock.sendall(
        f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode()
    )
    return SocketStream(sock)


def post_ack(perf_id: str, token: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection(ADDR[0], ADDR[1], timeout=10)
    body = json.dumps({"token": token, "at": 0.0})
    conn.request("POST", f"/ack/{perf_id}", body=body,
                 headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    payload = json.loads(resp.read().decode("utf-8"))
    conn.close()
    return resp.status, payload


def get(path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(ADDR[0], ADDR[1], timeout=10)
    conn.request("GET", path, headers={"Connection": "close"})
    resp = conn.getresponse()
    data = resp.read()
    headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, headers, data


def extract_token(head_html: str) -> str:
    marker = "var TOKEN = "
    i = head_html.index(marker) + len(marker)
    j = head_html.index(";", i)
    return json.loads(head_html[i:j])


class ProtocolTests(unittest.TestCase):
    perf_id = "night-mulberry"

    # ---- 正常路径 -------------------------------------------------------
    def test_01_head_first_title_only(self) -> None:
        stream = open_stream(f"/performance/{self.perf_id}")
        try:
            code, headers = stream.read_headers()
            self.assertEqual(code, 200)
            self.assertEqual(headers.get("transfer-encoding"), "chunked")
            self.assertIn("text/html", headers.get("content-type", ""))
            self.assertNotIn("content-length", headers)
            head = stream.read_chunk()
            head_text = head.decode("utf-8")  # 严格解码：head 自身是完整 UTF-8
            self.assertIn("夜场·桑中语", head_text)
            self.assertIn("perf-title", head_text)
            # 终稿与终止标记尚未放行
            self.assertNotIn("final-draft", head_text)
            self.assertNotIn("本场次响应终止标记", head_text)
            self.assertNotIn("期我乎桑中", head_text)
            # 不含外链阻塞资源
            self.assertNotIn("<link", head_text)
            self.assertNotIn("src=", head_text)
            self.assertNotIn("@import", head_text)
        finally:
            stream.close()

    def test_02_ack_releases_tail(self) -> None:
        stream = open_stream(f"/performance/{self.perf_id}")
        try:
            stream.read_headers()
            head = stream.read_chunk().decode("utf-8")
            token = extract_token(head)
            # 尾块在 ack 前被按住
            self.assertTrue(stream.silence(200), "未回执时尾块不应提前发出")
            status, payload = post_ack(self.perf_id, token)
            self.assertEqual(status, 200)
            self.assertTrue(payload["ok"])
            tail = stream.read_chunk().decode("utf-8")
            terminator = stream.read_chunk()
            self.assertIn("期我乎桑中", tail)
            self.assertIn("final-draft", tail)
            self.assertIn("本场次响应终止标记", tail)
            self.assertIn("</html>", tail)
            self.assertEqual(terminator, b"", "必须出现 0 长度终止分块")
        finally:
            stream.close()

    # ---- 边界：400ms 超时放行 ------------------------------------------
    def test_03_timeout_releases_after_about_400ms(self) -> None:
        stream = open_stream("/performance/matinee-lantern")
        try:
            stream.read_headers()
            stream.read_chunk()  # head
            self.assertTrue(stream.silence(200), "200ms 内不应有任何尾块字节")
            t0 = time.monotonic()
            tail = stream.read_chunk()
            elapsed_ms = (time.monotonic() - t0) * 1000
            # 从 200ms 静默点算起，剩余等待约 200ms；给出宽松上下界避免抖动误判。
            self.assertGreaterEqual(elapsed_ms, 120)
            self.assertLess(elapsed_ms, 500)
            self.assertIn("灯火阑珊", tail.decode("utf-8"))
            self.assertEqual(stream.read_chunk(), b"")
        finally:
            stream.close()

    # ---- 边界：提前 ack 时等待远小于 400ms -----------------------------
    def test_04_early_ack_short_wait(self) -> None:
        stream = open_stream("/performance/matinee-lantern")
        try:
            stream.read_headers()
            head = stream.read_chunk().decode("utf-8")
            token = extract_token(head)
            t0 = time.monotonic()
            status, payload = post_ack("matinee-lantern", token)
            self.assertEqual((status, payload["ok"]), (200, True))
            stream.read_chunk()
            waited_ms = (time.monotonic() - t0) * 1000
            self.assertLess(waited_ms, TIMEOUT_MS,
                            "回执后应立即放行，不应等满 400ms")
            self.assertEqual(stream.read_chunk(), b"")
        finally:
            stream.close()

    # ---- 边界：未知资源与伪造 ack ---------------------------------------
    def test_05_unknown_performance_404(self) -> None:
        status, _, body = get("/performance/does-not-exist")
        self.assertEqual(status, 404)
        self.assertIn("场次不存在", body.decode("utf-8"))

    def test_06_ack_unknown_performance_404(self) -> None:
        status, payload = post_ack("does-not-exist", "deadbeef")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

    def test_07_forged_ack_does_not_release(self) -> None:
        stream = open_stream(f"/performance/{self.perf_id}")
        try:
            stream.read_headers()
            stream.read_chunk()  # 真实 token 从不外发到 ack 之外
            status, payload = post_ack(self.perf_id, "forged-token-value")
            self.assertEqual(status, 200)
            self.assertFalse(payload["ok"], "伪造 token 的回执必须被拒绝")
            self.assertTrue(stream.silence(200), "伪造回执不得放行尾块")
        finally:
            stream.close()

    def test_08_duplicate_ack_idempotent(self) -> None:
        stream = open_stream(f"/performance/{self.perf_id}")
        try:
            stream.read_headers()
            head = stream.read_chunk().decode("utf-8")
            token = extract_token(head)
            _, first = post_ack(self.perf_id, token)
            _, second = post_ack(self.perf_id, token)
            self.assertTrue(first["ok"])
            self.assertTrue(second["ok"], "在途期间重复 ack 应幂等成功")
            stream.read_chunk()
            self.assertEqual(stream.read_chunk(), b"")
        finally:
            stream.close()

    # ---- 边界：并发多场次互不干扰 ---------------------------------------
    def test_09_concurrent_sessions_independent(self) -> None:
        s1 = open_stream("/performance/night-mulberry")
        s2 = open_stream("/performance/gala-unicode")
        try:
            s1.read_headers(); s2.read_headers()
            h1 = s1.read_chunk().decode("utf-8")
            h2 = s2.read_chunk().decode("utf-8")
            self.assertIn("夜场·桑中语", h1)
            self.assertIn("万象团圆", h2)
            token1 = extract_token(h1)
            # 只回执场次 1
            post_ack("night-mulberry", token1)
            tail1 = s1.read_chunk().decode("utf-8")
            self.assertIn("期我乎桑中", tail1)
            self.assertEqual(s1.read_chunk(), b"")
            # 场次 2 未回执，仍被按住，直到自身 400ms 超时
            self.assertTrue(s2.silence(150))
            t0 = time.monotonic()
            tail2 = s2.read_chunk().decode("utf-8")
            self.assertLess((time.monotonic() - t0) * 1000, 500)
            self.assertIn("𠮷", tail2)
            self.assertEqual(s2.read_chunk(), b"")
        finally:
            s1.close(); s2.close()

    # ---- 边界：中文与特殊字符原样往返、UTF-8 不被切块 -------------------
    def test_10_unicode_round_trip_and_chunk_boundaries(self) -> None:
        stream = open_stream("/performance/gala-unicode")
        try:
            stream.read_headers()
            head_bytes = stream.read_chunk()
            head_text = head_bytes.decode("utf-8")  # 严格模式：切断多字节会抛异常
            self.assertIn("𠮷", head_text)
            self.assertIn("🎉", head_text)
            self.assertIn("&lt;script&gt;", head_text,
                          "HTML 特殊字符必须转义为文本，不得变成可执行标签")
            token = extract_token(head_text)
            post_ack("gala-unicode", token)
            tail_bytes = stream.read_chunk()
            tail_text = tail_bytes.decode("utf-8")  # 同样严格
            self.assertIn("𩽾", tail_text)
            self.assertIn("🎉🎭", tail_text)
            self.assertIn("&lt;script&gt;", tail_text)
            self.assertIn("中文标点（，。！？；：）", tail_text)
            self.assertEqual(stream.read_chunk(), b"")
        finally:
            stream.close()

    # ---- 重复打开：每次 head 先于尾块，错过首绘次数为 0 ----------------
    def test_11_repeated_opens_zero_misses(self) -> None:
        misses = 0
        rounds = 10
        for _ in range(rounds):
            stream = open_stream(f"/performance/{self.perf_id}")
            try:
                stream.read_headers()
                head = stream.read_chunk().decode("utf-8")
                has_title_before_tail = "夜场·桑中语" in head and "期我乎桑中" not in head
                if not has_title_before_tail:
                    misses += 1
                    continue
                token = extract_token(head)
                post_ack(self.perf_id, token)
                tail = stream.read_chunk().decode("utf-8")
                if "期我乎桑中" not in tail or stream.read_chunk() != b"":
                    misses += 1
            finally:
                stream.close()
        self.assertEqual(misses, 0, f"{rounds} 次打开中出现 {misses} 次未能先读到标题")

    # ---- 静态入口与数据接口 ---------------------------------------------
    def test_12_static_entry_and_json_api(self) -> None:
        status, headers, body = get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("本地演出", body.decode("utf-8"))

        status, _, body = get("/performances")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(len(data["performances"]), 3)
        self.assertEqual(data["performances"][0]["title"], "夜场·桑中语")

        status, _, body = get("/healthz")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["ok"])

    def test_13_server_log_records_timeline(self) -> None:
        status, _, body = get("/server-log")
        self.assertEqual(status, 200)
        events = json.loads(body.decode("utf-8"))["events"]
        kinds = {e["kind"] for e in events}
        self.assertIn("head-sent", kinds)
        self.assertIn("wait-end", kinds)
        self.assertIn("tail-sent", kinds)
        for e in events:
            if e["kind"] == "wait-end":
                self.assertLessEqual(e["waitedMs"], TIMEOUT_MS + 50)


if __name__ == "__main__":
    import threading

    srv = server.make_server(HOST, 0)
    ADDR = srv.server_address  # noqa: N806
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        unittest.main(verbosity=2, exit=False)
    finally:
        srv.shutdown()
