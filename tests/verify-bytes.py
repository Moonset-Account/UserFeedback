#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify-bytes.py — 外发字节的独立 Python 核验（仅标准库，不联网安装任何依赖）。

核验对象：
  1. dist/public-print.html            由 scripts/generate-export.mjs 用浏览器同款核心生成
  2. dist/outbound-report.json          打印前/打印后两次扫描报告
  3. dist/fixture-report.json           夹具结构化信息（45 组、保真切分）
  4. js/data.js、index.html             屏幕源侧标记基数（应保留 20 个源标记）
  5. 可选 --check-url http://127.0.0.1:PORT/dist/public-print.html
     对本地静态服务器实际发出的字节做同一套扫描，并与磁盘产物比对 SHA-256。

判定口径（题面）：外发字节中“私密标记”出现次数始终为 0（打印前、打印后均为 0）；
正文强调、段落顺序、已批准署名原样保留；批注组总数为 45。

退出码：0 全部通过；1 存在失败项。
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

# 与 js/markers.js 保持同构的标准私密标记正则（Python 侧独立实现，交叉验证）。
MARKER_RE = re.compile(r"\[\[私密标记:PRIV-[0-9A-Z]{3,}(?:-[0-9A-Z]+)*\]\]")
LABEL = "私密标记"
FORBIDDEN_EN_RE = re.compile(r"private|internal|template|script|secret|marker", re.IGNORECASE)

failures = []
checks_run = 0


def check(name, condition, detail=""):
    global checks_run
    checks_run += 1
    status = "PASS" if condition else "FAIL"
    print(f"  [{status}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(f"{name} {detail}".strip())


def scan_bytes(data: bytes):
    text = data.decode("utf-8", errors="replace")
    markers = MARKER_RE.findall(text)
    return {
        "marker_count": len(markers),
        "label_count": text.count(LABEL),
        "byte_length": len(data),
        "forbidden_en_hits": sorted(set(m.group(0).lower() for m in FORBIDDEN_EN_RE.finditer(text))),
        "has_template_tag": "<template" in text.lower(),
        "has_html_comment": "<!--" in text,
        "has_script_tag": "<script" in text.lower(),
        "text": text,
    }


def load_json(name):
    return json.loads((DIST / name).read_text(encoding="utf-8"))


def verify_export_bytes(data: bytes, label: str, fixture: dict, report: dict):
    print(f"\n== 外发字节核验：{label}（{len(data)} 字节） ==")
    scan = scan_bytes(data)

    check("标准私密标记出现次数 = 0", scan["marker_count"] == 0,
          f"实际 {scan['marker_count']}")
    check("“私密标记”词面出现次数 = 0（题面口径）", scan["label_count"] == 0,
          f"实际 {scan['label_count']}")
    check("无 private/internal/template/script/marker 英文痕迹",
          not scan["forbidden_en_hits"], f"命中 {scan['forbidden_en_hits']}")
    check("不含 <template> 节点", not scan["has_template_tag"])
    check("不含 HTML 注释（可恢复注释面）", not scan["has_html_comment"])
    check("不含 <script> 节点", not scan["has_script_tag"])

    text = scan["text"]

    # ---- 45 组夹具与导出范围 ----
    check("夹具批注组总数 = 45", fixture["totalGroups"] == 45,
          f"实际 {fixture['totalGroups']}")
    check("已批准组数 = 30", fixture["approvedCount"] == 30,
          f"实际 {fixture['approvedCount']}")
    check("内部组数 = 15", fixture["internalCount"] == 15,
          f"实际 {fixture['internalCount']}")

    exported_ids = re.findall(r'data-annotation-id="(A-\d{3})"', text)
    check("导出 HTML 中批注组数 = 已批准数 30", len(exported_ids) == fixture["approvedCount"],
          f"实际 {len(exported_ids)}")
    check("导出组 ID 序列与已批准清单一致", exported_ids == fixture["approvedIds"],
          f"exported={exported_ids[:5]}...")

    for internal_id in fixture["internalIds"]:
        check(f"内部组 {internal_id} 不出现于导出", internal_id not in text)

    # ---- 正文强调与段落顺序原样保留 ----
    cursor = -1
    order_ok = True
    order_detail = ""
    for para in fixture["bodyParagraphs"]:
        expected = para["expectedInlineHtml"]
        at = text.find(expected)
        if at == -1:
            order_ok = False
            order_detail = f"段落 {para['id']} 的渲染 HTML 未逐字出现"
            break
        if at <= cursor:
            order_ok = False
            order_detail = f"段落 {para['id']} 顺序错误"
            break
        cursor = at
    check("正文 5 段渲染 HTML 逐字保留且顺序不变（含 strong/em）", order_ok, order_detail)

    strong_open = text.count("<strong>")
    em_open = text.count("<em>")
    check("导出中 <strong> 数量 = 6（正文强调）", strong_open == 6, f"实际 {strong_open}")
    check("导出中 <em> 数量 = 3（正文强调）", em_open == 3, f"实际 {em_open}")

    for line in fixture["bodySignatureLines"]:
        check(f"正文署名行逐字保留：{line[:24]}…", line in text)

    # ---- 已批准批注署名原样保留 ----
    missing_sig = []
    for item in fixture["approvedSignatures"]:
        needles = [f"署名：{item['signature']}", item["authorRole"], item["signedAt"],
                   item["anchor"], item["body"]]
        if not all(n in text for n in needles):
            missing_sig.append(item["id"])
    check("30 组已批准批注的署名/角色/时间/锚点/正文全部保留", not missing_sig,
          f"缺失 {missing_sig}")

    # ---- 打印前后报告 ----
    check("生成报告 printCyclePass = true", report.get("printCyclePass") is True)
    before = report.get("beforePrint", {})
    after = report.get("afterPrint", {})
    check("报告：打印前 labelCount = 0", before.get("labelCount") == 0,
          f"实际 {before.get('labelCount')}")
    check("报告：打印后 labelCount = 0", after.get("labelCount") == 0,
          f"实际 {after.get('labelCount')}")
    check("报告：打印前 markerCount = 0", before.get("markerCount") == 0)
    check("报告：打印后 markerCount = 0", after.get("markerCount") == 0)
    return scan


def verify_source_baseline(fixture):
    print("\n== 屏幕源侧标记基数（证明标记确实存在于屏幕稿，而非核验空转） ==")
    data_src = (ROOT / "js" / "data.js").read_text(encoding="utf-8")
    shell_src = (ROOT / "index.html").read_text(encoding="utf-8")

    data_markers = len(MARKER_RE.findall(data_src))
    shell_markers = len(MARKER_RE.findall(shell_src))
    expected_data = fixture["sourceMarkerCounts"]["annotationMarkers"] + fixture["sourceMarkerCounts"]["supplementMarkers"]
    expected_shell = fixture["sourceMarkerCounts"]["shellTemplateMarkers"] + fixture["sourceMarkerCounts"]["shellCommentMarkers"]

    check("js/data.js 源标记 = 18（15 批注 + 3 补充区）", data_markers == expected_data,
          f"实际 {data_markers}，期望 {expected_data}")
    check("index.html 源标记 = 2（模板 1 + 注释 1）", shell_markers == expected_shell,
          f"实际 {shell_markers}，期望 {expected_shell}")
    total_source = data_markers + shell_markers
    check("屏幕源侧标记总数 = 20，而导出侧 = 0",
          total_source == 20 and fixture["exportMarkerCount"] == 0,
          f"source={total_source}, export={fixture['exportMarkerCount']}")


def fetch_local_url(url: str):
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(f"安全限制：仅允许核验 localhost URL，收到 {parsed.hostname!r}")
    print(f"\n== HTTP 外发字节核验：{url} ==")
    req = urllib.request.Request(url, headers={"User-Agent": "feedback-studio-local-verify/1.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        if resp.status != 200:
            raise SystemExit(f"HTTP 状态码 {resp.status}")
        return resp.read()


def main():
    parser = argparse.ArgumentParser(description="外发字节私密标记核验")
    parser.add_argument("--check-url", help="可选：对本地静态服务器上的导出 URL 做字节核验")
    args = parser.parse_args()

    if not (DIST / "public-print.html").exists():
        print("未找到 dist/public-print.html，先调用 node scripts/generate-export.mjs 生成…")
        gen = subprocess.run(
            ["node", str(ROOT / "scripts" / "generate-export.mjs")],
            cwd=str(ROOT), check=False,
        )
        if gen.returncode != 0 or not (DIST / "public-print.html").exists():
            print("导出产物生成失败，请先运行：node scripts/generate-export.mjs", file=sys.stderr)
            return 2

    fixture = load_json("fixture-report.json")
    report = load_json("outbound-report.json")
    local_bytes = (DIST / "public-print.html").read_bytes()

    verify_export_bytes(local_bytes, "dist/public-print.html（磁盘产物）", fixture, report)
    verify_source_baseline(fixture)

    if args.check_url:
        try:
            wire_bytes = fetch_local_url(args.check_url)
            wire_scan = scan_bytes(wire_bytes)
            check("HTTP 响应字节标准标记 = 0", wire_scan["marker_count"] == 0,
                  f"实际 {wire_scan['marker_count']}")
            check("HTTP 响应字节词面次数 = 0", wire_scan["label_count"] == 0,
                  f"实际 {wire_scan['label_count']}")
            local_hash = hashlib.sha256(local_bytes).hexdigest()
            wire_hash = hashlib.sha256(wire_bytes).hexdigest()
            check("HTTP 外发字节与磁盘产物 SHA-256 一致", local_hash == wire_hash,
                  f"local={local_hash[:12]} wire={wire_hash[:12]}")
        except Exception as exc:  # noqa: BLE001 - 核验脚本需要把任何抓取失败记为失败
            check(f"HTTP 核验可执行（{args.check_url}）", False, repr(exc))

    print(f"\n========================================")
    print(f"Python 字节核验：{checks_run} 项检查，{len(failures)} 项失败")
    if failures:
        print("失败明细：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("ALL PYTHON BYTE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
