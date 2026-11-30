"""接收区间重放与独立校验。

本模块不依赖调度器内部状态，只根据链路规格与已安排的发送结果重新计算
每个包的接收区间，并独立复核三类约束：

1. **容量约束**：同一链路上同一拍的已安排发送数（含初始排队折算）不
   超过每拍容量；实际出发拍不早于发包时刻。
2. **同拍相邻包顺序**：同一流在同一发包拍的相邻包不得被拆到不同链路。
3. **跨链顺序**：一条流切换链路后，新链路首包的最早到达不得早于旧链路
   末包的最晚到达（即换链必须满足题面的安全不等式；``wait`` 策略下经
   回执排空后再发送的包，其出发时刻天然满足该不等式，这里仍做独立复核）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import DrainReceipt, LinkSpec, ScheduledPacket
from .scheduler import DECISION_AFTER_RECEIPT


@dataclass(frozen=True)
class ReceiveWindow:
    """单包重放出的接收区间。"""

    flow_id: str
    seq: int
    link_id: str
    send_tick: int
    departure_tick: int
    earliest_arrival: int
    latest_arrival: int


def receive_windows(
    scheduled: list[ScheduledPacket],
    links: dict[str, LinkSpec] | list[LinkSpec],
) -> list[ReceiveWindow]:
    """按调度结果逐包重放接收区间。

    接收区间直接由实际出发时刻与链路延迟上下界重算，并与调度结果中记录
    的区间做一致性断言；返回按 (flow_id, seq) 排序的区间列表。
    """
    link_map = _link_map(links)
    windows: list[ReceiveWindow] = []
    for sp in sorted(scheduled, key=lambda x: (x.flow_id, x.seq)):
        if sp.link_id not in link_map:
            raise ValueError(f"调度结果引用了未知链路: {sp.link_id}")
        spec = link_map[sp.link_id]
        earliest = sp.departure_tick + spec.min_delay
        latest = sp.departure_tick + spec.max_delay
        if earliest != sp.earliest_arrival or latest != sp.latest_arrival:
            raise AssertionError(
                f"重放区间与调度记录不一致: flow={sp.flow_id} seq={sp.seq} "
                f"重放=({earliest}, {latest}) 记录=("
                f"{sp.earliest_arrival}, {sp.latest_arrival})"
            )
        windows.append(
            ReceiveWindow(
                flow_id=sp.flow_id,
                seq=sp.seq,
                link_id=sp.link_id,
                send_tick=sp.send_tick,
                departure_tick=sp.departure_tick,
                earliest_arrival=earliest,
                latest_arrival=latest,
            )
        )
    return windows


def flow_trajectory(
    scheduled: list[ScheduledPacket],
    links: dict[str, LinkSpec] | list[LinkSpec],
    flow_id: str,
) -> list[ReceiveWindow]:
    """提取单条流的轨迹：按序号排列的逐包接收区间（含所用链路）。"""
    return [w for w in receive_windows(scheduled, links) if w.flow_id == flow_id]


def validate_schedule(
    scheduled: list[ScheduledPacket],
    links: dict[str, LinkSpec] | list[LinkSpec],
    receipts: list[DrainReceipt] | None = None,
) -> list[str]:
    """独立复核调度结果，返回违例描述列表；空列表表示全部通过。

    ``receipts`` 可选。提供时，对标记为 ``after_receipt`` 的跨链切换不做
    纯区间不等式判定，而是独立复核：确有一张属于该流、指向旧链路的回执，
    其水位覆盖旧链路上本流的全部已安排包，且其到达时刻不晚于新链路首包
    的出发时刻。缺少回执或回执不充分仍记为违例。
    """
    link_map = _link_map(links)
    receipts = list(receipts or [])
    issues: list[str] = []

    # ---- 1. 容量与出发时刻 -------------------------------------------
    # 初始排队与已安排发送统一在占用表里逐拍计数。
    used: dict[str, dict[int, int]] = {}
    for lid, spec in link_map.items():
        bucket: dict[int, int] = {}
        remaining = spec.initial_queue
        tick = 0
        while remaining > 0:
            take = min(spec.capacity_per_tick, remaining)
            bucket[tick] = take
            remaining -= take
            tick += 1
        used[lid] = bucket

    for sp in scheduled:
        if sp.link_id not in link_map:
            issues.append(
                f"flow={sp.flow_id} seq={sp.seq} 使用未知链路 {sp.link_id}"
            )
            continue
        if sp.departure_tick < sp.send_tick:
            issues.append(
                f"flow={sp.flow_id} seq={sp.seq} 出发拍 {sp.departure_tick} "
                f"早于发包拍 {sp.send_tick}"
            )
        bucket = used[sp.link_id]
        bucket[sp.departure_tick] = bucket.get(sp.departure_tick, 0) + 1

    for lid, spec in link_map.items():
        for tick, count in used[lid].items():
            if count > spec.capacity_per_tick:
                issues.append(
                    f"链路 {lid} 在拍 {tick} 安排 {count} 个包，"
                    f"超过每拍容量 {spec.capacity_per_tick}"
                    f"（初始排队 {spec.initial_queue}）"
                )

    # 回执索引：(流, 链路) -> 最高水位与最早到达拍。
    receipt_index: dict[tuple[str, str], tuple[int, int]] = {}
    for r in receipts:
        key = (r.flow_id, r.link_id)
        mark, tick = receipt_index.get(key, (-1, r.drain_tick))
        receipt_index[key] = (
            max(mark, r.watermark_seq),
            min(tick, r.drain_tick),
        )

    # ---- 2/3. 每条流内部的顺序约束 ------------------------------------
    by_flow: dict[str, list[ScheduledPacket]] = {}
    for sp in scheduled:
        by_flow.setdefault(sp.flow_id, []).append(sp)

    for flow_id, packets in by_flow.items():
        ordered = sorted(packets, key=lambda x: x.seq)
        prev: ScheduledPacket | None = None
        for sp in ordered:
            if prev is not None:
                # 同拍相邻包不得被拆到不同链路。
                if (
                    sp.send_tick == prev.send_tick
                    and sp.link_id != prev.link_id
                ):
                    issues.append(
                        f"flow={flow_id} seq={sp.seq} 与前包 seq={prev.seq} "
                        f"同拍发包却被拆到不同链路（{prev.link_id} -> {sp.link_id}）"
                    )
                # 跨链换链顺序约束。
                if sp.link_id != prev.link_id:
                    if sp.decision == DECISION_AFTER_RECEIPT:
                        issues.extend(
                            _check_receipt_switch(
                                flow_id, prev, sp, receipt_index
                            )
                        )
                    elif sp.earliest_arrival < prev.latest_arrival:
                        issues.append(
                            f"flow={flow_id} seq={sp.seq} 换到 {sp.link_id} 后最早到达 "
                            f"{sp.earliest_arrival} 早于旧链路 {prev.link_id} 末包 "
                            f"seq={prev.seq} 的最晚到达 {prev.latest_arrival}"
                        )
            prev = sp

    return issues


def _check_receipt_switch(
    flow_id: str,
    prev: ScheduledPacket,
    sp: ScheduledPacket,
    receipt_index: dict[tuple[str, str], tuple[int, int]],
) -> list[str]:
    """独立复核一次 after_receipt 换链背后的回执是否充分。"""
    old_link = prev.link_id
    entry = receipt_index.get((flow_id, old_link))
    if entry is None:
        return [
            f"flow={flow_id} seq={sp.seq} 标记为回执后换链，"
            f"但找不到指向旧链路 {old_link} 的排空回执"
        ]
    mark, receipt_tick = entry
    # 旧链路上本流最后一个包的序号（同链路段的最大序号即 prev.seq）。
    if mark < prev.seq:
        return [
            f"flow={flow_id} seq={sp.seq} 回执水位 {mark} 未覆盖旧链路 "
            f"{old_link} 上本流末包序号 {prev.seq}"
        ]
    if receipt_tick > sp.departure_tick:
        return [
            f"flow={flow_id} seq={sp.seq} 在拍 {sp.departure_tick} 发送，"
            f"但排空回执最早拍 {receipt_tick} 才到达"
        ]
    return []


# ----------------------------------------------------------------------
# 内部辅助
# ----------------------------------------------------------------------
def _link_map(links: dict[str, LinkSpec] | list[LinkSpec]) -> dict[str, LinkSpec]:
    if isinstance(links, dict):
        return dict(links)
    return {l.link_id: l for l in links}
