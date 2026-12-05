"""测试辅助：对返回的 Explanation 做独立正向校验。

不调用被测库内部的 _simulate_forward，而是从 Explanation 的公开序列
重新推演一遍，验证所有题面约束都成立。
"""

from __future__ import annotations

from power_review.model import (
    MODE_WORK,
    POWER_OFF,
    POWER_ON,
    Explanation,
    Problem,
)


def validate_explanation(p: Problem, ex: Explanation, expected_longest: int) -> None:
    assert len(ex.power) == p.horizon
    assert len(ex.level_before) == p.horizon
    assert len(ex.level_after) == p.horizon
    assert len(ex.swap_level) == p.horizon + 1

    swaps = {ev.time: ev for ev in p.swaps}
    readings = {rd.time: rd for rd in p.readings}

    # 初始边界
    if 0 in swaps:
        level = ex.swap_level[0]
        prev_power = POWER_OFF
        assert swaps[0].low <= level <= swaps[0].high
    else:
        level = ex.level_before[0]
        prev_power = p.initial_power
        assert p.initial_level_low <= level <= p.initial_level_high
    rd = readings.get(0)
    assert rd is None or rd.low <= level <= rd.high

    longest = 0
    run = 0

    for t in range(p.horizon):
        boundary = t
        if boundary in swaps:
            level = ex.swap_level[boundary]
            assert swaps[boundary].low <= level <= swaps[boundary].high
            assert ex.swapped[t]
            prev_power = POWER_OFF
        else:
            assert not ex.swapped[t]

        assert ex.level_before[t] == level
        power = ex.power[t]

        if power == POWER_ON:
            base = p.work_draw if ex.mode[t] == MODE_WORK else p.standby_draw
            expect_boot = prev_power == POWER_OFF
            assert ex.boot[t] == expect_boot
            assert ex.draw[t] == base + (p.boot_cost if expect_boot else 0)
            assert t not in p.required_on or True
            if t in p.required_work:
                assert ex.mode[t] == MODE_WORK
        else:
            assert ex.draw[t] == 0 and not ex.boot[t]
        if t in p.required_on:
            assert power == POWER_ON

        charged = min(p.capacity, level + p.charge[t])
        new_level = charged - ex.draw[t]
        assert 0 <= new_level <= p.capacity
        assert ex.level_after[t] == new_level

        if power == POWER_OFF and p.in_gap(t):
            run += 1
            longest = max(longest, run)
        elif power == POWER_OFF:
            run = 0
        else:
            run = 0

        level = new_level
        prev_power = power

        if t + 1 not in swaps:
            rd = readings.get(t + 1)
            assert rd is None or rd.low <= level <= rd.high

    # 最终边界换电
    if p.horizon in swaps:
        nb = ex.swap_level[p.horizon]
        assert swaps[p.horizon].low <= nb <= swaps[p.horizon].high
        rd = readings.get(p.horizon)
        assert rd is None or rd.low <= nb <= rd.high

    assert ex.longest_off_run == longest == expected_longest
