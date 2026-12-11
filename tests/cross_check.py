#!/usr/bin/env python3
"""独立交叉核验脚本（与 JS 实现相互独立，仅使用标准库）。

核验题面给定样例的字节偏移 -> UTF-16 列映射、样例 JSON 的标记边界与预算。
运行：python3 -I tests/cross_check.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def utf16_code_units(code_point: int) -> int:
    return 2 if code_point >= 0x10000 else 1


def build_index(data: bytes):
    """单趟扫描，返回 (offset->column, column->offset, boundaries, consumed)。"""
    off2col = {}
    col2off = {}
    n = len(data)
    i = 0
    col = 0
    consumed = 0

    def emit(start: int, width: int, size: int):
        nonlocal col, consumed
        off2col[start] = col
        col2off[col] = start
        col += width
        consumed += size

    while i < n:
        b = data[i]
        if b < 0x80:
            emit(i, 1, 1)
            i += 1
            continue
        # 求该先导名义需要的字节数
        if 0xC2 <= b <= 0xDF:
            need, lo, hi = 2, 0x80, 0xBF
        elif b == 0xE0:
            need, lo, hi = 3, 0xA0, 0xBF
        elif b == 0xED:
            need, lo, hi = 3, 0x80, 0x9F
        elif 0xE1 <= b <= 0xEF:
            need, lo, hi = 3, 0x80, 0xBF
        elif b == 0xF0:
            need, lo, hi = 4, 0x90, 0xBF
        elif b == 0xF4:
            need, lo, hi = 4, 0x80, 0x8F
        elif 0xF1 <= b <= 0xF3:
            need, lo, hi = 4, 0x80, 0xBF
        else:
            emit(i, 1, 1)  # 非法/孤立先导 -> U+FFFD 宽度 1
            i += 1
            continue

        cont = data[i + 1:i + need]
        valid_so_far = True
        for k, cb in enumerate(cont):
            clo, chi = (lo, hi) if k == 0 else (0x80, 0xBF)
            if not (clo <= cb <= chi):
                valid_so_far = False
                break
        if len(cont) < need - 1:
            # 行尾截断：先导 + 已读部分整体一个 U+FFFD
            size = 1 + len(cont)
            emit(i, 1, size)
            i += size
        elif not valid_so_far:
            # 超界：先导 + 此前合法续字节一个 U+FFFD，失败字节留给下一轮
            size = 1 + k
            emit(i, 1, size)
            i += size
        else:
            cp = 0
            if need == 2:
                cp = (b & 0x1F) << 6 | (cont[0] & 0x3F)
            elif need == 3:
                cp = (b & 0x0F) << 12 | (cont[0] & 0x3F) << 6 | (cont[1] & 0x3F)
            else:
                cp = ((b & 0x07) << 18 | (cont[0] & 0x3F) << 12
                      | (cont[1] & 0x3F) << 6 | (cont[2] & 0x3F))
            emit(i, utf16_code_units(cp), need)
            i += need

    off2col[n] = col
    col2off[col] = n
    return off2col, col2off, set(off2col), consumed


def main() -> int:
    failures = []

    # 1. 题面样例：A 🙂 e U+0301 #
    sample = bytes([65, 240, 159, 153, 130, 101, 204, 129, 35])
    off2col, col2off, boundaries, consumed = build_index(sample)
    checks = [
        ("样例长度 9 字节", len(sample) == 9),
        ("偏移8 -> 列5", off2col.get(8) == 5),
        ("偏移0 -> 列0", off2col.get(0) == 0),
        ("列5 -> 偏移8", col2off.get(5) == 8),
        ("代理对后项列2无边界", 2 not in col2off),
        ("单次消费=9", consumed == 9),
        ("重音起点偏移6->列4", off2col.get(6) == 4),
    ]
    for name, ok in checks:
        print(f"  {'✓' if ok else '✗'} {name}")
        if not ok:
            failures.append(name)

    # 2. 样例 JSON 中所有标记都在边界上，且预算精确
    doc = json.loads((ROOT / "data" / "samples.json").read_text(encoding="utf-8"))
    total_len = 0
    total_consumed = 0
    for draft in doc["drafts"]:
        if "hex" in draft:
            raw = bytes(draft["hex"])
        else:
            raw = draft["text"].encode("utf-8")
        o2c, _, bnd, used = build_index(raw)
        total_len += len(raw)
        total_consumed += used
        for m in draft.get("markers", []):
            ok = m["offset"] in bnd
            print(f"  {'✓' if ok else '✗'} {draft['id']}/{m['id']} 偏移{m['offset']} 落在字符边界")
            if not ok:
                failures.append(f"{draft['id']}/{m['id']}")
        # A-001 题面断言
        if draft["id"] == "A-001":
            ok = o2c.get(8) == 5 and o2c.get(0) == 0
            print(f"  {'✓' if ok else '✗'} A-001 题面观测 (8->5, 0->0)")
            if not ok:
                failures.append("A-001 题面观测")

    budget_ok = total_consumed == total_len
    print(f"  {'✓' if budget_ok else '✗'} 全库预算：消费{total_consumed} == 行长{total_len}")
    if not budget_ok:
        failures.append("预算")

    # 3. 随机字节流：与 Python 自身 UTF-8 替换解码对照列数
    import random
    rnd = random.Random(0x2F6E2B1)
    mism = 0
    for _ in range(200):
        raw = bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 81)))
        o2c, _, _, used = build_index(raw)
        py_text = raw.decode("utf-8", errors="replace")
        # Python 字符串长度即 UTF-16 码元数（BMP 外字符 len 计 1，需折算）
        py_utf16 = sum(utf16_code_units(ord(ch)) for ch in py_text)
        max_col = max(o2c.values())
        if max_col != py_utf16 or used != len(raw):
            mism += 1
    ok = mism == 0
    print(f"  {'✓' if ok else '✗'} 200 组随机流：UTF-16 列数与 Python 替换解码一致（不一致 {mism} 组）")
    if not ok:
        failures.append("随机流")

    print(f"\n独立交叉核验：{'全部通过' if not failures else '失败 ' + str(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
