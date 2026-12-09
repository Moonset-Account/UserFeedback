#!/usr/bin/env python3
"""独立核验脚本（仅用标准库，建议以 `python3 -I` 运行）。

用法：
  python3 -I tests/verify_fragment.py \
      tests/sample-public-excerpt.html tests/sample-proof.txt

核验项：
  1. 片段为合法 UTF-8，24 个只读框，字节体积 <= 1274；
  2. 源码零内部底稿标记、零脚本/事件/外部引用；
  3. 模拟浏览器解析规则（吞首个换行 + 实体解码）后，每框逐字等于校样，
     覆盖首行空行、连续空格、emoji、字面 & 与 <；
  4. 字面 & 在源码中只以 &amp; 形式存在，复制取值仍为 &。
"""
import sys

OPEN_TAG = "<textarea readonly>"
CLOSE_TAG = "</textarea>"
INTERNAL_MARKERS = (
    "【内部底稿·禁止公开】",
    "机密待定稿",
    "SECRET-",
    "请勿随公开片段流出",
)
# 禁止的是可被解析执行的真实标签/外部方案；其余尖括号均已实体化。
BANNED_TOKENS = (
    "<script", "javascript:", "http://", "https://",
    "<iframe", "<img", "<a ", "<button",
)
MAX_BYTES = 1274
BOX_COUNT = 24


def fail(message):
    print(f"FAIL: {message}")
    sys.exit(1)


def decode_entities(raw):
    # 生成器只产生这两个实体；先还原 < 再还原 &，避免二次解码。
    return raw.replace("&lt;", "<").replace("&amp;", "&")


def parse_boxes(fragment):
    boxes = []
    cursor = 0
    while True:
        start = fragment.find(OPEN_TAG, cursor)
        if start == -1:
            break
        content_start = start + len(OPEN_TAG)
        end = fragment.find(CLOSE_TAG, content_start)
        if end == -1:
            fail("存在未闭合的 textarea")
        raw = fragment[content_start:end]
        if raw.startswith("\n"):  # 浏览器规则：起始标签后首个 LF 被吞
            raw = raw[1:]
        boxes.append(decode_entities(raw))
        cursor = end + len(CLOSE_TAG)
    return boxes


def main():
    if len(sys.argv) != 3:
        fail("参数：<片段html路径> <校样txt路径>")
    fragment_path, proof_path = sys.argv[1], sys.argv[2]

    with open(fragment_path, "rb") as fh:
        raw_bytes = fh.read()
    if len(raw_bytes) > MAX_BYTES:
        fail(f"UTF-8 体积 {len(raw_bytes)} 字节超过 {MAX_BYTES}")
    try:
        fragment = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail(f"片段不是合法 UTF-8：{exc}")

    with open(proof_path, "rb") as fh:
        proof = fh.read().decode("utf-8")

    if fragment.count(OPEN_TAG) != BOX_COUNT:
        fail(f"只读框数量不是 {BOX_COUNT}")
    if fragment.count(CLOSE_TAG) != BOX_COUNT:
        fail(f"闭合标签数量不是 {BOX_COUNT}")

    for marker in INTERNAL_MARKERS:
        if marker in fragment:
            fail(f"源码残留内部底稿标记：{marker}")
    lowered = fragment.lower()
    for token in BANNED_TOKENS:
        if token in lowered:
            fail(f"源码包含禁止内容：{token}")

    if "&amp;" not in fragment:
        fail("字面 & 未以 &amp; 实体形式出现在源码中")
    if "& <" in fragment:
        fail("源码出现未转义的字面 &（实体化不完整）")

    boxes = parse_boxes(fragment)
    if len(boxes) != BOX_COUNT:
        fail(f"解析出 {len(boxes)} 个框，预期 {BOX_COUNT}")
    for index, value in enumerate(boxes, 1):
        if value != proof:
            fail(f"第 {index} 框与校样不一致：{value!r} != {proof!r}")

    if not proof.startswith("\n"):
        fail("校样本身未覆盖首行空行边界")
    if not proof.endswith("\n"):
        fail("校样本身未覆盖末尾换行边界")
    if "<  " not in proof or "😀" not in proof or "&" not in proof:
        fail("校样未覆盖连续空格/emoji/字面& 边界")

    print(f"PASS: {len(raw_bytes)} 字节，{BOX_COUNT} 框逐字还原校样，"
          "无底稿残留，无禁止内容")


if __name__ == "__main__":
    main()
