"""测试辅助：小位宽下用暴力枚举所有合法前缀集合来独立校验规划器。

只用于 B<=3 的合成小数据（键空间 <= 64），枚举所有完整四叉层前缀的
互不重叠（反链）集合，逐一判断是否覆盖“段内且在矩形中”的全部键，
再独立计算页费用、启动费用与误扫键数，得到全局最优，与规划器对照。
"""

from __future__ import annotations

import itertools

from quadkey_planner.catalog import overlap_length
from quadkey_planner.geometry import count_rectangle_keys
from quadkey_planner.morton import cell_at, decode, encode
from quadkey_planner.planner import build_catalog


def all_prefixes(bits: int):
    """生成 (level, prefix) 全量完整层前缀（不含根，根单独处理）。"""
    for level in range(1, bits + 1):
        for prefix in range(1 << (2 * level)):
            yield level, prefix


def prefixes_are_antichain(bits: int, chosen) -> bool:
    cells = [cell_at(bits, level, prefix) for level, prefix in chosen]
    for i in range(len(cells)):
        for j in range(i + 1, len(cells)):
            a, b = cells[i], cells[j]
            if not (a.hi < b.lo or b.hi < a.lo):
                return False
    return True


def keys_in_segments(bits: int, segments) -> set[int]:
    keys = set()
    for seg in segments:
        for key in range(seg.lo, seg.hi + 1):
            keys.add(key)
    return keys


def keys_in_rectangles(bits: int, rectangles) -> set[int]:
    keys = set()
    n = 1 << bits
    for x in range(n):
        for y in range(n):
            if any(r.contains_point(x, y) for r in rectangles):
                keys.add(encode(x, y))
    return keys


def relevant_prefixes(bits, required_keys):
    """必中键的全部祖先完整层前缀（含根）。

    任何最优计划都可限制在这些前缀内：不覆盖任何必中键的前缀只会增加
    启动费与可能的页费，删去它不影响覆盖性、费用只降不升。
    """
    relevant = {(0, 0)}
    for key in required_keys:
        for level in range(1, bits + 1):
            shift = 2 * (bits - level)
            relevant.add((level, key >> shift))
    return sorted(relevant)


def brute_force_optimal(bits, rectangles, segments, max_prefixes, launch_cost):
    """返回 (最优记录, 必须键集合)。

    根（全键域）扫描用 level=0 的空前缀单元表示，与规划器口径一致。
    只在必中键的祖先前缀集合上枚举互不重叠组合，规模与目录稀疏度匹配。
    """
    catalog = build_catalog(segments)
    seg_keys = keys_in_segments(bits, segments)
    rect_keys = keys_in_rectangles(bits, rectangles)
    required = seg_keys & rect_keys

    universe = relevant_prefixes(bits, required)
    candidates = []
    for size in range(1, max_prefixes + 1):
        for combo in itertools.combinations(universe, size):
            if prefixes_are_antichain(bits, combo):
                candidates.append(combo)

    best = None
    for chosen in candidates:
        covered = set()
        for level, prefix in chosen:
            cell = cell_at(bits, level, prefix)
            covered.update(range(cell.lo, cell.hi + 1))
        if not required.issubset(covered):
            continue
        touched_pages = set()
        possible = 0
        false_keys = 0
        for seg in segments:
            seg_hit = any(
                overlap_length(seg.lo, seg.hi, cell_at(bits, lv, pf).lo,
                               cell_at(bits, lv, pf).hi) > 0
                for lv, pf in chosen
            )
            if seg_hit:
                touched_pages.add(seg.page)
        for key in covered & seg_keys:
            possible += 1
            if key not in rect_keys:
                false_keys += 1
        page_cost = sum(catalog.page_fee[p] for p in touched_pages)
        total = page_cost + len(chosen) * launch_cost
        signature = tuple(sorted(chosen))
        record = (total, false_keys, len(chosen), signature,
                  tuple(sorted(touched_pages)), possible)
        if best is None or record < best:
            best = record
    return best, required
