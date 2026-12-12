"""本地核验入口。

运行方式::

    /usr/local/bin/python3 verify.py

它会：
1. 在独立子进程中以隔离模式运行随题参考材料 P09.py，生成多组样本；
2. 用本项目 subtitle.SubtitleDecoder 解码样本，校验事件与参考事件逐项相等；
3. 运行一组手工边界用例（跨片段引用、单次转义、未知名字、悬空引用、
   UTF-8 偏移、非法数值等）；
4. 校验分块喂入与整条喂入的事件等价性。

任一断言失败时以非零状态退出，并打印观测值。
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from subtitle import SubtitleDecoder, decode_text, decode_wire  # noqa: E402

FAILURES: list[str] = []
OBSERVATIONS: list[str] = []


def record(label: str, value: object) -> None:
    OBSERVATIONS.append(f"[{label}] {json.dumps(value, ensure_ascii=False)}")


def check(label: str, got: object, expected: object) -> bool:
    ok = got == expected
    if ok:
        record(label + " OK", got)
    else:
        FAILURES.append(label)
        record(label + " GOT", got)
        record(label + " EXPECTED", expected)
    return ok


def run_reference(records: int, seed: int) -> dict:
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "P09.py"), str(records), str(seed)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def reference_parity() -> None:
    """与 P09.py 真实输出做端到端比对。"""
    for records, seed in [(1, 17), (4, 17), (10, 1), (25, 99), (50, 7), (0, 3)]:
        sample = run_reference(records, seed)
        wire = base64.b64decode(sample["wire_base64"])
        got = decode_wire(wire)
        check(f"P09 parity records={records} seed={seed}", got, sample["events"])

        # 纯文本层面的逐片段校核：参考事件按 end 切分。
        ref_blocks: list[list[str]] = [[]]
        for _offset, event in sample["events"]:
            if event[0] == "end":
                ref_blocks.append([])
            else:
                ref_blocks[-1].append(event[1])
        # 最后一个 end 之后不会再有片段，丢弃尾部空块。
        if ref_blocks and ref_blocks[-1] == []:
            ref_blocks.pop()
        expected_text = "|".join("".join(b) for b in ref_blocks)
        check(f"P09 text records={records} seed={seed}", decode_text(wire), expected_text)


def strip_offsets(events: list[list]) -> list[list]:
    return [ev[1] for ev in events]


def hand_cases() -> None:
    # --- 基本映射（十进制/十六进制/三个名字/未知名字）---
    check("decimal", strip_offsets(decode_wire(b"&#65;|")), [["text", "A"], ["end"]])
    check("hex", strip_offsets(decode_wire("&#x9FA5;|".encode())), [["text", "龥"], ["end"]])
    check("hex-upper-X", strip_offsets(decode_wire(b"&#X41;|")), [["text", "A"], ["end"]])
    check("named", strip_offsets(decode_wire(b"a&amp;b&lt;c&gt;d|")),
          [["text", c] for c in "a&b<c>d"] + [["end"]])
    check("unknown-name", strip_offsets(decode_wire(b"&none;|")),
          [["text", c] for c in "&none;"] + [["end"]])
    check("case-sensitive-name", strip_offsets(decode_wire(b"&AMP;|")),
          [["text", c] for c in "&AMP;"] + [["end"]])

    # --- 单次转义：解码产物不再二次解析 ---
    check("single-pass-double-amp",
          strip_offsets(decode_wire(b"&amp;amp;|")),
          [["text", c] for c in "&amp;"] + [["end"]])
    check("single-pass-amp-lt",
          strip_offsets(decode_wire(b"&amp;lt;|")),
          [["text", c] for c in "&lt;"] + [["end"]])
    check("single-pass-numeric-shape",
          strip_offsets(decode_wire(b"&#38;#65;|")),
          [["text", c] for c in "&#65;"] + [["end"]])

    # --- 引用跨片段拼接：分号抵达的块即可读，不影响前面的片段 ---
    d = SubtitleDecoder()
    p1 = d.feed(b"a&am")
    check("split-named-block1-events", strip_offsets(p1), [["text", "a"]])
    e1 = d.end_block()
    check("split-named-block1-end", strip_offsets(e1), [["end"]])
    p2 = d.feed(b"p;b")
    check("split-named-block2-events", strip_offsets(p2),
          [["text", "&"], ["text", "b"]])
    d.end_block()
    d.finish()
    check("split-named-full", strip_offsets(d.events),
          [["text", "a"], ["end"], ["text", "&"], ["text", "b"], ["end"]])

    d = SubtitleDecoder()
    d.feed(b"&#x9F")
    d.end_block()
    p = d.feed(b"A5;")
    check("split-hex-completion", strip_offsets(p), [["text", "龥"]])
    d.end_block()
    d.finish()
    check("split-hex-full", strip_offsets(d.events),
          [["end"], ["text", "龥"], ["end"]])

    d = SubtitleDecoder()
    d.feed(b"&#6")
    d.end_block()
    p = d.feed(b"5;")
    check("split-decimal-completion", strip_offsets(p), [["text", "A"]])
    d.end_block()
    d.finish()

    # 竖线本身不能终结未完成的引用
    d = SubtitleDecoder()
    d.feed(b"&no")
    d.end_block()
    p = d.feed(b"ne;")
    check("pipe-keeps-candidate", strip_offsets(p),
          [["text", c] for c in "&none;"])
    d.end_block()
    d.finish()

    # --- 流末尾悬空引用按原字面输出 ---
    check("dangling-amp", strip_offsets(decode_wire(b"abc&")),
          [["text", c] for c in "abc&"] + [["end"]])
    check("dangling-numeric", strip_offsets(decode_wire(b"a&#65")),
          [["text", c] for c in "a&#65"] + [["end"]])
    check("dangling-after-pipe",
          strip_offsets(decode_wire(b"ok|&amp")),
          [["text", "o"], ["text", "k"], ["end"],
           ["text", "&"], ["text", "a"], ["text", "m"], ["text", "p"], ["end"]])

    # --- 畸形引用 ---
    check("bad-numeric", strip_offsets(decode_wire(b"&#zz;|")),
          [["text", c] for c in "&#zz;"] + [["end"]])
    check("empty-numeric", strip_offsets(decode_wire(b"&#;|")),
          [["text", c] for c in "&#;"] + [["end"]])
    check("empty-hex", strip_offsets(decode_wire(b"&#x;|")),
          [["text", c] for c in "&#x;"] + [["end"]])
    check("numeric-out-of-range", strip_offsets(decode_wire(b"&#99999999;|")),
          [["text", c] for c in "&#99999999;"] + [["end"]])
    check("numeric-surrogate", strip_offsets(decode_wire(b"&#xD800;|")),
          [["text", c] for c in "&#xD800;"] + [["end"]])
    check("broken-named-space", strip_offsets(decode_wire(b"&am p;|")),
          [["text", c] for c in "&am p;"] + [["end"]])
    check("double-amp", strip_offsets(decode_wire(b"&&amp;|")),
          [["text", "&"], ["text", "&"], ["text", "a"], ["text", "m"],
           ["text", "p"], ["text", ";"], ["end"]])

    # --- 空片段：每个竖线一个 end；空线（无任何片段）无事件 ---
    check("empty-blocks", strip_offsets(decode_wire(b"||")),
          [["end"], ["end"]])
    check("empty-input", decode_wire(b""), [])

    # --- 控制字符与 NUL ---
    check("nul-char", strip_offsets(decode_wire(b"&#0;|")),
          [["text", "\x00"], ["end"]])

    # --- 十六进制大小写数位混排：0x3FA = 1018 = Ϻ ---
    check("hex-mixed-digits", strip_offsets(decode_wire(b"&#x3fA;|")),
          [["text", "Ϻ"], ["end"]])


def offset_cases() -> None:
    """偏移是输入的累计 UTF-8 字节位置（竖线分隔符也占 1 字节）。

    独立字面字符挂自身落定位置；引用组挂组结束位置；end 在竖线之后。
    """
    # &#65; 共 5 个输入字节，分号位置 5；竖线使 end 落在 6。
    check("offset-basic", decode_wire(b"&#65;|"),
          [[5, ["text", "A"]], [6, ["end"]]])

    # 字(3 字节)在位置 3；&#x9FA5; 共 8 字符，分号在累计位置 11。
    check("offset-multibyte", decode_wire("字&#x9FA5;|".encode()),
          [[3, ["text", "字"]], [11, ["text", "龥"]], [12, ["end"]]])

    # 跨片段引用：第一片段 'a' 在位置 1，&am 缓存；竖线后累计到 5；
    # 第二片段 p(6)、;(7) 落定 '&'，紧随的 b 并入同组，组结束于 8。
    d = SubtitleDecoder()
    d.feed(b"a&am")          # 累计 4 字节
    d.end_block()            # 竖线 -> 5
    p = d.feed(b"p;b")       # ; 在 7 落定 &，b 并入，组结束 8
    check("offset-split-block2", p,
          [[8, ["text", "&"]], [8, ["text", "b"]]])
    d.end_block()
    d.finish()
    check("offset-split-full", d.events,
          [[1, ["text", "a"]], [5, ["end"]],
           [8, ["text", "&"]], [8, ["text", "b"]], [9, ["end"]]])

    # 普通文本逐字符推进；end 因竖线再多 1。
    check("offset-cumulative", decode_wire(b"ab|c|"),
          [[1, ["text", "a"]], [2, ["text", "b"]], [3, ["end"]],
           [4, ["text", "c"]], [5, ["end"]]])

    # 悬空引用在 finish 时整体成组，挂当前输入累计位置；补 end 含竖线。
    check("offset-dangling", decode_wire(b"ok|&amp"),
          [[1, ["text", "o"]], [2, ["text", "k"]], [3, ["end"]],
           [7, ["text", "&"]], [7, ["text", "a"]],
           [7, ["text", "m"]], [7, ["text", "p"]], [8, ["end"]]])


def chunking_equivalence() -> None:
    """任意切分喂入与整条喂入得到相同的事件形状与解码文本。

    偏移本身带有“片段末尾”语义，切分方式不同则偏移不同，因此这里
    比较去掉偏移后的事件序列；另外整片段喂入仍在 P09 parity 中做
    带偏移的逐项比对。
    """
    samples = [
        b"&amp;lt;&#65;&#x9FA5;&nope;|&#x9F|A5;|x&am|p;|",
        b"a&am|p;b&#6|5;c|",
        b"&&amp;&gt;|&#xD800;|&#99999999;|",
        b"||&#0;|&X41;|",
    ]
    for wire in samples:
        whole = decode_wire(wire)

        # 按竖线片段，再把每个片段切成 1~2 段喂入
        d = SubtitleDecoder()
        parts = wire.split(b"|")
        if parts[-1] == b"":
            parts.pop()
        for block in parts:
            mid = max(1, len(block) // 2)
            chunks = [block[:mid], block[mid:]] if block[mid:] else [block]
            for chunk in chunks:
                d.feed(chunk)
            d.end_block()
        d.finish()
        check(f"chunk-equivalence {wire!r}",
              strip_offsets(d.events), strip_offsets(whole))


def main() -> int:
    reference_parity()
    hand_cases()
    offset_cases()
    chunking_equivalence()

    print("=== observations ===")
    for line in OBSERVATIONS:
        print(line)
    print("=== summary ===")
    print(f"checks recorded: {len(OBSERVATIONS)}")
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): {FAILURES}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
