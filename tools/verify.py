#!/usr/bin/env python3
"""端到端核验：公开下载逐项核对、脚本真实运行、私有暴露必须为零、
资格差异与数据最小化/性能检查。全部请求只打 127.0.0.1。

运行：python3 -I tools/verify.py
前置：python3 -I build/build.py，且 static_server / resolver_server 已启动。
退出码：0 全部通过；非 0 存在失败。
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEN = os.path.join(ROOT, "generated")
MANIFESTS = os.path.join(GEN, "manifests")
WEBROOT = os.path.join(GEN, "webroot")
INTERNAL = os.path.join(GEN, "internal")
REPORTS = os.path.join(GEN, "reports")

BUNDLE_BUDGET_BYTES = 8192
ASSET_BUDGET_BYTES = 40960
PERF_ROUNDS = 20
PERF_P95_MS = 500.0
PERF_MEAN_MS = 150.0

REQUIRED_SECURITY_HEADERS = [
    "X-Content-Type-Options", "X-Frame-Options",
    "Referrer-Policy", "Cache-Control", "Content-Security-Policy",
]
FORBIDDEN_IN_BUNDLE = [
    "sourceMappingURL", "sourcesContent", "src/math.js",
    "src/greet.js", "src/main.js", ".map",
]

_VLQ_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_VLQ_TABLE = {ch: idx for idx, ch in enumerate(_VLQ_CHARS)}


def _vlq_decode(segment: str) -> list[int]:
    values: list[int] = []
    shift = 0
    num = 0
    for ch in segment:
        digit = _VLQ_TABLE.get(ch)
        if digit is None:
            raise ValueError(f"非法 VLQ 字符: {ch!r}")
        num |= (digit & 0x1F) << shift
        if digit & 0x20:
            shift += 5
            continue
        negative = bool(num & 1)
        num >>= 1
        values.append(-num if negative else num)
        shift, num = 0, 0
    return values


def decode_mappings_local(mappings: str) -> list[list[tuple]]:
    """独立于解析服务的映射解码，返回每行 (gen_col, src, line0, col0) 绝对坐标。"""
    lines: list[list[tuple]] = []
    prev_src = prev_line = prev_col = 0
    for encoded_line in mappings.split(";"):
        segments: list[tuple] = []
        prev_gen = 0
        if encoded_line:
            for raw in encoded_line.split(","):
                fields = _vlq_decode(raw)
                prev_gen += fields[0]
                prev_src += fields[1]
                prev_line += fields[2]
                prev_col += fields[3]
                segments.append((prev_gen, prev_src, prev_line, prev_col))
        lines.append(segments)
    return lines


class Check:
    def __init__(self, group: str, name: str) -> None:
        self.group = group
        self.name = name
        self.ok = False
        self.detail = ""

    def pass_(self, detail: str = "") -> None:
        self.ok = True
        self.detail = detail

    def fail(self, detail: str) -> None:
        self.ok = False
        self.detail = detail

    def as_dict(self) -> dict:
        return {"group": self.group, "name": self.name,
                "ok": self.ok, "detail": self.detail}


class Verifier:
    def __init__(self, static_base: str, resolver_base: str) -> None:
        self.static_base = static_base.rstrip("/")
        self.resolver_base = resolver_base.rstrip("/")
        self.checks: list[Check] = []
        self.private_2xx = 0
        self.private_total = 0
        self.downloads: list[dict] = []

    def check(self, group: str, name: str, condition: bool,
              ok_detail: str, fail_detail: str) -> Check:
        c = Check(group, name)
        (c.pass_ if condition else c.fail)(ok_detail if condition else fail_detail)
        self.checks.append(c)
        return c

    # -- HTTP 基础 -----------------------------------------------------------
    def http(self, url: str, method: str = "GET", headers: dict | None = None,
             data: bytes | None = None, timeout: float = 10.0):
        req = urllib.request.Request(url, data=data, method=method,
                                     headers=headers or {})
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                elapsed = (time.perf_counter() - started) * 1000
                return resp.status, dict(resp.headers), body, elapsed
        except urllib.error.HTTPError as exc:
            body = exc.read()
            elapsed = (time.perf_counter() - started) * 1000
            return exc.code, dict(exc.headers), body, elapsed
        except urllib.error.URLError as exc:
            elapsed = (time.perf_counter() - started) * 1000
            return 0, {}, f"connection error: {exc.reason}".encode("utf-8"), elapsed

    def static(self, path: str, method: str = "GET", headers: dict | None = None):
        return self.http(self.static_base + path, method, headers)

    def resolve(self, params: dict, method: str = "GET",
                origin: str | None = None):
        headers = {"Origin": origin} if origin else {}
        if method == "POST":
            data = json.dumps(params).encode("utf-8")
            headers["Content-Type"] = "application/json"
            return self.http(self.resolver_base + "/resolve", "POST",
                             headers, data)
        query = "&".join(f"{k}={urllib.parse.quote(str(v))}"
                         for k, v in params.items())
        return self.http(self.resolver_base + "/resolve?" + query,
                         "GET", headers)

    # -- 分组 1：公开下载 ----------------------------------------------------
    def group_public_downloads(self, manifest: dict) -> None:
        group = "A 公开下载逐项核对"
        bodies: dict[str, bytes] = {}
        for entry in manifest["entries"]:
            status, hdrs, body, elapsed = self.static(entry["path"])
            bodies[entry["path"]] = body
            self.downloads.append({"path": entry["path"], "status": status,
                                   "bytes": len(body), "elapsed_ms": round(elapsed, 2)})
            self.check(group, f"{entry['path']} 状态 200",
                       status == 200, f"{status} / {elapsed:.1f}ms",
                       f"实际状态 {status}")
            digest = hashlib.sha256(body).hexdigest()
            self.check(group, f"{entry['path']} SHA-256 与清单一致",
                       digest == entry["sha256"], digest,
                       f"清单 {entry['sha256']} 实际 {digest}")
            self.check(group, f"{entry['path']} 字节数与清单一致",
                       len(body) == entry["bytes"], str(len(body)),
                       f"清单 {entry['bytes']} 实际 {len(body)}")
            ctype = hdrs.get("Content-Type", "")
            self.check(group, f"{entry['path']} Content-Type 正确",
                       ctype == entry["content_type"], ctype,
                       f"实际 {ctype!r}")
            missing = [h for h in REQUIRED_SECURITY_HEADERS if h not in hdrs]
            self.check(group, f"{entry['path']} 安全响应头齐全",
                       not missing, "、".join(REQUIRED_SECURITY_HEADERS),
                       f"缺少 {missing}")

        unique = {hashlib.sha256(b).hexdigest() for b in bodies.values()}
        self.check(group, "两站点两版本脚本字节完全相同",
                   len(unique) == 1 and next(iter(unique)) == manifest["bundle_sha256"],
                   f"唯一哈希 {next(iter(unique))}",
                   f"出现 {len(unique)} 种不同内容")

        status, hdrs, body, _ = self.static(manifest["entries"][0]["path"], "HEAD")
        self.check(group, "HEAD 请求可用且不返回响应体",
                   status == 200 and body == b"", f"状态 {status}",
                   f"状态 {status} 响应体 {len(body)} 字节")

        status, _, _, _ = self.static("/sites/")
        self.check(group, "目录列举被禁用（/sites/ 非 2xx）",
                   status != 200, f"状态 {status}", f"状态 {status}（疑似可列举）")

        status, _, body, _ = self.static("/", )
        self.check(group, "浏览器入口 / 可打开",
                   status == 200 and b'id="app"' in body,
                   f"{status}，含 #app 挂载点", f"状态 {status}")
        for asset in ("/dashboard.js", "/dashboard.css",
                      "/data/public_manifest.json",
                      "/data/eligibility_registry.json",
                      "/data/private_probe_manifest.json",
                      "/data/build_meta.json"):
            status, _, body, _ = self.static(asset)
            self.check(group, f"入口依赖 {asset} 可下载",
                       status == 200 and len(body) > 0, f"{status} / {len(body)}B",
                       f"状态 {status}")

    # -- 分组 2：脚本真实运行（正常+边界） -----------------------------------
    def group_runtime(self, manifest: dict, build_meta: dict) -> None:
        group = "B 下载脚本真实运行"
        if not shutil.which("node"):
            self.check(group, "node 运行时可用", False, "", "PATH 中未找到 node")
            return
        tmp = tempfile.mkdtemp(prefix="legacy-bundle-")
        try:
            saved = []
            for idx, entry in enumerate(manifest["entries"]):
                status, _, body, _ = self.static(entry["path"])
                dest = os.path.join(tmp, f"shared-legacy-copy-{idx}.min.js")
                with open(dest, "wb") as fh:
                    fh.write(body)
                saved.append(dest)
                proc = subprocess.run(["node", "--check", dest],
                                      capture_output=True, text=True, timeout=20)
                self.check(group, f"node --check 语法有效：{entry['path']}",
                           proc.returncode == 0, "语法检查通过",
                           proc.stderr.strip() or "非零退出")

            probe = os.path.join(tmp, "probe.js")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("""
var m = require(process.argv[1]);
function stackOf(fn) {
  try { fn(); return null; }
  catch (e) {
    var mm = String(e.stack).match(/shared-legacy[^:]*\\.min\\.js:(\\d+):(\\d+)/);
    return {name: e.name, message: e.message,
            line: mm ? Number(mm[1]) : null,
            column: mm ? Number(mm[2]) : null};
  }
}
var out = {
  normal: {
    add: m.legacyAdd(2, 3),
    greet: m.legacyGreet('world'),
    run: m.legacyRun([4, 5])
  },
  boundary: {
    add: stackOf(function () { m.legacyAdd('x', 1); }),
    greet: stackOf(function () { m.legacyGreet(''); }),
    run: stackOf(function () { m.legacyRun(null); })
  }
};
console.log(JSON.stringify(out));
""")
            proc = subprocess.run(["node", probe, saved[0]],
                                  capture_output=True, text=True, timeout=20,
                                  cwd=tmp)
            self.check(group, "运行探针正常退出并输出 JSON",
                       proc.returncode == 0, "退出码 0",
                       proc.stderr.strip() or f"退出码 {proc.returncode}")
            if proc.returncode != 0:
                return
            out = json.loads(proc.stdout)
            self.check(group, "正常输入 legacyAdd(2,3)=5",
                       out["normal"]["add"] == 5, str(out["normal"]["add"]),
                       str(out["normal"]["add"]))
            self.check(group, "正常输入 legacyGreet('world')",
                       out["normal"]["greet"] == "hello world",
                       out["normal"]["greet"], out["normal"]["greet"])
            self.check(group, "正常输入 legacyRun([4,5]) 组合结果",
                       out["normal"]["run"] == "hello item:9",
                       out["normal"]["run"], out["normal"]["run"])

            key_map = {"add": "legacyAdd 非数字参数 TypeError",
                       "greet": "legacyGreet 空字符串 Error",
                       "run": "legacyRun 非数组 TypeError"}
            for key, marker_name in key_map.items():
                got = out["boundary"][key]
                marker = next(m for m in build_meta["throw_markers"]
                              if m["name"] == marker_name)
                self.check(group, f"边界 {key} 抛出预期错误类型与消息",
                           got is not None and got["name"] in ("TypeError", "Error")
                           and got["message"],
                           f"{got['name']}: {got['message']}",
                           json.dumps(got, ensure_ascii=False))
                line_ok = bool(got) and got["line"] == marker["generated"]["line"]
                # V8 栈列号可能定位到 throw 关键字或其表达式首列，允许相邻 1 列；
                # 行号必须精确，列号仍记录真实栈值作为证据。
                col_delta = abs(got["column"] - marker["generated"]["column"]) \
                    if got and got["column"] is not None else 99
                self.check(group, f"边界 {key} 运行时栈位置等于构建期标记",
                           line_ok and col_delta <= 1,
                           f"运行时 {got['line']}:{got['column']} / 标记 "
                           f"{marker['generated']['line']}:"
                           f"{marker['generated']['column']}（列差 {col_delta}）",
                           f"运行时 {got['line']}:{got['column']} != 标记 "
                           f"{marker['generated']['line']}:"
                           f"{marker['generated']['column']}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # -- 分组 3：私有定位文件公开成功响应数必须为零 --------------------------
    def group_private_exposure(self, probe_manifest: dict) -> None:
        group = "C 私有定位文件公开暴露"
        for section in ("private_probes", "traversal_probes"):
            for item in probe_manifest[section]:
                path = item["path"]
                status, hdrs, body, _ = self.static(path)
                self.private_total += 1
                if 200 <= status < 300:
                    self.private_2xx += 1
                self.check(group, f"{path} 公开响应非 2xx",
                           not (200 <= status < 300),
                           f"状态 {status}（{item['reason']}）",
                           f"出现 {status} 成功响应，私有资料暴露！")
                self.check(group, f"{path} 不泄露 .map 内容类型",
                           "application/json" not in hdrs.get("Content-Type", "")
                           or status >= 400,
                           hdrs.get("Content-Type", ""),
                           hdrs.get("Content-Type", ""))
        self.check(group, "私有定位文件公开成功响应总数为零",
                   self.private_2xx == 0,
                   f"{self.private_2xx}/{self.private_total} 为 2xx",
                   f"{self.private_2xx}/{self.private_total} 为 2xx")

        map_files = glob.glob(os.path.join(WEBROOT, "**", "*.map"),
                              recursive=True)
        self.check(group, "公开根目录物理上不存在任何 .map 文件",
                   not map_files, "递归扫描无 .map",
                   f"发现 {map_files}")
        leaked_dirs = [p for p in ("internal", "debug", "sources")
                       if os.path.exists(os.path.join(WEBROOT, p))]
        self.check(group, "公开根不存在 internal/debug/sources 目录",
                   not leaked_dirs, "无内部目录", f"发现 {leaked_dirs}")

        status, _, body, _ = self.static("/sites/site-alpha/1.4.2/shared-legacy.min.js",
                                         "POST")
        self.check(group, "静态入口拒绝 POST 方法",
                   status == 405, f"状态 {status}", f"状态 {status}")

    # -- 分组 4：资格差异 ----------------------------------------------------
    def group_eligibility(self, build_meta: dict) -> None:
        group = "D 内部解析资格（同内容不继承）"
        status, _, body, _ = self._health()
        self.check(group, "解析服务 /healthz 在线",
                   status == 200, body.decode("utf-8", "replace"),
                   f"状态 {status}")

        # 内部映射字节相同的事实证据
        alpha_map = os.path.join(INTERNAL, "site-alpha", "1.4.2",
                                 "shared-legacy.min.js.map")
        bravo_map = os.path.join(INTERNAL, "site-bravo", "1.4.2",
                                 "shared-legacy.min.js.map")
        alpha_map_bytes = open(alpha_map, "rb").read()
        bravo_map_bytes = open(bravo_map, "rb").read()
        same = hashlib.sha256(alpha_map_bytes).hexdigest() == \
            hashlib.sha256(bravo_map_bytes).hexdigest()
        self.check(group, "两站点内部映射字节完全相同",
                   same, "SHA-256 一致", "SHA-256 不一致")

        # 直接解码内部映射，验证其与构建元数据自洽（不依赖解析服务）
        local_map = json.loads(alpha_map_bytes.decode("utf-8"))
        self.check(group, "内部映射为 Source Map v3 且含 3 个合成源",
                   local_map.get("version") == 3
                   and len(local_map.get("sources", [])) == 3
                   and len(local_map.get("sourcesContent", [])) == 3,
                   "version=3, sources=" + ",".join(local_map.get("sources", [])),
                   "映射结构不符合预期")
        try:
            decoded = decode_mappings_local(local_map["mappings"])
        except (KeyError, TypeError, ValueError) as exc:
            decoded = []
            self.check(group, "本地独立解码全部标记位置与构建元数据一致",
                       False, "", f"映射解码失败：{exc}")
        markers = build_meta["throw_markers"] + build_meta["call_markers"]
        local_ok = 0
        for marker in markers:
            line_idx = marker["generated"]["line"] - 1
            if line_idx >= len(decoded):
                continue
            target_col = marker["generated"]["column"] - 1
            chosen = None
            for seg in decoded[line_idx]:
                if seg[0] <= target_col:
                    chosen = seg
                else:
                    break
            if not chosen:
                continue
            _, src_idx, orig_line0, orig_col0 = chosen
            expect = marker["original"]
            if (local_map["sources"][src_idx] == expect["source"]
                    and orig_line0 + 1 == expect["line"]
                    and orig_col0 + 1 == expect["column"]):
                local_ok += 1
        if decoded:
            self.check(group, "本地独立解码全部标记位置与构建元数据一致",
                       local_ok == len(markers),
                       f"{local_ok}/{len(markers)} 个标记自洽",
                       f"仅 {local_ok}/{len(markers)} 个标记自洽")

        for version in ("1.4.2", "1.4.3"):
            for marker in markers:
                params = {"site": "site-alpha", "version": version,
                          "line": marker["generated"]["line"],
                          "column": marker["generated"]["column"]}
                status, _, body, _ = self.resolve(params)
                ok = False
                detail = f"状态 {status}"
                if status == 200:
                    payload = json.loads(body)
                    orig = payload["original"]
                    expect = marker["original"]
                    ok = (orig["source"] == expect["source"]
                          and orig["line"] == expect["line"]
                          and orig["column"] == expect["column"]
                          and bool(payload.get("source_line")))
                    detail = (f"{orig['source']}:{orig['line']}:{orig['column']} "
                              f"<= {marker['generated']['line']}:"
                              f"{marker['generated']['column']}")
                self.check(group,
                           f"Alpha {version} 可还原「{marker['name']}」",
                           ok, detail, f"{detail} 响应 {body[:160]!r}")

                status_b, _, body_b, _ = self.resolve(
                    {**params, "site": "site-bravo"})
                payload_b = json.loads(body_b) if body_b else {}
                self.check(group,
                           f"Bravo {version} 对同一位置查无结果",
                           status_b == 404 and payload_b.get("error") == "not_found"
                           and "source" not in payload_b,
                           f"404 not_found（{payload_b.get('message', '')}）",
                           f"状态 {status_b} 响应 {body_b[:160]!r}")

        # 未知站点/版本
        for params in (
            {"site": "site-charlie", "version": "1.4.2", "line": 1, "column": 1},
            {"site": "site-alpha", "version": "9.9.9", "line": 1, "column": 1},
        ):
            status, _, body, _ = self.resolve(params)
            self.check(group, f"未知 {params['site']}@{params['version']} → 404",
                       status == 404, body.decode("utf-8", "replace"),
                       f"状态 {status}")

        # 参数边界
        bad_cases = [
            ({"site": "site-alpha", "version": "1.4.2", "line": 0,
              "column": 1}, 400, "line=0"),
            ({"site": "site-alpha", "version": "1.4.2", "line": "x",
              "column": 1}, 400, "line 非整数"),
            ({"site": "site-alpha", "version": "1.4.2"}, 400, "缺参数"),
            ({"site": "site-alpha", "version": "1.4.2", "line": 99,
              "column": 1}, 422, "生成行越界"),
        ]
        for params, expect_status, label in bad_cases:
            status, _, body, _ = self.resolve(params)
            self.check(group, f"边界参数：{label}",
                       status == expect_status,
                       f"{status} {body[:100]!r}",
                       f"期望 {expect_status} 实际 {status}")

        # POST 通道同样遵守资格
        status, _, body, _ = self.resolve(
            {"site": "site-bravo", "version": "1.4.2",
             "line": 1, "column": 40}, method="POST")
        self.check(group, "POST /resolve 对撤回站点同样 404",
                   status == 404, body.decode("utf-8", "replace"),
                   f"状态 {status}")

        # CORS：允许的仪表盘来源有头，陌生来源无头
        _, hdrs_allow, _, _ = self.resolve(
            {"site": "site-alpha", "version": "1.4.2", "line": 1,
             "column": 40}, origin="http://localhost:8000")
        self.check(group, "允许来源返回 CORS 头",
                   hdrs_allow.get("Access-Control-Allow-Origin") ==
                   "http://localhost:8000",
                   hdrs_allow.get("Access-Control-Allow-Origin", ""),
                   "缺少 CORS 头")
        _, hdrs_deny, _, _ = self.resolve(
            {"site": "site-alpha", "version": "1.4.2", "line": 1,
             "column": 40}, origin="http://evil.example.invalid")
        self.check(group, "陌生来源不返回 CORS 头",
                   "Access-Control-Allow-Origin" not in hdrs_deny,
                   "未放行陌生 Origin", hdrs_deny.get("Access-Control-Allow-Origin", ""))

    def _health(self):
        return self.http(self.resolver_base + "/healthz")

    # -- 分组 5：数据最小化 --------------------------------------------------
    def group_minimization(self, manifest: dict) -> None:
        group = "E 防御性数据最小化"
        _, _, bundle, _ = self.static(manifest["entries"][0]["path"])
        text = bundle.decode("utf-8", "replace")
        for token in FORBIDDEN_IN_BUNDLE:
            self.check(group, f"公开脚本不含 {token!r}",
                       token not in text, "未发现", f"发现敏感标记 {token!r}")
        self.check(group, "公开脚本体积预算 ≤ 8KiB",
                   len(bundle) <= BUNDLE_BUDGET_BYTES,
                   f"{len(bundle)}B", f"{len(bundle)}B 超预算")

        for asset in ("/dashboard.js", "/dashboard.css", "/index.html"):
            status, _, body, _ = self.static(asset)
            self.check(group, f"{asset} 体积预算 ≤ 40KiB",
                       status == 200 and len(body) <= ASSET_BUDGET_BYTES,
                       f"{len(body)}B", f"{len(body)}B 超预算或不可下载")

        # 撤回站点的 404 载荷不含任何源码/路径信息
        status, _, body, _ = self.resolve(
            {"site": "site-bravo", "version": "1.4.2", "line": 1, "column": 40})
        leak_tokens = ["src/", "sourcesContent", ".map", "original"]
        leaked = [t for t in leak_tokens if t.encode() in body]
        self.check(group, "撤回响应不含任何定位/源码线索",
                   status == 404 and not leaked,
                   body.decode("utf-8", "replace"), f"泄露 {leaked}")

        # 静态 404 为通用文案
        status, _, body, _ = self.static("/sites/unknown-thing")
        self.check(group, "静态 404 使用通用文案不暴露结构",
                   status == 404 and body.strip() == b"not found",
                   body.decode("utf-8", "replace"), body.decode("utf-8", "replace"))

    # -- 分组 6：本地性能 ----------------------------------------------------
    def group_performance(self, manifest: dict) -> None:
        group = "F 本地性能"
        latencies: list[float] = []
        for _ in range(PERF_ROUNDS):
            for entry in manifest["entries"]:
                _, _, _, elapsed = self.static(entry["path"])
                latencies.append(elapsed)
        ordered = sorted(latencies)
        idx = max(0, int(round(0.95 * len(ordered))) - 1)
        p95 = ordered[idx]
        mean = statistics.mean(latencies)
        self.check(group, f"公开下载 p95 延迟 < {PERF_P95_MS}ms",
                   p95 < PERF_P95_MS, f"p95={p95:.2f}ms（n={len(latencies)}）",
                   f"p95={p95:.2f}ms")
        self.check(group, f"公开下载平均延迟 < {PERF_MEAN_MS}ms",
                   mean < PERF_MEAN_MS, f"mean={mean:.2f}ms",
                   f"mean={mean:.2f}ms")

        resolver_latencies = []
        marker = {"line": 1, "column": 40}
        for _ in range(PERF_ROUNDS):
            _, _, _, elapsed = self.resolve(
                {"site": "site-alpha", "version": "1.4.2", **marker})
            resolver_latencies.append(elapsed)
        r_mean = statistics.mean(resolver_latencies)
        self.check(group, f"内部解析平均延迟 < {PERF_MEAN_MS}ms",
                   r_mean < PERF_MEAN_MS, f"mean={r_mean:.2f}ms",
                   f"mean={r_mean:.2f}ms")

    # -- 主流程 --------------------------------------------------------------
    def run(self) -> int:
        with open(os.path.join(MANIFESTS, "public_manifest.json"),
                  encoding="utf-8") as fh:
            manifest = json.load(fh)
        with open(os.path.join(MANIFESTS, "private_probe_manifest.json"),
                  encoding="utf-8") as fh:
            probe_manifest = json.load(fh)
        with open(os.path.join(MANIFESTS, "build_meta.json"),
                  encoding="utf-8") as fh:
            build_meta = json.load(fh)

        self.group_public_downloads(manifest)
        self.group_runtime(manifest, build_meta)
        self.group_private_exposure(probe_manifest)
        self.group_eligibility(build_meta)
        self.group_minimization(manifest)
        self.group_performance(manifest)

        total = len(self.checks)
        passed = sum(1 for c in self.checks if c.ok)
        failed = total - passed
        report = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "static_base": self.static_base,
            "resolver_base": self.resolver_base,
            "summary": {"total": total, "passed": passed, "failed": failed,
                        "private_2xx": self.private_2xx,
                        "private_probes": self.private_total},
            "downloads": self.downloads,
            "checks": [c.as_dict() for c in self.checks],
        }
        os.makedirs(REPORTS, exist_ok=True)
        with open(os.path.join(REPORTS, "verification_report.json"),
                  "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

        print("=" * 78)
        print(f"核验结果：{passed}/{total} 通过；失败 {failed}；"
              f"私有定位文件公开 2xx 响应数 = {self.private_2xx}"
              f"（探测 {self.private_total} 项）")
        print("=" * 78)
        current_group = None
        for c in self.checks:
            if c.group != current_group:
                current_group = c.group
                print(f"\n[{c.group}]")
            mark = "PASS" if c.ok else "FAIL"
            print(f"  {mark}  {c.name} — {c.detail}")
        print(f"\nJSON 报告：{os.path.join(REPORTS, 'verification_report.json')}")
        return 0 if failed == 0 and self.private_2xx == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="本机端到端核验（仅回环地址）。")
    parser.add_argument("--static-base", default="http://127.0.0.1:8000")
    parser.add_argument("--resolver-base", default="http://127.0.0.1:8061")
    args = parser.parse_args()
    for base in (args.static_base, args.resolver_base):
        host = urllib.parse.urlsplit(base).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            print(f"拒绝非回环地址：{base}", file=sys.stderr)
            return 2
    if not os.path.isdir(GEN):
        print("缺少 generated/，请先运行：python3 -I build/build.py", file=sys.stderr)
        return 2
    return Verifier(args.static_base, args.resolver_base).run()


if __name__ == "__main__":
    raise SystemExit(main())
