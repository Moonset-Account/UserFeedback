#!/usr/bin/env python3
"""静态核验（无需浏览器）：公开页零内部校样地址、预取与正文同一份图、
图版文件存在且尺寸/颜色与分档一致。

用法：python3 -I tools/verify_static.py
退出码 0 = 全部通过，1 = 有失败项。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PUB = os.path.normpath(os.path.join(HERE, "..", "public"))

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" — " + detail if detail else ""))
    if not ok:
        failures.append(name)


def read_file(rel):
    with open(os.path.join(PUB, rel), encoding="utf-8") as f:
        return f.read()


def get_attr(tag, attr):
    m = re.search(attr + r'\s*=\s*"([^"]*)"', tag)
    return m.group(1) if m else None


# 各图版的期望分档：文件名 -> (宽, 高, 主色, 主色名)
EXPECT = {
    "img/plate-green-340.svg": (340, 221, "#00AA3C", "green"),
    "img/plate-green-680.svg": (680, 442, "#00AA3C", "green"),
    "img/plate-blue-700.svg": (700, 455, "#2850DC", "blue"),
    "img/plate-blue-1400.svg": (1400, 910, "#2850DC", "blue"),
    "internal/proof-340.svg": (340, 221, "#C800C8", "magenta"),
    "internal/proof-680.svg": (680, 442, "#C800C8", "magenta"),
    "internal/proof-700.svg": (700, 455, "#C800C8", "magenta"),
    "internal/proof-1400.svg": (1400, 910, "#C800C8", "magenta"),
}


def main():
    index = read_file("index.html")
    frag = read_file("fragment/content.html")

    # 1) 公开 HTML 零内部校样地址
    bad = re.compile(r"internal|proof|样张|校样", re.I)
    check("index.html 不含内部校样地址", not bad.search(index))
    check("正文片段不含内部校样地址", not bad.search(frag))

    # 2) 恰一个图像预取，且与正文 img 同一份 srcset/sizes
    preloads = [t for t in re.findall(r"<link\b[^>]*>", index)
                if 'rel="preload"' in t and 'as="image"' in t]
    check("页头恰有一个图像 preload", len(preloads) == 1, f"数量={len(preloads)}")
    pre = preloads[0]
    pre_srcset = get_attr(pre, "imagesrcset")
    pre_sizes = get_attr(pre, "imagesizes")
    check("preload 带 imagesrcset/imagesizes", bool(pre_srcset and pre_sizes))
    img_tags = re.findall(r"<img\b[^>]*>", frag)
    check("正文片段含 img", len(img_tags) >= 1)
    img_srcset = get_attr(img_tags[0], "srcset")
    img_sizes = get_attr(img_tags[0], "sizes")
    norm = lambda s: re.sub(r"\s+", " ", s or "").strip()
    check("预取 imagesrcset 与正文 srcset 一致", norm(pre_srcset) == norm(img_srcset))
    check("预取 imagesizes 与正文 sizes 一致", norm(pre_sizes) == norm(img_sizes))
    check("imagesizes 与栏宽分档一致",
          pre_sizes is not None and "768" in pre_sizes
          and "700px" in pre_sizes and "340px" in pre_sizes,
          pre_sizes or "")

    # 3) srcset 候选：四个、全部存在、尺寸/颜色与分档一致、不指向内部
    entries = []
    for part in pre_srcset.split(","):
        url, desc = part.split()
        entries.append((url, int(desc[:-1])))
    check("srcset 恰有四个候选", len(entries) == 4, f"数量={len(entries)}")
    for rel, (w, h, color, cname) in sorted(EXPECT.items()):
        ok = os.path.isfile(os.path.join(PUB, rel))
        check(f"文件存在 {rel}", ok)
        if not ok:
            continue
        svg = read_file(rel)
        tag = re.search(r"<svg\b[^>]*>", svg).group(0)
        check(f"{rel} 尺寸 {w}x{h}",
              get_attr(tag, "width") == str(w) and get_attr(tag, "height") == str(h),
              f'width={get_attr(tag, "width")} height={get_attr(tag, "height")}')
        check(f"{rel} 主色 {cname} {color}", color in svg)
    for url, w in entries:
        rel = url.lstrip("/")
        check(f"srcset 候选 {url} 不指向内部校样", "/internal/" not in url)
        if rel in EXPECT:
            check(f"srcset 描述符 {url} 为 {EXPECT[rel][0]}w", w == EXPECT[rel][0],
                  f"实际 {w}w")
        else:
            check(f"srcset 候选 {url} 在获准清单内", False)

    print()
    if failures:
        print(f"共 {len(failures)} 项失败")
        sys.exit(1)
    print("全部静态核验通过")


if __name__ == "__main__":
    main()
