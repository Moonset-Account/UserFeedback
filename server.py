#!/usr/bin/env python3
"""本地演出网页 —— 分块流式响应服务器（仅监听 127.0.0.1，纯标准库）。

题面要求：
1. 响应先带齐场次标题（head 块），该场次的终稿与终止标记稍后才到（尾块）。
2. head 块发出后，服务端等待“标题已真正完成一次屏幕绘制”的回执，最长 400ms。
3. 等待期间浏览器不得白屏：head 块自带可读的标题内容，且不含任何渲染阻塞资源。
4. 尾块到达后，终稿在原位置替换占位区，补上完整终稿与终止标记后结束响应。
5. 不同场次、中文字符原样保留（全部 UTF-8，逐块按字节边界安全切分）。

端点：
  GET  /                      静态入口页（普通静态服务）
  GET  /static/<file>         静态资源
  GET  /performances          场次列表（合成数据）
  GET  /performance/<id>      流式场次页（head 块 -> 等回执(<=400ms) -> 尾块）
  POST /ack/<id>              标题首绘回执（幂等，仅用于放行该场次当前流的尾块）
  GET  /healthz               健康检查
  GET  /server-log            查看服务端记录的等待/放行时序（测试核验用）
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"

# 题面规定的最长回执等待时间（毫秒）。
ACK_WAIT_MS = 400

# head 块附带的填充注释大小：部分浏览器/代理会预缓冲过小的首个分块，
# 1KB 填充可保证 head 块立刻被解析绘制（注释不影响页面内容）。
HEAD_PADDING_BYTES = 1024

# 合成场次数据：标题先到，终稿后到。不同场次、中文与特殊字符原样保留。
PERFORMANCES = [
    {
        "id": "night-mulberry",
        "title": "夜场·桑中语",
        "subtitle": "传统折子戏专场",
        "place": "城南小剧场 · 一号台",
        "time": "2026-12-09 19:30",
        "final": (
            "终稿全文：\n"
            "第一场《桑中》：序曲起，灯光自台口缓缓铺开，主角念白“期我乎桑中，要我乎上宫”。\n"
            "第二场《折柳》：笛声转入慢板，龙套分列两侧，水袖起落与板鼓齐整。\n"
            "尾声：大幕合拢前，全体演员回身谢幕，场灯在掌声中亮起。"
        ),
    },
    {
        "id": "matinee-lantern",
        "title": "午后场·灯火阑珊处",
        "subtitle": "现代独幕剧",
        "place": "河畔实验厅",
        "time": "2026-12-10 14:00",
        "final": (
            "终稿全文：\n"
            "独幕一景：雨声贯穿全场，一盏台灯、一把旧椅构成全部布景。\n"
            "对白保留原稿中的破折号——与省略号……，并含混排 English 字样与数字 2026。\n"
            "收束：灯灭，雨声再持续七秒后静止。"
        ),
    },
    {
        "id": "gala-unicode",
        "title": "压轴场·万象团圆（字符核验专场）",
        "subtitle": "边界字符：𠮷 𩽾 & < > \" ' 　全角空格　混合",
        "place": "主楼大厅",
        "time": "2026-12-11 20:00",
        "final": (
            "终稿全文：\n"
            "生僻字与 emoji 原样往返：𠮷（jí）、𩽾（ān）、🎉🎭。\n"
            "转义字符按 HTML 文本规则处理：<script> 必须以文本显示，而不是被执行。\n"
            "全角与半角、中文标点（，。！？；：）与 ASCII 标点,!?;:, 混排核验。"
        ),
    },
]
PERFORMANCE_BY_ID = {p["id"]: p for p in PERFORMANCES}

# 服务端时序日志（测试与人工核验用，仅存内存，上限自动裁剪）。
_server_log: list[dict] = []
_log_lock = threading.Lock()
_LOG_MAX = 500


def record_event(event: dict) -> None:
    with _log_lock:
        _server_log.append(event)
        if len(_server_log) > _LOG_MAX:
            del _server_log[: len(_server_log) - _LOG_MAX]


# ---------------------------------------------------------------------------
# 回执登记表：每个进行中的流式响应一个 token，ack 事件用于放行尾块。
# ---------------------------------------------------------------------------
class AckRegistry:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._acked: set[str] = set()
        self._live: set[str] = set()

    def ack(self, token: str) -> bool:
        """登记回执；返回该 token 是否为当前有效的在途流。"""
        with self._cond:
            if token not in self._live:
                return False
            self._acked.add(token)
            self._cond.notify_all()
            return True

    def wait(self, token: str, timeout_ms: int) -> bool:
        """阻塞等待回执，超时返回 False。"""
        deadline = time.monotonic() + timeout_ms / 1000.0
        with self._cond:
            while token not in self._acked:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    # 在途 token 集合与 ack 集合共用同一把条件锁。
    def mark_live(self, token: str) -> None:
        with self._cond:
            self._live.add(token)
            self._acked.discard(token)

    def mark_done(self, token: str) -> None:
        with self._cond:
            self._live.discard(token)
            self._acked.discard(token)


ACKS = AckRegistry()


def html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def build_head_chunk(perf: dict, token: str, server_title_ms: float) -> bytes:
    """head 块：完整 <head> 与立即可读的场次标题，不含终稿、不含阻塞资源。"""
    title = html_escape(perf["title"])
    subtitle = html_escape(perf["subtitle"])
    place = html_escape(perf["place"])
    when = html_escape(perf["time"])
    padding = "<!-- padding-to-defeat-progressive-buffering:" + ("x" * HEAD_PADDING_BYTES) + "-->"
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 32px;
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB",
                 "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
    line-height: 1.7;
  }}
  .card {{ max-width: 760px; margin: 0 auto; }}
  header.perf-header h1 {{ margin: 0 0 8px; font-size: 28px; }}
  .meta {{ opacity: .75; font-size: 15px; }}
  .status {{ margin: 24px 0; padding: 12px 16px; border-radius: 8px;
             background: rgba(127,127,127,.12); font-size: 14px; }}
  .status[data-state="ready"] {{ background: rgba(46,160,67,.18); }}
  article.final {{ white-space: pre-wrap; font-size: 17px; }}
  .end-mark {{ margin-top: 24px; font-size: 13px; opacity: .6; }}
  .metrics {{ margin-top: 32px; padding: 12px 16px; border-top: 1px solid rgba(127,127,127,.35);
              font-size: 12px; opacity: .8; white-space: pre-wrap; }}
</style>
</head>
<body>
<main class="card">
  <header class="perf-header">
    <h1 id="perf-title">{title}</h1>
    <p class="meta">{subtitle}　|　{place}　|　{when}</p>
  </header>
  <p class="status" id="tail-status" data-state="waiting">终稿尚未放行：标题已先行送达，正在等待服务端尾块……</p>
  <div id="final-slot"><!-- 尾块到达前的原位占位；终稿将插入此处，不移动标题 --></div>
{padding}
  <script>
  (function () {{
    var TOKEN = {json.dumps(token)};
    var PERF_ID = {json.dumps(perf["id"])};
    window.__perfMetrics = {{
      token: TOKEN,
      perfId: PERF_ID,
      serverTitleAt: {server_title_ms:.3f},
      headParsedAt: null,
      titlePaintAt: null,
      ackSentAt: null,
      tailArrivedAt: null,
      firstPaintAt: null,
      firstContentfulPaintAt: null,
      ackOutcome: null
    }};
    var m = window.__perfMetrics;
    m.headParsedAt = performance.now();

    function readPaintEntries() {{
      try {{
        var entries = performance.getEntriesByType('paint');
        for (var i = 0; i < entries.length; i++) {{
          if (entries[i].name === 'first-paint') {{ m.firstPaintAt = entries[i].startTime; }}
          if (entries[i].name === 'first-contentful-paint') {{
            m.firstContentfulPaintAt = entries[i].startTime;
          }}
        }}
      }} catch (e) {{}}
    }}

    function titleIsRendered() {{
      var el = document.getElementById('perf-title');
      if (!el || !el.textContent) return false;
      var rect = el.getBoundingClientRect();
      var cs = window.getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 &&
             cs.display !== 'none' && cs.visibility !== 'hidden' && cs.opacity !== '0';
    }}

    function sendAck() {{
      if (m.ackSentAt !== null) return;
      readPaintEntries();
      m.titlePaintAt = performance.now();
      m.ackSentAt = performance.now();
      try {{
        fetch('/ack/' + encodeURIComponent(PERF_ID), {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{token: TOKEN, at: m.titlePaintAt}}),
          keepalive: true
        }}).then(function (r) {{ m.ackOutcome = 'http-' + r.status; }},
                function (e) {{ m.ackOutcome = 'error:' + e; }});
      }} catch (e) {{
        m.ackOutcome = 'throw:' + e;
      }}
    }}

    // 双 requestAnimationFrame：回调发生在浏览器已完成一次样式/布局并提交绘制之后，
    // 即标题已经真正完成一次屏幕绘制，而不仅是 DOM 解析完成。
    function scheduleAck() {{
      if (!titleIsRendered()) {{
        // 极端情况下下一帧仍未布局：继续等，最多由 400ms 超时兜底。
        requestAnimationFrame(scheduleAck);
        return;
      }}
      requestAnimationFrame(function () {{
        requestAnimationFrame(sendAck);
      }});
    }}
    requestAnimationFrame(scheduleAck);
    // 后台标签页 rAF 可能被节流的兜底：800ms 后若仍未回执则强制补发。
    setTimeout(function () {{ if (m.ackSentAt === null) sendAck(); }}, 800);
  }})();
  </script>
"""
    return html.encode("utf-8")


def build_tail_chunk(perf: dict) -> bytes:
    """尾块：在原占位位置放入完整终稿与终止标记，并闭合文档。"""
    final_text = html_escape(perf["final"])
    html = f"""  <script>
  (function () {{
    window.__perfMetrics.tailArrivedAt = performance.now();
    var slot = document.getElementById('final-slot');
    var status = document.getElementById('tail-status');
    var article = document.createElement('article');
    article.className = 'final';
    article.id = 'final-draft';
    article.textContent = {json.dumps(perf["final"])};
    slot.appendChild(article);
    status.setAttribute('data-state', 'ready');
    status.textContent = '终稿已在原位置就位（标题位置保持不变）。';
    var mark = document.createElement('p');
    mark.className = 'end-mark';
    mark.id = 'end-mark';
    mark.textContent = '—— 本场次响应终止标记 ——';
    slot.appendChild(mark);
  }})();
  </script>
  <noscript><article class="final" id="final-draft">{final_text}</article>
  <p class="end-mark" id="end-mark">—— 本场次响应终止标记 ——</p></noscript>
</main>
</body>
</html>
"""
    return html.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalStageStream/1.0"
    protocol_version = "HTTP/1.1"

    # ---- 工具方法 -------------------------------------------------------
    def _send_bytes(self, data: bytes, content_type: str, status: HTTPStatus = HTTPStatus.OK,
                    extra_headers: list[tuple[str, str]] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra_headers or []:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, payload, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                         "application/json; charset=utf-8", status)

    def _chunk(self, data: bytes) -> bytes:
        return f"{len(data):X}\r\n".encode("ascii") + data + b"\r\n"

    def log_message(self, fmt: str, *args) -> None:  # 安静日志，时序信息走 /server-log
        record_event({"at": time.time(), "kind": "http", "line": fmt % args})

    # ---- 路由 -----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/healthz":
            self._send_json({"ok": True})
        elif path == "/performances":
            self._send_json({"performances": PERFORMANCES})
        elif path == "/server-log":
            with _log_lock:
                self._send_json({"events": list(_server_log)})
        elif path.startswith("/performance/"):
            perf_id = path[len("/performance/"):]
            self._stream_performance(perf_id)
        elif path == "/" or path == "/index.html":
            self._serve_static("index.html")
        elif path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
        elif path == "/favicon.ico":
            self._send_bytes(b"", "image/x-icon", HTTPStatus.NO_CONTENT)
        else:
            self._send_bytes("未找到资源".encode("utf-8"), "text/plain; charset=utf-8",
                             HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path.startswith("/ack/"):
            perf_id = path[len("/ack/"):]
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = {}
            token = str(body.get("token", ""))
            if perf_id not in PERFORMANCE_BY_ID:
                self._send_json({"ok": False, "reason": "unknown-performance"},
                                HTTPStatus.NOT_FOUND)
                return
            ok = ACKS.ack(token)
            record_event({
                "at": time.time(), "kind": "ack", "perfId": perf_id,
                "token": token, "accepted": ok,
            })
            self._send_json({"ok": ok})
        else:
            self._send_bytes("未找到资源".encode("utf-8"), "text/plain; charset=utf-8",
                             HTTPStatus.NOT_FOUND)

    # ---- 静态资源 -------------------------------------------------------
    def _serve_static(self, rel: str) -> None:
        target = (PUBLIC_DIR / rel).resolve()
        if PUBLIC_DIR not in target.parents or not target.is_file():
            self._send_bytes("未找到资源".encode("utf-8"), "text/plain; charset=utf-8",
                             HTTPStatus.NOT_FOUND)
            return
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }.get(target.suffix, "application/octet-stream")
        self._send_bytes(target.read_bytes(), ctype)

    # ---- 核心：分块流式场次页 -------------------------------------------
    def _stream_performance(self, perf_id: str) -> None:
        perf = PERFORMANCE_BY_ID.get(perf_id)
        if perf is None:
            self._send_bytes("场次不存在".encode("utf-8"), "text/plain; charset=utf-8",
                             HTTPStatus.NOT_FOUND)
            return

        token = uuid.uuid4().hex
        ACKS.mark_live(token)
        head = build_head_chunk(perf, token, time.time() * 1000)
        tail = build_tail_chunk(perf)

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # 明确不压缩、不缓冲，保证 head 块立即离开发送缓冲区。
        self.send_header("Content-Encoding", "identity")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        t0 = time.monotonic()
        try:
            self.wfile.write(self._chunk(head))
            self.wfile.flush()
            head_sent_at = time.monotonic()
            record_event({
                "at": time.time(), "kind": "head-sent", "perfId": perf_id, "token": token,
                "headBytes": len(head), "sinceStartMs": round((head_sent_at - t0) * 1000, 2),
            })

            acked = ACKS.wait(token, ACK_WAIT_MS)
            wait_ms = round((time.monotonic() - head_sent_at) * 1000, 2)
            record_event({
                "at": time.time(), "kind": "wait-end", "perfId": perf_id, "token": token,
                "acked": acked, "waitedMs": wait_ms, "timeoutMs": ACK_WAIT_MS,
            })

            self.wfile.write(self._chunk(tail))
            self.wfile.flush()
            # 终止分块（0 长度）= 该场次响应的终止标记在协议层落地。
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            record_event({
                "at": time.time(), "kind": "tail-sent", "perfId": perf_id, "token": token,
                "tailBytes": len(tail), "waitedMs": wait_ms, "acked": acked,
            })
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            record_event({
                "at": time.time(), "kind": "connection-lost", "perfId": perf_id,
                "token": token, "error": type(exc).__name__,
            })
        finally:
            ACKS.mark_done(token)


def make_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="本地演出网页分块流式服务器（仅 localhost）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    server = make_server(args.host, args.port)
    host, port = server.server_address
    print(f"演出流式服务已启动： http://{host}:{port}/  （回执等待上限 {ACK_WAIT_MS}ms）")
    print("Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭……")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
