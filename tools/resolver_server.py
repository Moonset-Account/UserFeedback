#!/usr/bin/env python3
"""内部解析服务（仅 127.0.0.1）：按资格登记对生成位置做 source map 还原。

设计要点：
- 不提供任何静态文件下载；只实现 POST/GET /resolve 与 /healthz。
- 先查资格登记，再决定是否读取映射；撤回/未知站点一律 404 且不读取映射文件。
- 两站点映射字节完全相同，但资格按（站点, 版本）判定，内容相同不继承资格。
- VLQ 解码与映射查找在本文件内实现，测试不依赖任何第三方库。
运行：python3 -I tools/resolver_server.py [--port 8061]
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import socketserver
import sys
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTERNAL = os.path.realpath(os.path.join(ROOT, "generated", "internal"))
MANIFESTS = os.path.join(ROOT, "generated", "manifests")
REPORTS = os.path.join(ROOT, "generated", "reports")
LOG_PATH = os.path.join(REPORTS, "resolver_access.log")
BUNDLE_NAME = "shared-legacy.min.js"
MAP_NAME = BUNDLE_NAME + ".map"
ALLOWED_ORIGINS = {
    "http://127.0.0.1:8000", "http://localhost:8000",
    "http://127.0.0.1:8061", "http://localhost:8061",
}

VLQ_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
VLQ_TABLE = {ch: idx for idx, ch in enumerate(VLQ_CHARS)}
VLQ_CONT = 0x20
VLQ_MASK = 0x1F


def vlq_decode(segment: str) -> list[int]:
    """单个映射段 -> 整数列表（相对增量）。"""
    values: list[int] = []
    shift = 0
    num = 0
    for ch in segment:
        digit = VLQ_TABLE.get(ch)
        if digit is None:
            raise ValueError("非法 VLQ 字符")
        cont = bool(digit & VLQ_CONT)
        num |= (digit & VLQ_MASK) << shift
        if cont:
            shift += 5
            continue
        negative = bool(num & 1)
        num >>= 1
        values.append(-num if negative else num)
        shift = 0
        num = 0
    if shift:
        raise ValueError("VLQ 段未正常终止")
    return values


def decode_mappings(mappings: str) -> list[list[dict]]:
    """mappings 字符串 -> 每行若干绝对坐标段。"""
    lines: list[list[dict]] = []
    prev_src = prev_line = prev_col = 0
    for encoded_line in mappings.split(";"):
        segments: list[dict] = []
        prev_gen_col = 0
        if encoded_line:
            for raw in encoded_line.split(","):
                fields = vlq_decode(raw)
                if len(fields) < 4:
                    raise ValueError("映射段字段不足")
                prev_gen_col += fields[0]
                prev_src += fields[1]
                prev_line += fields[2]
                prev_col += fields[3]
                segments.append({
                    "gen_col": prev_gen_col,
                    "src_index": prev_src,
                    "orig_line": prev_line,
                    "orig_col": prev_col,
                })
        lines.append(segments)
    return lines


def load_registry() -> dict:
    with open(os.path.join(MANIFESTS, "eligibility_registry.json"),
              "r", encoding="utf-8") as fh:
        return json.load(fh)


def registry_lookup(registry: dict, site: str, version: str) -> dict | None:
    site_entry = registry.get("sites", {}).get(site)
    if site_entry is None:
        return None
    return site_entry.get("versions", {}).get(version)


class Resolver:
    def __init__(self) -> None:
        self.registry = load_registry()
        self._map_cache: dict[str, dict] = {}

    def _load_map(self, site: str, version: str) -> dict:
        key = f"{site}/{version}"
        if key not in self._map_cache:
            if site not in self.registry.get("sites", {}):
                raise FileNotFoundError(site)
            path = os.path.realpath(os.path.join(INTERNAL, site, version, MAP_NAME))
            base = os.path.realpath(os.path.join(INTERNAL, site, version))
            if not path.startswith(base + os.sep):
                raise FileNotFoundError("path escape")
            with open(path, "r", encoding="utf-8") as fh:
                self._map_cache[key] = json.load(fh)
        return self._map_cache[key]

    def resolve(self, site: str, version: str, line1: int, column1: int) -> tuple[int, dict]:
        """返回 (HTTP 状态, JSON 可序列化结果)。"""
        entry = registry_lookup(self.registry, site, version)
        if entry is None:
            return 404, {"ok": False, "error": "not_found",
                         "message": "查无结果：站点或版本未知。"}
        if entry.get("eligibility") != "internal-debug-retained":
            # 撤回资格：同字节映射也不读取、不返回
            return 404, {"ok": False, "error": "not_found",
                         "message": "查无结果：内部调试资格已撤回。"}
        if not isinstance(line1, int) or not isinstance(column1, int) \
                or line1 < 1 or column1 < 1:
            return 400, {"ok": False, "error": "bad_request",
                         "message": "line/column 必须为 >=1 的整数。"}
        source_map = self._load_map(site, version)
        try:
            lines = decode_mappings(source_map["mappings"])
        except (KeyError, TypeError, ValueError) as exc:
            return 500, {"ok": False, "error": "corrupt_map",
                         "message": "内部映射无法解析。"}
        if line1 > len(lines):
            return 422, {"ok": False, "error": "position_out_of_range",
                         "message": "生成行号超出脚本范围。"}
        target_col0 = column1 - 1
        chosen = None
        for seg in lines[line1 - 1]:
            if seg["gen_col"] <= target_col0:
                chosen = seg
            else:
                break
        if chosen is None:
            return 422, {"ok": False, "error": "no_mapping",
                         "message": "该列之前没有可用映射段。"}
        src_path = source_map["sources"][chosen["src_index"]]
        sources_content = source_map.get("sourcesContent") or []
        source_text = (sources_content[chosen["src_index"]]
                       if chosen["src_index"] < len(sources_content) else None)
        return 200, {
            "ok": True,
            "site": site,
            "version": version,
            "generated": {"line": line1, "column": column1},
            "original": {
                "source": src_path,
                "line": chosen["orig_line"] + 1,
                "column": chosen["orig_col"] + 1,
            },
            "source_line": (source_text.splitlines()[chosen["orig_line"]]
                            if source_text is not None else None),
        }


class ResolverHandler(http.server.BaseHTTPRequestHandler):
    server_version = "LocalInternalResolver/1.0"
    resolver: Resolver = None  # 由 main 注入

    def log_message(self, fmt: str, *args) -> None:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"{self.address_string()} {fmt % args}\n")

    def _cors(self) -> list[tuple[str, str]]:
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            return [("Access-Control-Allow-Origin", origin),
                    ("Vary", "Origin")]
        return []

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in self._cors():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        for key, value in self._cors():
            self.send_header(key, value)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "60")
        self.end_headers()

    def do_HEAD(self) -> None:
        if urlsplit(self.path).path == "/healthz":
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        if parts.path == "/healthz":
            self._send_json(200, {"ok": True, "service": "internal-resolver"})
            return
        if parts.path != "/resolve":
            self._send_json(404, {"ok": False, "error": "not_found"})
            return
        query = parse_qs(parts.query)
        self._handle(query)

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/resolve":
            self._send_json(404, {"ok": False, "error": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self._send_json(400, {"ok": False, "error": "bad_request",
                                  "message": "Content-Length 非法。"})
            return
        if length < 0 or length > 64 * 1024:
            self._send_json(413, {"ok": False, "error": "payload_too_large"})
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            self._send_json(400, {"ok": False, "error": "bad_json"})
            return
        query = {key: [str(value)] for key, value in payload.items()}
        self._handle(query)

    def _handle(self, query: dict) -> None:
        def first(key: str) -> str | None:
            value = query.get(key)
            return value[0] if value else None

        site = first("site")
        version = first("version")
        line_raw = first("line")
        col_raw = first("column")
        if not site or not version or line_raw is None or col_raw is None:
            self._send_json(400, {"ok": False, "error": "missing_parameters",
                                  "message": "需要 site/version/line/column。"})
            return
        try:
            line = int(line_raw)
            column = int(col_raw)
        except (TypeError, ValueError):
            self._send_json(400, {"ok": False, "error": "bad_request",
                                  "message": "line/column 必须为整数。"})
            return
        status, payload = self.resolver.resolve(site, version, line, column)
        self.log_message("resolve site=%s version=%s line=%s col=%s -> %s",
                         site, version, line, column, status)
        self._send_json(status, payload)


def main() -> int:
    parser = argparse.ArgumentParser(description="本机内部解析服务（合成数据）。")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8061)
    args = parser.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("仅允许绑定本机回环地址。", file=sys.stderr)
        return 2
    for rel in ("generated/internal", "generated/manifests/eligibility_registry.json"):
        if not os.path.exists(os.path.join(ROOT, rel)):
            print("缺少构建产物，请先运行：python3 -I build/build.py", file=sys.stderr)
            return 2

    class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    ResolverHandler.resolver = Resolver()
    with _Server((args.host, args.port), ResolverHandler) as httpd:
        print(f"内部解析服务: http://{args.host}:{args.port}/resolve（仅回环，不提供下载）")
        print(f"审计日志: {LOG_PATH}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n收到中断，退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
