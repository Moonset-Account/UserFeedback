"""测试专用：小规模穷举参考实现。

与生产求解器完全独立：直接枚举所有合法槽位编码序列，
逐一判断每条到达记录能否回放，取 (供应量, 字典序) 最优。
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from orchestrator import (
    PAUSE_LABEL,
    ArrivalRecord,
    Block,
    TierConfig,
    Timetable,
    _normalize_record,
    can_replay,
)


def _parse_sequence(
    seq: Sequence[str],
    tier_capacity: dict,
    switch_pause: int,
) -> Optional[Tuple[Tuple[Block, ...], Tuple[str, ...]]]:
    """把槽位序列解析成时间表；非法结构返回 None。

    同档位相邻块在编码上形成长度为容量整数倍的连续 run，
    解析时按容量切回多个块。
    """

    if not seq:
        return (), ()
    if seq[0] == PAUSE_LABEL or seq[-1] == PAUSE_LABEL:
        return None

    blocks: List[Block] = []
    i = 0
    while i < len(seq):
        label = seq[i]
        if label == PAUSE_LABEL:
            return None
        j = i
        while j < len(seq) and seq[j] == label:
            j += 1
        run_len = j - i
        cap = tier_capacity[label]
        if run_len % cap != 0:
            return None
        for offset in range(0, run_len, cap):
            start = i + offset
            blocks.append(Block(label, cap, start, start + cap - 1))
        if j < len(seq):
            if seq[j] != PAUSE_LABEL:
                # 零长度停顿：switch_pause=0 时异档位块可直接相邻。
                if switch_pause == 0 and seq[j] != label:
                    i = j
                    continue
                # 同档位 run 已在上面按容量切块，这里不应再遇到同标签。
                return None
            k = j
            while k < len(seq) and seq[k] == PAUSE_LABEL:
                k += 1
            if k - j != switch_pause or k == len(seq):
                return None
            if seq[k] == label:
                return None
            i = k
        else:
            i = j
    return tuple(blocks), tuple(seq)


def brute_force_solve(
    tiers: Sequence[TierConfig],
    records: Sequence[ArrivalRecord],
    wait_limit: int,
    switch_pause: int,
    max_len: Optional[int] = None,
    max_provisioned: Optional[int] = None,
) -> Optional[Tuple[int, Tuple[str, ...]]]:
    """返回 ``(供应量, 槽位编码)``；不可行返回 None。

    必须显式给出 ``max_len`` 或 ``max_provisioned`` 之一以限定搜索空间。
    """

    tier_capacity = {t.name: t.capacity for t in tiers}
    names = [t.name for t in tiers]
    normalized = [_normalize_record(r, wait_limit) for r in records]

    if max_len is None:
        if max_provisioned is None:
            raise ValueError("必须提供 max_len 或 max_provisioned")
        min_cap = min(tier_capacity.values())
        # 供应量上限内，块数最多为全用最小容量块的情形。
        max_blocks = max(1, (max_provisioned + min_cap - 1) // min_cap)
        # 每两块之间至多 switch_pause 个停顿。
        max_len = max_provisioned + (max_blocks - 1) * switch_pause + min_cap

    best: Optional[Tuple[int, Tuple[str, ...]]] = None

    def evaluate(seq: List[str]) -> None:
        nonlocal best
        parsed = _parse_sequence(seq, tier_capacity, switch_pause)
        if parsed is None:
            return
        blocks, codes = parsed
        timetable = Timetable(blocks, codes, switch_pause)
        if any(can_replay(gs, timetable) is None for gs in normalized):
            return
        provisioned = sum(b.capacity for b in blocks)
        candidate = (provisioned, codes)
        if best is None or candidate < best:
            best = candidate

    def dfs(seq: List[str], last_label: Optional[str]) -> None:
        evaluate(seq)
        if len(seq) >= max_len:
            return
        for name in names:
            cap = tier_capacity[name]
            if name == last_label:
                # 同档位相邻块之间没有停顿。
                if len(seq) + cap <= max_len:
                    seq.extend([name] * cap)
                    dfs(seq, name)
                    del seq[len(seq) - cap:]
                continue
            pause_room = len(seq) + switch_pause if seq else len(seq)
            if seq and switch_pause > 0 and pause_room + cap > max_len:
                continue
            if seq and switch_pause == 0 and len(seq) + cap > max_len:
                continue
            if not seq and cap > max_len:
                continue
            if seq:
                seq.extend([PAUSE_LABEL] * switch_pause)
            seq.extend([name] * cap)
            dfs(seq, name)
            del seq[len(seq) - cap:]
            if seq:
                del seq[len(seq) - switch_pause:]

    dfs([], None)
    return best
