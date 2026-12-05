"""供电轨迹复核核心算法。

语义约定（整数电量、逐分钟离散）
--------------------------------
1. 第 t 分钟在边界 t 与 t+1 之间。先处理边界 t 的换电事件，再进行该分钟的
   充放电：先按充电档充电，超过电池上限 C 的多余输入丢弃，再扣除当分钟耗电，
   扣电后电量必须为非负整数，否则该转移不可行。
2. 设备关机时不产生档位耗电，但充电照常进行。
3. 设备从关机变为开机（含换电后首次开机）需要一次额外耗电 ``boot_cost``，
   在开机分钟内与档位耗电一起扣除。
4. 换电在边界发生：换上的电池电量取给定整数闭区间内的任意值，换电后设备
   必然关机。
5. 表头读数在边界处生效；换电与读数在同一边界时，读数约束换电后的新电量。
6. 必须开机 / 必须工作的分钟由 ``required_on`` / ``required_work`` 指定；
   其余分钟（含缺口）可自由选择开关机与工作/待机。
7. 最长连续关机时长只统计完全落在缺口 [gap_start, gap_end] 内的连续关机分钟。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    MODE_STANDBY,
    MODE_WORK,
    POWER_OFF,
    POWER_ON,
    Explanation,
    Problem,
    Reading,
    ReviewResult,
    SwapEvent,
)


# --------------------------------------------------------------------------- #
# 输入校验
# --------------------------------------------------------------------------- #
def _is_int(x: object) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def validate(problem: Problem) -> None:
    """校验输入，非法时抛出 ``ValueError``。"""

    p = problem
    if not _is_int(p.horizon) or p.horizon < 1:
        raise ValueError("horizon 必须为正整数")
    if not _is_int(p.capacity) or p.capacity < 1:
        raise ValueError("capacity 必须为正整数")
    if len(p.charge) != p.horizon or not all(
        _is_int(c) and c >= 0 for c in p.charge
    ):
        raise ValueError("charge 必须是长度等于 horizon 的非负整数序列")
    for name, val in (
        ("work_draw", p.work_draw),
        ("standby_draw", p.standby_draw),
        ("boot_cost", p.boot_cost),
        ("initial_level_low", p.initial_level_low),
        ("initial_level_high", p.initial_level_high),
        ("gap_start", p.gap_start),
        ("gap_end", p.gap_end),
    ):
        if not _is_int(val) or val < 0:
            raise ValueError(f"{name} 必须为非负整数")
    if p.initial_power not in (POWER_ON, POWER_OFF):
        raise ValueError("initial_power 只能是 'on' 或 'off'")
    if not (0 <= p.initial_level_low <= p.initial_level_high <= p.capacity):
        raise ValueError("初始电量区间非法或超出电池上限")
    if not (0 <= p.gap_start <= p.gap_end < p.horizon):
        raise ValueError("缺口区间必须满足 0 <= gap_start <= gap_end < horizon")

    for idx in p.required_on | p.required_work:
        if not _is_int(idx) or not (0 <= idx < p.horizon):
            raise ValueError("required_on / required_work 中的分钟下标越界")
    if not p.required_work <= p.required_on:
        raise ValueError("要求工作的分钟必须同时要求开机")

    seen_swap_times: set[int] = set()
    for ev in p.swaps:
        if not isinstance(ev, SwapEvent):
            raise ValueError("swaps 元素必须是 SwapEvent")
        if not (_is_int(ev.time) and 0 <= ev.time <= p.horizon):
            raise ValueError("换电时刻越界")
        if ev.time in seen_swap_times:
            raise ValueError(f"时刻 {ev.time} 存在重复换电事件")
        seen_swap_times.add(ev.time)
        if not (
            _is_int(ev.low)
            and _is_int(ev.high)
            and 0 <= ev.low <= ev.high <= p.capacity
        ):
            raise ValueError("换电电池电量区间非法或超出电池上限")

    seen_reading_times: set[int] = set()
    for rd in p.readings:
        if not isinstance(rd, Reading):
            raise ValueError("readings 元素必须是 Reading")
        if not (_is_int(rd.time) and 0 <= rd.time <= p.horizon):
            raise ValueError("读数时刻越界")
        if rd.time in seen_reading_times:
            raise ValueError(f"时刻 {rd.time} 存在重复读数")
        seen_reading_times.add(rd.time)
        if not (
            _is_int(rd.low)
            and _is_int(rd.high)
            and 0 <= rd.low <= rd.high <= p.capacity
        ):
            raise ValueError("读数区间非法或超出电池上限")


# --------------------------------------------------------------------------- #
# 索引与逐分钟转移
# --------------------------------------------------------------------------- #
def _index_events(
    p: Problem,
) -> tuple[dict[int, SwapEvent], dict[int, Reading]]:
    return (
        {ev.time: ev for ev in p.swaps},
        {rd.time: rd for rd in p.readings},
    )


def _minute_choices(p: Problem, t: int, prev_power: str):
    """生成第 t 分钟所有合法的 (power, mode, draw) 选择。"""

    must_on = t in p.required_on
    must_work = t in p.required_work

    if not must_on:
        # 关机：无档位耗电、无开机耗电，充电照常
        yield POWER_OFF, POWER_OFF, 0

    modes = (MODE_WORK,) if must_work else (MODE_WORK, MODE_STANDBY)
    for mode in modes:
        base = p.work_draw if mode == MODE_WORK else p.standby_draw
        boot = p.boot_cost if prev_power == POWER_OFF else 0
        yield POWER_ON, mode, base + boot


def _apply_reading_reach(
    reachable: set[tuple[int, str]], rd: Reading
) -> set[tuple[int, str]]:
    return {(lvl, pw) for lvl, pw in reachable if rd.low <= lvl <= rd.high}


def _apply_swap_reach(
    reachable: set[tuple[int, str]], ev: SwapEvent
) -> set[tuple[int, str]]:
    """边界换电：电量换成区间内任意整数，设备强制关机。"""

    nxt: set[tuple[int, str]] = set()
    if reachable:
        for level in range(ev.low, ev.high + 1):
            nxt.add((level, POWER_OFF))
    return nxt


def _reading_fail_msg(rd: Reading) -> str:
    return f"边界 {rd.time} 的读数区间 [{rd.low}, {rd.high}] 无法满足"


# --------------------------------------------------------------------------- #
# 可达性诊断：找出最早无法满足的读数
# --------------------------------------------------------------------------- #
def _reachability(p: Problem) -> tuple[bool, Reading | None, str]:
    """返回 (是否可行, 最早无法满足的读数, 说明)。

    可达层显式保留 (电量, 设备状态) 双键：同一电量下开机与关机对未来的
    开机耗电影响不同，绝不能合并成单一状态。
    """

    swaps_by_time, readings_by_time = _index_events(p)

    layer: set[tuple[int, str]] = {
        (level, p.initial_power)
        for level in range(p.initial_level_low, p.initial_level_high + 1)
    }

    if 0 in swaps_by_time:
        layer = _apply_swap_reach(layer, swaps_by_time[0])
    if 0 in readings_by_time:
        rd = readings_by_time[0]
        new_layer = _apply_reading_reach(layer, rd)
        if not new_layer:
            return False, rd, _reading_fail_msg(rd)
        layer = new_layer

    for t in range(p.horizon):
        nxt: set[tuple[int, str]] = set()
        inp = p.charge[t]
        for level, prev_power in layer:
            for power, _mode, draw in _minute_choices(p, t, prev_power):
                new_level = min(p.capacity, level + inp) - draw
                if new_level < 0:
                    continue
                nxt.add((new_level, power))
        layer = nxt

        boundary = t + 1
        if boundary in swaps_by_time:
            layer = _apply_swap_reach(layer, swaps_by_time[boundary])
        if boundary in readings_by_time:
            rd = readings_by_time[boundary]
            new_layer = _apply_reading_reach(layer, rd)
            if not new_layer:
                return False, rd, _reading_fail_msg(rd)
            layer = new_layer

        if not layer:
            return False, None, f"第 {t} 分钟结束后不存在满足全部约束的电量状态"

    return True, None, "存在满足全部约束的供电轨迹"


# --------------------------------------------------------------------------- #
# 极值动态规划（保留每层历史用于回溯）
# --------------------------------------------------------------------------- #
# 状态键： (level, power, run)
#   level: 当前边界电量
#   power: 当前边界设备状态
#   run:   截至当前边界，缺口内仍在延续的连续关机分钟数
#
# parent 统一为元组，首元素为 kind：
#   ("init",)
#   ("minute", minute_t, prev_level, prev_power, prev_run,
#              power, mode, draw, boot)
#   ("swap",   boundary_b, new_battery_level, prev_state_key, prev_parent)
StateKey = tuple[int, str, int]
Parent = tuple
Layer = dict[StateKey, tuple[int, Parent]]

_KIND = 0
_INIT = "init"
_MINUTE = "minute"
_SWAP = "swap"


@dataclass
class DPTrace:
    # 每个边界一层（该边界换电/读数事件处理后的层），长度 horizon+1
    layers: list[Layer]


def _better(candidate: int, current: int, minimize: bool) -> bool:
    return candidate < current if minimize else candidate > current


def _dp_apply_swap(
    layer: Layer, ev: SwapEvent, boundary: int, minimize: bool
) -> Layer:
    nxt: Layer = {}
    if not layer:
        return nxt
    for state_key, (value, parent) in layer.items():
        for new_level in range(ev.low, ev.high + 1):
            key = (new_level, POWER_OFF, state_key[2])
            payload = (_SWAP, boundary, new_level, state_key, parent)
            old = nxt.get(key)
            # 同一后状态可能来自不同换电前状态，保留极值对应的来源链路
            if old is None or _better(value, old[0], minimize):
                nxt[key] = (value, payload)
    return nxt


def _dp_apply_reading(layer: Layer, rd: Reading) -> Layer:
    return {k: v for k, v in layer.items() if rd.low <= k[0] <= rd.high}


def _value_dp(p: Problem, minimize: bool) -> DPTrace:
    """求每个边界状态下“缺口内最长连续关机分钟数”的最小/最大可达值。"""

    swaps_by_time, readings_by_time = _index_events(p)

    initial: Layer = {}
    for level in range(p.initial_level_low, p.initial_level_high + 1):
        initial[(level, p.initial_power, 0)] = (0, (_INIT,))

    layers: list[Layer] = []
    post = initial
    if 0 in swaps_by_time:
        post = _dp_apply_swap(post, swaps_by_time[0], 0, minimize)
    if 0 in readings_by_time:
        post = _dp_apply_reading(post, readings_by_time[0])
    layers.append(post)

    for t in range(p.horizon):
        layer = layers[t]
        nxt: Layer = {}
        inp = p.charge[t]
        in_gap = p.in_gap(t)
        for (level, prev_power, run), (value, _parent) in layer.items():
            for power, mode, draw in _minute_choices(p, t, prev_power):
                new_level = min(p.capacity, level + inp) - draw
                if new_level < 0:
                    continue
                if power == POWER_OFF:
                    new_run = run + 1 if in_gap else 0
                else:
                    new_run = 0
                new_value = max(value, new_run) if in_gap else value
                key = (new_level, power, new_run)
                boot = prev_power == POWER_OFF and power == POWER_ON
                payload = (
                    _MINUTE,
                    t,
                    level,
                    prev_power,
                    run,
                    power,
                    mode,
                    draw,
                    boot,
                )
                old = nxt.get(key)
                if old is None or _better(new_value, old[0], minimize):
                    nxt[key] = (new_value, payload)

        boundary = t + 1
        post = nxt
        if boundary in swaps_by_time:
            post = _dp_apply_swap(
                post, swaps_by_time[boundary], boundary, minimize
            )
        if boundary in readings_by_time:
            post = _dp_apply_reading(post, readings_by_time[boundary])

        layers.append(post)

    return DPTrace(layers=layers)


# --------------------------------------------------------------------------- #
# 反向重建
# --------------------------------------------------------------------------- #
def _reconstruct(p: Problem, trace: DPTrace, minimize: bool) -> Explanation:
    final_post = trace.layers[p.horizon]
    assert final_post, "可行问题的最终层不应为空"

    best_key: StateKey | None = None
    best_value: int | None = None
    for key, (value, _parent) in final_post.items():
        if best_value is None or _better(value, best_value, minimize):
            best_value = value
            best_key = key
    assert best_key is not None and best_value is not None

    minute_decisions: list[Parent | None] = [None] * p.horizon
    swapped_at: dict[int, int] = {}
    initial_level: int | None = None
    swapped_at_zero = False

    cur_key: StateKey = best_key
    cur_parent: Parent = trace.layers[p.horizon][cur_key][1]

    swaps_by_time, _readings = _index_events(p)

    # 最终边界 T 的换电：其 swap parent 不被任何下游节点引用，先在此消化，
    # 使主循环从换电前状态的 parent（第 T-1 分钟的 minute 链）开始回溯。
    if p.horizon in swaps_by_time and cur_parent[_KIND] == _SWAP:
        (_kind, boundary_b, new_level, prev_key, prev_parent) = cur_parent
        assert boundary_b == p.horizon
        swapped_at[boundary_b] = new_level
        cur_key = prev_key
        cur_parent = prev_parent

    while True:
        kind = cur_parent[_KIND]

        if kind == _INIT:
            initial_level = cur_key[0]
            break

        if kind == _SWAP:
            (_kind, boundary_b, new_level, prev_key, prev_parent) = cur_parent
            swapped_at[boundary_b] = new_level
            if boundary_b == 0:
                swapped_at_zero = True
            cur_key = prev_key
            cur_parent = prev_parent
            continue

        # kind == _MINUTE：该转移的源状态位于边界 minute_t 的 post 层，
        # 从该层取回源状态的 parent 继续向上回溯。
        minute_t = cur_parent[1]
        if not (0 <= minute_t < p.horizon):
            raise AssertionError("回溯得到越界的分钟号")
        minute_decisions[minute_t] = cur_parent
        cur_key = (cur_parent[2], cur_parent[3], cur_parent[4])
        cur_parent = trace.layers[minute_t][cur_key][1]

    assert initial_level is not None
    assert all(d is not None for d in minute_decisions)
    return _simulate_forward(
        p,
        minute_decisions,
        swapped_at,
        initial_level,
        best_value,
        swapped_at_zero,
    )


# --------------------------------------------------------------------------- #
# 正向独立复核
# --------------------------------------------------------------------------- #
def _simulate_forward(
    p: Problem,
    minute_decisions: list[Parent],
    swapped_at: dict[int, int],
    initial_level: int,
    expected_longest: int,
    swapped_at_zero: bool,
) -> Explanation:
    """按重建出的逐分钟决策正向模拟，并独立断言全部约束。"""

    swaps_by_time, readings_by_time = _index_events(p)

    power_seq: list[str] = []
    mode_seq: list[str] = []
    draw_seq: list[int] = []
    boot_seq: list[bool] = []
    before_seq: list[int] = []
    after_seq: list[int] = []
    swapped_flag: list[bool] = []
    # 按边界索引（长度 horizon+1），记录每个换电边界换上的电池电量
    swap_level_seq: list[int | None] = [None] * (p.horizon + 1)

    if swapped_at_zero:
        # 边界 0 换电：初始边界电量即换上的新电池电量，旧电池电量仅用于
        # 证明换电事件可达，不进入轨迹
        level = swapped_at[0]
        prev_power = POWER_OFF
    else:
        level = initial_level
        prev_power = p.initial_power

    if not (0 <= level <= p.capacity):
        raise AssertionError("重建轨迹的初始电量越界")
    if not swapped_at_zero and not (
        p.initial_level_low <= level <= p.initial_level_high
    ):
        raise AssertionError("重建轨迹的初始电量越界")
    _check_reading(readings_by_time, 0, level)

    longest = 0
    run = 0

    for t in range(p.horizon):
        boundary = t
        is_swap = boundary in swaps_by_time
        if is_swap:
            new_battery = swapped_at[boundary]
            ev = swaps_by_time[boundary]
            if not (ev.low <= new_battery <= ev.high):
                raise AssertionError(f"边界 {boundary} 换电电量越界")
            level = new_battery
            prev_power = POWER_OFF
            _check_reading(readings_by_time, boundary, level)

        # 该分钟充放电前的电量
        before_seq.append(level)

        parent = minute_decisions[t]
        power = parent[5]
        mode = parent[6]
        draw = parent[7]
        boot = bool(parent[8])
        if power == POWER_ON:
            expected_boot = prev_power == POWER_OFF
            if boot != expected_boot:
                raise AssertionError(f"第 {t} 分钟开机标记与状态转移不一致")
            base = p.work_draw if mode == MODE_WORK else p.standby_draw
            expected_draw = base + (p.boot_cost if expected_boot else 0)
            if draw != expected_draw:
                raise AssertionError(f"第 {t} 分钟耗电计算错误")
            if t in p.required_work and mode != MODE_WORK:
                raise AssertionError(f"第 {t} 分钟违反必须工作约束")
        else:
            if draw != 0 or boot:
                raise AssertionError(f"第 {t} 分钟关机不应有耗电")
        if t in p.required_on and power != POWER_ON:
            raise AssertionError(f"第 {t} 分钟违反必须开机约束")

        charged = min(p.capacity, level + p.charge[t])
        new_level = charged - draw
        if new_level < 0 or new_level > p.capacity:
            raise AssertionError(f"第 {t} 分钟电量越界")

        power_seq.append(power)
        mode_seq.append(mode)
        draw_seq.append(draw)
        boot_seq.append(boot)
        swapped_flag.append(is_swap)
        if is_swap:
            swap_level_seq[boundary] = swapped_at[boundary]
        after_seq.append(new_level)

        if power == POWER_OFF:
            if p.in_gap(t):
                run += 1
                longest = max(longest, run)
            else:
                run = 0
        else:
            run = 0

        level = new_level
        prev_power = power
        # 换电边界（含最终边界）的读数统一在换电处理后用新电量校验，
        # 因此这里只校验无换电的下一边界读数。
        if t + 1 not in swaps_by_time:
            _check_reading(readings_by_time, t + 1, level)

    # 最终边界 T 上的换电（无对应分钟）：换上新电池并校验该边界读数
    final_boundary = p.horizon
    if final_boundary in swaps_by_time:
        new_battery = swapped_at[final_boundary]
        ev = swaps_by_time[final_boundary]
        if not (ev.low <= new_battery <= ev.high):
            raise AssertionError(f"边界 {final_boundary} 换电电量越界")
        swap_level_seq[final_boundary] = new_battery
        level = new_battery
        _check_reading(readings_by_time, final_boundary, level)

    if longest != expected_longest:
        raise AssertionError("正向复核的最长关机时长与 DP 极值不一致")

    return Explanation(
        longest_off_run=longest,
        power=power_seq,
        mode=mode_seq,
        charge_input=list(p.charge),
        draw=draw_seq,
        boot=boot_seq,
        level_before=before_seq,
        level_after=after_seq,
        swapped=swapped_flag,
        swap_level=swap_level_seq,
    )


def _check_reading(
    readings_by_time: dict[int, Reading], boundary: int, level: int
) -> None:
    rd = readings_by_time.get(boundary)
    if rd is not None and not (rd.low <= level <= rd.high):
        raise AssertionError(
            f"边界 {boundary} 电量 {level} 不满足读数 [{rd.low}, {rd.high}]"
        )


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #
def review(p: Problem) -> ReviewResult:
    """执行供电轨迹复核。"""

    validate(p)
    feasible, bad_reading, reason = _reachability(p)
    if not feasible:
        return ReviewResult(
            feasible=False,
            min_longest_off_run=None,
            max_longest_off_run=None,
            min_explanation=None,
            max_explanation=None,
            earliest_unsatisfiable_reading=bad_reading,
            reason=reason,
        )

    min_trace = _value_dp(p, minimize=True)
    max_trace = _value_dp(p, minimize=False)
    min_explanation = _reconstruct(p, min_trace, minimize=True)
    max_explanation = _reconstruct(p, max_trace, minimize=False)

    if min_explanation.longest_off_run > max_explanation.longest_off_run:
        raise AssertionError("最小极值不应大于最大极值")

    return ReviewResult(
        feasible=True,
        min_longest_off_run=min_explanation.longest_off_run,
        max_longest_off_run=max_explanation.longest_off_run,
        min_explanation=min_explanation,
        max_explanation=max_explanation,
        earliest_unsatisfiable_reading=None,
        reason="可行：已求出缺口内最长连续关机时长的最小值与最大值",
    )
