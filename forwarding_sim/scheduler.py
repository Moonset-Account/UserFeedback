"""多链路转发仿真调度器。

规则（对应题面）
================

1. **容量按已经安排的发送计算**：每条链路每拍最多安排 ``capacity_per_tick``
   个包；容量槽被占满后，后续包在该链路上排队（departure 顺延到后面的空
   闲拍）。``initial_queue`` 个初始排队包占用最前面的槽位。
2. **流空闲达到阈值后可以换链路**：本包发包时刻与本流上一个已安排包的
   实际发送时刻之差大于 ``idle_threshold`` 时，允许考虑换到别的链路。
3. **换链的顺序安全条件**：若旧链路上末包的最晚到达时间，晚于新链路首包
   的最早到达时间（含新链路自身排队后的出发时刻），则不能直接换：

   - ``stay``（默认）：维持老路；
   - ``wait``：把包挂起，直到收到把旧链路对本流的在途数据排空的回执，再
     改走新链路；仿真结束仍未等到回执的包记入 blocked。
4. **同拍相邻包不可被换链拆开**：同一流在同一拍的相邻包必须走同一条链路，
   并在该链路上按序号连续安排。
5. 接收区间由实际出发时刻与链路延迟上下界决定，可由
   :mod:`forwarding_sim.replay` 独立重放。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .models import (
    BlockedPacket,
    DrainReceipt,
    LinkSpec,
    Packet,
    ScheduledPacket,
    SimResult,
)

#: 换链策略：不安全时维持老路。
POLICY_STAY = "stay"
#: 换链策略：不安全时挂起等待排空回执。
POLICY_WAIT = "wait"

# 发送决策
DECISION_INITIAL = "initial"
"""流的第一个包，按选择器分配链路。"""
DECISION_STAY = "stay"
"""未达到空闲阈值，或换链不安全，维持老路。"""
DECISION_SWITCH = "switch"
"""空闲达标且顺序安全，切换到新链路。"""
DECISION_AFTER_RECEIPT = "after_receipt"
"""wait 策略下收到排空回执后改走新链路。"""

# 阻塞原因
BLOCKED_NO_RECEIPT = "no_drain_receipt"
"""wait 策略下仿真结束仍未等到足以排空旧链路的回执。"""


@dataclass(frozen=True)
class SelectorContext:
    """链路选择器的决策上下文。"""

    flow_id: str
    seq: int
    send_tick: int
    current_link: str | None
    """当前链路；流首次发包时为 None。"""
    candidates: tuple[str, ...]
    """可选链路 id（按构造顺序）。"""
    planned_load: dict[str, int]
    """各链路截至当前已经安排的发送总数（含初始排队）。"""
    idle_ticks: int | None
    """本流距上一个已安排包的空闲拍数；首个包为 None。"""


#: 链路选择器签名：返回选中的链路 id。
LinkSelector = Callable[[SelectorContext], str]


def least_loaded_selector(ctx: SelectorContext) -> str:
    """默认选择器：选已安排发送数最少的链路，平局取 id 字典序最小者。"""
    return min(ctx.candidates, key=lambda lid: (ctx.planned_load[lid], lid))


class ForwardingScheduler:
    """多链路转发仿真器。

    Parameters
    ----------
    links:
        可选链路列表，至少一条，link_id 不可重复。
    idle_threshold:
        流空闲阈值（拍）。空闲拍数严格大于该值才允许换链路。
    switch_policy:
        :data:`POLICY_STAY` 或 :data:`POLICY_WAIT`。
    selector:
        自定义链路选择器；默认 :func:`least_loaded_selector`。
    """

    def __init__(
        self,
        links: list[LinkSpec],
        idle_threshold: int,
        switch_policy: str = POLICY_STAY,
        selector: LinkSelector | None = None,
    ) -> None:
        if not links:
            raise ValueError("至少需要一条链路")
        if len({l.link_id for l in links}) != len(links):
            raise ValueError("链路 link_id 不可重复")
        if idle_threshold < 0:
            raise ValueError("idle_threshold 不能为负")
        if switch_policy not in (POLICY_STAY, POLICY_WAIT):
            raise ValueError(f"未知 switch_policy: {switch_policy!r}")

        self.links: dict[str, LinkSpec] = {l.link_id: l for l in links}
        self.link_order: tuple[str, ...] = tuple(l.link_id for l in links)
        self.idle_threshold = idle_threshold
        self.switch_policy = switch_policy
        self.selector: LinkSelector = selector or least_loaded_selector

    # ------------------------------------------------------------------
    # 公开入口
    # ------------------------------------------------------------------
    def simulate(
        self,
        packets: list[Packet],
        receipts: list[DrainReceipt] | None = None,
    ) -> SimResult:
        """对给定包序列与排空回执运行一次仿真。

        事件按时间合并处理：同一拍先处理排空回执，再处理发包，保证同拍
        到达的回执立刻可用于同拍发包的换链判断。
        """
        receipts = list(receipts or [])
        self._validate_inputs(packets, receipts)

        ordered_packets = sorted(
            packets, key=lambda p: (p.send_tick, p.flow_id, p.seq)
        )
        ordered_receipts = sorted(
            receipts, key=lambda r: (r.drain_tick, r.flow_id, r.link_id)
        )

        # 每条链路在各拍已经安排的发送数；初始排队直接预填到从第 0 拍
        # 开始的容量槽里，之后新包按同一套容量规则顺延，避免重复折算。
        used: dict[str, dict[int, int]] = {}
        for lid in self.link_order:
            spec = self.links[lid]
            bucket: dict[int, int] = {}
            remaining = spec.initial_queue
            tick = 0
            while remaining > 0:
                take = min(spec.capacity_per_tick, remaining)
                bucket[tick] = take
                remaining -= take
                tick += 1
            used[lid] = bucket
        # 每条链路已经安排的发送总数（含初始排队）。
        planned_load: dict[str, int] = {
            lid: self.links[lid].initial_queue for lid in self.link_order
        }
        # 流 -> 当前链路 id。
        current_link: dict[str, str] = {}
        # 流 -> 上一个已安排包。
        last_scheduled: dict[str, ScheduledPacket] = {}
        # 流 -> 已安排包的最大序号。
        max_seq: dict[str, int] = {}
        # 流 -> 挂起队列（wait 策略），元素为 (包, 候选新链路)。
        held: dict[str, list[tuple[Packet, str]]] = {}
        # 流 -> 收到过的最高排空水位（按链路记录）。
        watermarks: dict[str, dict[str, int]] = {}

        scheduled: list[ScheduledPacket] = []
        blocked: list[BlockedPacket] = []

        # --------------------------------------------------------------
        # 内部辅助
        # --------------------------------------------------------------
        def next_departure(lid: str, earliest: int) -> int:
            """包最早可在 earliest 拍进入链路，求实际出发拍。

            初始排队与已安排发送都在 ``used`` 里逐拍计数，这里只需找到
            第一个计数低于每拍容量的拍。
            """
            cap = self.links[lid].capacity_per_tick
            tick = earliest
            while used[lid].get(tick, 0) >= cap:
                tick += 1
            return tick

        def emit(packet: Packet, lid: str, departure: int, decision: str) -> ScheduledPacket:
            spec = self.links[lid]
            used[lid][departure] = used[lid].get(departure, 0) + 1
            planned_load[lid] += 1
            sp = ScheduledPacket(
                flow_id=packet.flow_id,
                seq=packet.seq,
                send_tick=packet.send_tick,
                link_id=lid,
                departure_tick=departure,
                earliest_arrival=departure + spec.min_delay,
                latest_arrival=departure + spec.max_delay,
                decision=decision,
            )
            scheduled.append(sp)
            current_link[packet.flow_id] = lid
            last_scheduled[packet.flow_id] = sp
            max_seq[packet.flow_id] = max(
                max_seq.get(packet.flow_id, -1), packet.seq
            )
            return sp

        def make_context(packet: Packet) -> SelectorContext:
            last = last_scheduled.get(packet.flow_id)
            idle = (
                packet.send_tick - last.departure_tick
                if last is not None
                else None
            )
            return SelectorContext(
                flow_id=packet.flow_id,
                seq=packet.seq,
                send_tick=packet.send_tick,
                current_link=current_link.get(packet.flow_id),
                candidates=self.link_order,
                planned_load=dict(planned_load),
                idle_ticks=idle,
            )

        def switch_is_safe(packet: Packet, old_lid: str, new_lid: str) -> bool:
            """顺序安全条件（题面核心不等式）。"""
            old_last = last_scheduled[packet.flow_id]
            new_departure = next_departure(new_lid, packet.send_tick)
            new_earliest = new_departure + self.links[new_lid].min_delay
            # 旧链路末包最晚到达 严格晚于 新链路首包最早到达 => 不安全。
            return old_last.latest_arrival <= new_earliest

        def receipt_drains(flow_id: str, lid: str) -> bool:
            """已有回执是否把链路上本流的在途数据排空。"""
            mark = watermarks.get(flow_id, {}).get(lid)
            if mark is None:
                return False
            return max_seq.get(flow_id, -1) <= mark

        def flush_held(now: int) -> None:
            """尝试把各流挂起的包在 now 拍之后安排出去。"""
            for flow_id in sorted(held):
                queue = held[flow_id]
                while queue:
                    packet, new_lid = queue[0]
                    old_lid = current_link.get(flow_id)
                    if old_lid is not None and not receipt_drains(flow_id, old_lid):
                        break  # 旧链路仍有在途数据，队首及后续都继续等
                    # 旧链路已排空：队首改走新链路。
                    departure = next_departure(
                        new_lid, max(now, packet.send_tick)
                    )
                    emit(packet, new_lid, departure, DECISION_AFTER_RECEIPT)
                    queue.pop(0)
                    # 后续同流包跟随同一条新链路连续安排，不得另择他路。
                    while queue:
                        nxt, _ = queue.pop(0)
                        dep = next_departure(
                            new_lid, max(now, nxt.send_tick)
                        )
                        emit(nxt, new_lid, dep, DECISION_AFTER_RECEIPT)
                if not queue:
                    del held[flow_id]

        def handle_receipt(receipt: DrainReceipt) -> None:
            marks = watermarks.setdefault(receipt.flow_id, {})
            marks[receipt.link_id] = max(
                marks.get(receipt.link_id, -1), receipt.watermark_seq
            )
            flush_held(receipt.drain_tick)

        def handle_packet(packet: Packet) -> None:
            flow_id = packet.flow_id

            # 已有同流包挂起：不得被后来的包超越，排到挂起队列后面。
            if flow_id in held:
                ctx = make_context(packet)
                chosen = self.selector(ctx)
                held[flow_id].append((packet, chosen))
                return

            last = last_scheduled.get(flow_id)
            if last is None:
                # 流的首个包：由选择器分配链路。
                ctx = make_context(packet)
                chosen = self.selector(ctx)
                departure = next_departure(chosen, packet.send_tick)
                emit(packet, chosen, departure, DECISION_INITIAL)
                return

            old_lid = current_link[flow_id]
            idle = packet.send_tick - last.departure_tick
            same_tick = packet.send_tick == last.send_tick

            # 同拍相邻包：禁止换链，整条同拍突发留在原链路。
            # 空闲未达阈值：同样维持老路。
            if same_tick or idle <= self.idle_threshold:
                departure = next_departure(old_lid, packet.send_tick)
                emit(packet, old_lid, departure, DECISION_STAY)
                return

            # 空闲达标：请选择器挑一条新链路。
            ctx = make_context(packet)
            chosen = self.selector(ctx)

            if chosen == old_lid or switch_is_safe(packet, old_lid, chosen):
                departure = next_departure(chosen, packet.send_tick)
                decision = (
                    DECISION_STAY if chosen == old_lid else DECISION_SWITCH
                )
                emit(packet, chosen, departure, decision)
                return

            # 换链不安全。
            if self.switch_policy == POLICY_STAY:
                departure = next_departure(old_lid, packet.send_tick)
                emit(packet, old_lid, departure, DECISION_STAY)
            elif receipt_drains(flow_id, old_lid):
                # 已有充分回执（含与本包同拍、先于发包处理的回执）：
                # 旧链路确认排空，直接改走新链路。
                departure = next_departure(chosen, packet.send_tick)
                emit(packet, chosen, departure, DECISION_AFTER_RECEIPT)
            else:
                held.setdefault(flow_id, []).append((packet, chosen))

        # --------------------------------------------------------------
        # 合并事件循环
        # --------------------------------------------------------------
        pi = 0
        ri = 0
        while pi < len(ordered_packets) or ri < len(ordered_receipts):
            next_packet_tick = (
                ordered_packets[pi].send_tick
                if pi < len(ordered_packets)
                else None
            )
            next_receipt_tick = (
                ordered_receipts[ri].drain_tick
                if ri < len(ordered_receipts)
                else None
            )
            if next_receipt_tick is not None and (
                next_packet_tick is None or next_receipt_tick <= next_packet_tick
            ):
                handle_receipt(ordered_receipts[ri])
                ri += 1
            else:
                handle_packet(ordered_packets[pi])
                pi += 1

        # 仿真结束仍挂起的包：等不到足以排空旧链路的回执。
        for flow_id in sorted(held):
            for packet, chosen in held[flow_id]:
                old_lid = current_link.get(flow_id, "?")
                blocked.append(
                    BlockedPacket(
                        flow_id=packet.flow_id,
                        seq=packet.seq,
                        send_tick=packet.send_tick,
                        reason=BLOCKED_NO_RECEIPT,
                        detail=(
                            f"flow {packet.flow_id} 等待链路 {old_lid} 的排空回执，"
                            f"候选新链路 {chosen}"
                        ),
                    )
                )

        scheduled.sort(key=lambda sp: (sp.flow_id, sp.seq))
        blocked.sort(key=lambda bp: (bp.send_tick, bp.flow_id, bp.seq))
        return SimResult(scheduled=scheduled, blocked=blocked)

    # ------------------------------------------------------------------
    # 输入校验
    # ------------------------------------------------------------------
    def _validate_inputs(
        self, packets: list[Packet], receipts: list[DrainReceipt]
    ) -> None:
        seen: set[tuple[str, int]] = set()
        for p in packets:
            if not isinstance(p, Packet):
                raise TypeError("packets 元素必须是 Packet")
            key = (p.flow_id, p.seq)
            if key in seen:
                raise ValueError(f"重复的包: flow={p.flow_id} seq={p.seq}")
            seen.add(key)
        for r in receipts:
            if not isinstance(r, DrainReceipt):
                raise TypeError("receipts 元素必须是 DrainReceipt")
            if r.link_id not in self.links:
                raise ValueError(f"回执引用了未知链路: {r.link_id}")
