#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
合成资产构建器（纯 Python 标准库，确定性输出，不联网）。

生成与仓库中已交付资产同一模板的 32 款产品 × 2 规格示意图：
  assets/img/pNN-w96.svg    根 width=96  height=72 （缩略态）
  assets/img/pNN-w384.svg   根 width=384 height=288（放大态）
并重建：
  assets/js/products.js      32 条产品元数据（配色与 SVG 一致）
  assets/img/manifest.json   每张图的尺寸/字节数/内容 SHA256

页面运行不依赖本脚本（SVG 已随仓库提供）；本脚本用于可复现重建与核验。
运行：python3 tools/generate_images.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMG_DIR = ROOT / "assets" / "img"
JS_FILE = ROOT / "assets" / "js" / "products.js"

COUNT = 32
# 与手写交付资产一致的 32 色合成调色板
PALETTE = [
    "#e63946", "#f4a261", "#e9c46a", "#8ab17d", "#2a9d8f", "#219ebc",
    "#1d70b8", "#3a5a9e", "#5e60ce", "#7b2cbf", "#9d4edd", "#c9184a",
    "#ff6d00", "#fb8500", "#ffb703", "#80b918", "#52b788", "#06d6a0",
    "#118ab2", "#0077b6", "#03045e", "#3a0ca3", "#7209b7", "#b5179e",
    "#f72585", "#ff4d6d", "#c1121f", "#7f5539", "#6c757d", "#343a40",
    "#006d77", "#e76f51",
]
BAR_WIDTHS = [108, 72, 96, 60, 88, 48]
INK = "#172030"
PAPER = "#f7f9fc"
TINT = "#eef2f7"


def scene_svg(pid: int, color: str) -> str:
    nn = "%02d" % pid
    bars_n = 2 + (pid % 5)  # 每款 2..6 条信息条，图案随编号变化
    bars = []
    for i in range(bars_n):
        fill = color if i % 2 == 0 else INK
        bars.append(
            '<rect x="132" y="%d" width="%d" height="5" fill="%s"/>'
            % (104 + i * 11, BAR_WIDTHS[i], fill)
        )
    bars_xml = "".join(bars)
    return (
        '<rect width="384" height="288" fill="%s"/>'
        '<rect x="8" y="8" width="368" height="272" fill="none" stroke="%s" stroke-width="4"/>'
        '<rect x="12" y="12" width="360" height="44" fill="%s"/>'
        '<text x="24" y="44" font-family="Menlo,Consolas,\'Courier New\',monospace" '
        'font-size="30" font-weight="700" fill="#ffffff">%s</text>'
        '<rect x="300" y="24" width="10" height="20" fill="#ffffff"/>'
        '<rect x="316" y="20" width="10" height="24" fill="#ffffff"/>'
        '<rect x="332" y="28" width="10" height="16" fill="%s"/>'
        '<rect x="104" y="76" width="176" height="148" rx="10" fill="#ffffff" stroke="%s" stroke-width="4"/>'
        '<rect x="120" y="92" width="144" height="78" rx="4" fill="%s" stroke="%s" stroke-width="3"/>'
        % (PAPER, INK, color, nn, TINT, INK, TINT, INK)
        + bars_xml
        + '<circle cx="150" cy="200" r="6" fill="%s"/>'
        '<circle cx="192" cy="200" r="15" fill="%s"/>'
        '<circle cx="192" cy="200" r="5" fill="#ffffff"/>'
        '<circle cx="234" cy="200" r="6" fill="%s"/>'
        '<rect x="104" y="246" width="176" height="2" fill="%s"/>'
        '<rect x="104" y="240" width="2" height="12" fill="%s"/>'
        '<rect x="278" y="240" width="2" height="12" fill="%s"/>'
        '<rect x="12" y="262" width="360" height="10" fill="%s"/>'
        % (INK, color, color, INK, INK, INK, color)
    )


def svg_document(pid: int, size: int) -> str:
    height = 72 if size == 96 else 288
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 384 288">%s</svg>\n'
        % (size, height, scene_svg(pid, PALETTE[pid - 1]))
    )


def write_products_js() -> None:
    colors_js = json.dumps(PALETTE, ensure_ascii=False)
    content = (
        "/* 32 件合成产品元数据；配色与 assets/img/pNN-w{96,384}.svg 一致。\n"
        "   由 tools/generate_images.py 重建；仅用于本地前端功能与性能核验。 */\n"
        "(function () {\n"
        "  'use strict';\n"
        "  var COLORS = " + colors_js + ";\n"
        "  window.PRODUCTS = COLORS.map(function (color, i) {\n"
        "    var index = i + 1;\n"
        "    var id = 'p' + (index < 10 ? '0' + index : String(index));\n"
        "    return { id: id, index: index, name: '示例产品 ' +\n"
        "      (index < 10 ? '0' + index : String(index)), color: color };\n"
        "  });\n"
        "})();\n"
    )
    JS_FILE.write_text(content, encoding="utf-8")


def main() -> int:
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    JS_FILE.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"schema": "feedback-studio/synthetic-product-svg/v1",
                "generator": "tools/generate_images.py", "count": COUNT, "products": []}
    total = 0
    for pid in range(1, COUNT + 1):
        item = {"id": "p%02d" % pid, "index": pid, "name": "示例产品 %02d" % pid,
                "color": PALETTE[pid - 1], "shots": []}
        for size in (96, 384):
            rel = "assets/img/p%02d-w%d.svg" % (pid, size)
            text = svg_document(pid, size)
            path = ROOT / rel
            path.write_text(text, encoding="utf-8")
            data = path.read_bytes()
            total += len(data)
            item["shots"].append({
                "size": size,
                "width": size,
                "height": 72 if size == 96 else 288,
                "file": rel,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        manifest["products"].append(item)
    (IMG_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_products_js()
    print("rebuilt %d products x 2 SVG = %d files, %d bytes total" % (COUNT, COUNT * 2, total))
    print("manifest -> assets/img/manifest.json")
    print("products -> assets/js/products.js")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
