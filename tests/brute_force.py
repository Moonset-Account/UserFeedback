"""测试辅助：独立暴力枚举器。

与 power_review 的 DP 实现完全独立，直接枚举每个非强制分钟的
开关机/档位选择、初始电量和每次换电的新电池电量，用递归 DFS 求出
可行解集合中缺口内最长连续关机分钟数的真实最小值与最大值。

仅用于小规模合成实例（小电量、短时长）的交叉验证。
"""

from __future__ import annotations

from power_review.model import (
    MODE_STANDBY,
    MODE_WORK,
    POWER_OFF,
    POWER_ON,
    Problem,
)


def brute_force_extrema(p: Problem):
    """返回 (min_longest, max_longest)；不可行时返回 (None, None)。"""

    swaps = {ev.time: ev for ev in p.swaps}
    readings = {rd.time: rd for rd in p.readings}

    best_min: int | None = None
    best_max: int | None = None

    def options_for_minute(t: int, prev_power: str):
        must_on = t in p.required_on
        must_work = t in p.required_work
        opts = []
        if not must_on:
            opts.append((POWER_OFF, POWER_OFF, 0))
        modes = (MODE_WORK,) if must_work else (MODE_WORK, MODE_STANDBY)
        for mode in modes:
            base = p.work_draw if mode == MODE_WORK else p.standby_draw
            boot = p.boot_cost if prev_power == POWER_OFF else 0
            opts.append((POWER_ON, mode, base + boot))
        return opts

    def check_reading(boundary: int, level: int) -> bool:
        rd = readings.get(boundary)
        return rd is None or rd.low <= level <= rd.high

    def dfs(t: int, level: int, power: str, run: int, longest: int):
        nonlocal best_min, best_max

        # 进入边界 t：先处理该边界的换电，再处理读数
        if t in swaps:
            ev = swaps[t]
            for new_level in range(ev.low, ev.high + 1):
                if not check_reading(t, new_level):
                    continue
                dfs_after_event(t, new_level, POWER_OFF, run, longest)
            return

        if not check_reading(t, level):
            return
        dfs_after_event(t, level, power, run, longest)

    def dfs_after_event(t: int, level: int, power: str, run: int, longest: int):
        nonlocal best_min, best_max

        if t == p.horizon:
            best_min = longest if best_min is None else min(best_min, longest)
            best_max = longest if best_max is None else max(best_max, longest)
            return

        for nxt_power, mode, draw in options_for_minute(t, power):
            charged = min(p.capacity, level + p.charge[t])
            new_level = charged - draw
            if new_level < 0:
                continue
            if nxt_power == POWER_OFF:
                new_run = run + 1 if p.in_gap(t) else 0
            else:
                new_run = 0
            new_longest = max(longest, new_run) if p.in_gap(t) else longest
            dfs(t + 1, new_level, nxt_power, new_run, new_longest)

    for level0 in range(p.initial_level_low, p.initial_level_high + 1):
        dfs(0, level0, p.initial_power, 0, 0)

    return best_min, best_max
