"""合成场景：链式事件规则、串行参考执行与轨迹构造。

所有数据均为本地合成，不涉及任何真实目标。
"""

from __future__ import annotations

import copy
import heapq
from dataclasses import dataclass
from typing import Any

from .kernel import (
    Derived,
    Deliver,
    Effect,
    Message,
    OutputTemplate,
    Send,
    Synchronize,
)


# ---------------------------------------------------------------------------
# 纯函数链式事件规则
# ---------------------------------------------------------------------------


def chain_rule(n_partitions: int):
    """构造一条 ``n_partitions`` 个分区的链式纯函数规则。

    分区状态::

        {"acc": int, "log": [(time, mid, content), ...]}

    规则行为（完全由输入决定，不修改入参）：

    * 把消息 content 累加进 ``acc``，并在 ``log`` 记录一条；
    * 产生外部输出 ``out-<mid>``，内容为新的 ``acc``，效果时刻等于事件时刻；
    * 非末端分区把消息以 ``<mid>.p<dst+1>`` 的稳定身份、``time+1`` 的
      逻辑时刻转发给下一分区，内容同样为新的 ``acc``。

    因此较早的迟到事件一旦改变累加值，整条链路重演后的派生内容都会不同，
    但稳定身份保持不变，只能靠实例号区分新旧实例。
    """

    def rule(state: dict[str, Any], msg: Message) -> Effect:
        new_state = {
            "acc": state["acc"] + int(msg.content),
            "log": list(state["log"]) + [(msg.time, msg.mid, int(msg.content))],
        }
        outputs = (
            OutputTemplate(
                oid=f"out-{msg.mid}",
                time=msg.time,
                content=new_state["acc"],
            ),
        )
        derived: tuple[Derived, ...] = ()
        if msg.dst < n_partitions - 1:
            derived = (
                Derived(
                    mid=f"{msg.mid}.p{msg.dst + 1}",
                    time=msg.time + 1,
                    dst=msg.dst + 1,
                    content=new_state["acc"],
                ),
            )
        return Effect(state=new_state, derived=derived, outputs=outputs)

    return rule


def initial_states(n_partitions: int) -> dict[int, dict[str, Any]]:
    return {pid: {"acc": 0, "log": []} for pid in range(n_partitions)}


# ---------------------------------------------------------------------------
# 串行参考执行：全局按 (逻辑时刻, 稳定身份) 排序，无回滚、无反消息
# ---------------------------------------------------------------------------


@dataclass
class SerialResult:
    states: dict[int, Any]
    # 逐条外部输出：(time, oid, content, partition)，按 (time, oid, partition) 排序
    outputs: list[tuple[int, str, Any, int]]
    # 各分区处理顺序：[(partition, time, mid, content), ...]
    process_order: list[tuple[int, int, str, Any]]


def serial_execute(
    initial: dict[int, Any],
    rule,
    seeds: list[Message],
) -> SerialResult:
    """按 ``(time, mid)`` 全序串行执行，作为乐观内核的正确性参考。"""
    states = {pid: copy.deepcopy(s) for pid, s in initial.items()}
    heap: list[tuple[Any, ...]] = []
    tie = 0
    for msg in seeds:
        if msg.is_anti:
            raise ValueError("串行参考执行只接受正消息种子")
        heapq.heappush(heap, (msg.time, msg.mid, tie, msg))
        tie += 1

    outputs: list[tuple[int, str, Any, int]] = []
    process_order: list[tuple[int, int, str, Any]] = []
    instance_counters: dict[int, int] = {}

    while heap:
        _t, _m, _seq, msg = heapq.heappop(heap)
        pid = msg.dst
        effect = rule(states[pid], msg)
        states[pid] = effect.state
        process_order.append((pid, msg.time, msg.mid, copy.deepcopy(msg.content)))
        for tpl in effect.outputs:
            outputs.append((tpl.time, tpl.oid, copy.deepcopy(tpl.content), pid))
        for d in effect.derived:
            inst = instance_counters.get(pid, 0) + 1
            instance_counters[pid] = inst
            out = Message(
                mid=d.mid, time=d.time, src=pid, dst=d.dst,
                content=copy.deepcopy(d.content), instance=inst,
            )
            heapq.heappush(heap, (out.time, out.mid, tie, out))
            tie += 1

    outputs.sort(key=lambda o: (o[0], o[1], o[3]))
    return SerialResult(states=states, outputs=outputs, process_order=process_order)


# ---------------------------------------------------------------------------
# 乐观内核投影：用于与串行结果逐条比对
# ---------------------------------------------------------------------------


def committed_projection(kernel) -> tuple[dict[int, Any], list[tuple[Any, ...]]]:
    """返回（最终状态, 已提交输出）；输出按 (time, oid, partition) 排序。

    输出元组为 ``(time, oid, content, partition)``，与 :func:`serial_execute`
    的口径一致（实例号不参与比对，实例区分由专门断言覆盖）。
    """
    states = kernel.states()
    outputs = sorted(
        (
            (o.time, o.oid, copy.deepcopy(o.content), o.partition)
            for o in kernel.committed()
        ),
        key=lambda o: (o[0], o[1], o[3]),
    )
    return states, outputs


def assert_matches_serial(testcase, kernel, initial, rule, seeds) -> None:
    """最终状态与外部输出逐条比对串行参考执行。"""
    ref = serial_execute(initial, rule, seeds)
    states, outputs = committed_projection(kernel)
    testcase.assertEqual(states, ref.states, "最终分区状态与串行执行不一致")
    testcase.assertEqual(len(outputs), len(ref.outputs), "外部输出条数不一致")
    for got, want in zip(outputs, ref.outputs):
        testcase.assertEqual(got, want, "外部输出逐条比对失败")


# ---------------------------------------------------------------------------
# 短轨迹构造
# ---------------------------------------------------------------------------


def cascade_scenario():
    """三级连锁回滚场景（4 分区）。

    返回 ``(initial, rule, seeds, trace)``。轨迹分两段构造：先让
    p0→p1→p2→p3 整链乐观推进，再向 p0 注入更早的 straggler，
    触发 p0 回滚并把撤销沿链路连锁传播三级；每一级重演后派生内容
    改变而身份不变、实例号递增。
    """
    n = 4
    initial = initial_states(n)
    rule = chain_rule(n)
    a = Message(mid="a", time=1, src=None, dst=0, content=10)
    s = Message(mid="s", time=0, src=None, dst=0, content=100)
    seeds = [a, s]

    trace: list[Any] = [
        Send(a),
        Deliver("a", 0),
        Deliver("a.p1", 1),
        Deliver("a.p1.p2", 1),
        Deliver("a.p1.p2.p3", 1),
        # 较早的远端事件迟到：p0 回滚，在途新增 a.p1#1 反消息、
        # straggler 派生 s.p1#2 与重演新实例 a.p1#3
        Send(s),
        Deliver("s", 0),
        # straggler 派生链沿分区推进；每条都严格早于各分区已处理事件，
        # 于是 p1/p2/p3 各再发生一次本地 straggler 回滚（共 4 次）
        Deliver("s.p1", 2),
        Deliver("s.p1.p2", 2),
        Deliver("s.p1.p2.p3", 2),
        # 至此在途累积了新旧两代正反消息。先集中投递全部反消息，
        # 触发三级连锁回滚（p1→p2→p3，共 3 次），每级反消息与原消息湮灭
        Deliver("a.p1", 1, is_anti=True),
        Deliver("a.p1.p2", 1, is_anti=True),
        Deliver("a.p1.p2", 3, is_anti=True),
        Deliver("a.p1.p2.p3", 1, is_anti=True),
        Deliver("a.p1.p2.p3", 3, is_anti=True),
        # 再按链路投递重演后的新实例，内容已改变而身份不变、实例号递增
        Deliver("a.p1", 3),
        Deliver("a.p1.p2", 3),
        Deliver("a.p1.p2", 4),
        Deliver("a.p1.p2.p3", 3),
        Deliver("a.p1.p2.p3", 4),
        # 调用方给出同步截面：各分区均已空闲，上报远未来上界
        Synchronize({pid: 10**9 for pid in range(n)}),
    ]
    return initial, rule, seeds, trace


def anti_first_scenario():
    """撤销先到场景（2 分区）。

    p0 先乐观派生 b，更早的 straggler 使 p0 回滚；b 的反消息先于
    任何 b 正消息到达 p1，必须缓存等待配对；重演后的 b 是另一个
    实例，正常处理，缓存反消息永不误配。
    """
    n = 2
    initial = initial_states(n)
    rule = chain_rule(n)
    a = Message(mid="a", time=5, src=None, dst=0, content=2)
    s = Message(mid="s", time=1, src=None, dst=0, content=7)
    seeds = [a, s]

    trace: list[Any] = [
        Send(a),
        Deliver("a", 0),              # p0 派生 b=a.p1 (t6, 实例1)
        Send(s),
        Deliver("s", 0),              # p0 回滚：反消息 b#1、s.p1#2、新实例 b#3 在途
        # 撤销先到 p1：缓存等待原消息
        Deliver("a.p1", 1, is_anti=True),
        # 原消息 b#1 后到：与缓存反消息配对湮灭，永不执行
        Deliver("a.p1", 1),
        # straggler 的派生先处理（t2，早于 b 的 t6）
        Deliver("s.p1", 2),
        # 重演产生的新实例 a.p1#3 是不同实例，正常处理，缓存反消息不会误配
        Deliver("a.p1", 3),
        # 此时所有在途消息已清空、各分区队列耗尽；无上报截面只能给出
        # GVT=min(LVT)=5（p0 的 LVT），t5 输出在边界上不提交；
        # 调用方补充空闲上报后得到远未来 GVT，剩余输出一次性提交
        Synchronize(),
        Synchronize({pid: 10**9 for pid in range(n)}),
    ]
    return initial, rule, seeds, trace


def same_tick_scenario():
    """同拍事件场景（2 分区）。

    同一逻辑时刻 5 的两条事件按投递顺序先处理了身份靠后的 b5，
    身份靠前的 a5 后到，触发同拍回滚，最终严格按 (time, mid) 顺序重演。
    """
    n = 2
    initial = initial_states(n)
    rule = chain_rule(n)
    b5 = Message(mid="b5", time=5, src=None, dst=0, content=3)
    a5 = Message(mid="a5", time=5, src=None, dst=0, content=4)
    seeds = [b5, a5]

    trace: list[Any] = [
        Send(b5),
        Deliver("b5", 0),              # 同拍但身份靠后者先被处理
        Send(a5),
        Deliver("a5", 0),              # 同拍身份靠前 → 回滚 b5 后按 (time, mid) 重演
        # p0 回滚产生 b5.p1#1 的反消息；a5 派生 a5.p1#2；b5 重演派生 b5.p1#3
        # 反消息先到 p1 并缓存（此时 b5.p1#1 正消息尚未投递）
        Deliver("b5.p1", 1, is_anti=True),
        # 旧正消息后到：与缓存反消息配对湮灭，永不执行
        Deliver("b5.p1", 1),
        # 按 (time, mid) 顺序处理两个同拍新派生（实例号按 p0 计数递增）
        Deliver("a5.p1", 2),
        Deliver("b5.p1", 3),
        # 无上报截面：GVT=min(LVT)=5，t5/t6 输出均不提交（边界严格小于）
        Synchronize(),
        # 调用方补充空闲上报后全部提交
        Synchronize({pid: 10**9 for pid in range(n)}),
    ]
    return initial, rule, seeds, trace
