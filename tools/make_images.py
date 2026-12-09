#!/usr/bin/env python3
"""重新生成全部合成图版 SVG（纯标准库；本仓库已内置生成结果，此脚本仅供再生成）。

公开图版（public/img/）：
  340px 窄栏绿色裁幅：plate-green-340.svg (1x) / plate-green-680.svg (2x)
  700px 宽栏蓝色裁幅：plate-blue-700.svg  (1x) / plate-blue-1400.svg (2x)
内部印前样张（public/internal/）：源站存在但公开页不得引用，品红色。
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PUB = os.path.normpath(os.path.join(HERE, "..", "public"))

GREEN, GREEN_DARK = "#00AA3C", "#009030"
BLUE, BLUE_DARK = "#2850DC", "#1C40B8"
PROOF = "#C800C8"

PLATE = """<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
  <defs>
    <pattern id="p" width="2" height="2" patternUnits="userSpaceOnUse">
      <rect width="2" height="2" fill="{base}"/>
      <rect width="1" height="1" fill="{dark}"/>
      <rect x="1" y="1" width="1" height="1" fill="{dark}"/>
    </pattern>
  </defs>
  <rect width="{w}" height="{h}" fill="url(#p)"/>
  <text x="{tx}" y="{ty}" font-family="monospace" font-size="{fs}" fill="#FFFFFF">{label}</text>
</svg>
"""

PROOF_TMPL = """<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
  <rect width="{w}" height="{h}" fill="{base}"/>
  <text x="{tx}" y="{ty}" font-family="monospace" font-size="{fs}" fill="#FFFFFF">{label}</text>
</svg>
"""


def scale(w):
    return max(8, w // 24), max(12, w // 11), max(12, w // 24)  # tx, ty, font-size


def main():
    jobs = [
        ("img", "plate-green-340.svg", 340, GREEN, GREEN_DARK, "绿 {w}×{h} 窄栏 1x", PLATE),
        ("img", "plate-green-680.svg", 680, GREEN, GREEN_DARK, "绿 {w}×{h} 窄栏 2x", PLATE),
        ("img", "plate-blue-700.svg", 700, BLUE, BLUE_DARK, "蓝 {w}×{h} 宽栏 1x", PLATE),
        ("img", "plate-blue-1400.svg", 1400, BLUE, BLUE_DARK, "蓝 {w}×{h} 宽栏 2x", PLATE),
        ("internal", "proof-340.svg", 340, PROOF, None, "INTERNAL PROOF 340", PROOF_TMPL),
        ("internal", "proof-680.svg", 680, PROOF, None, "INTERNAL PROOF 680", PROOF_TMPL),
        ("internal", "proof-700.svg", 700, PROOF, None, "INTERNAL PROOF 700", PROOF_TMPL),
        ("internal", "proof-1400.svg", 1400, PROOF, None, "INTERNAL PROOF 1400", PROOF_TMPL),
    ]
    for sub, name, w, base, dark, label, tmpl in jobs:
        h = round(w * 0.65)
        tx, ty, fs = scale(w)
        svg = tmpl.format(w=w, h=h, base=base, dark=dark or base,
                          tx=tx, ty=ty, fs=fs, label=label.format(w=w, h=h))
        path = os.path.join(PUB, sub, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
        print(f"written {os.path.relpath(path, PUB)}  {w}x{h}  {base}")


if __name__ == "__main__":
    main()
