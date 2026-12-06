"""逐跳门控调度仿真与回放器。

仲裁规则（与题面一致）：

1. 同一时刻先结算全部“传完”（transmission_end）与“新到达”（arrival），
   再进行一次链路仲裁；事件堆按 ``(time, kind_order)`` 排序，
   ``end`` 先于 ``arrival`` 先于 ``wake``。
2. 链路上已经开传的帧不可被抢占，必须发完（transmit_time 全部占用链路）。
3. 每条跳链路按优先级维护 FIFO 队列，数值越大优先级越高；
   仲裁时取每个非空队列的队首：队首若被门挡住（门关闭或当前连续
   开放窗口剩余长度放不下整帧），仅跳过该优先级，不影响其他开放
   优先级参选（队首阻塞）。
4. 在能开传的候选队首中选优先级最高者，整帧必须满足
   ``start + transmit_time <= window_end``，窗口可跨周期拼接。
5. 帧发完后经过 propagation_delay 才到达下一跳或最终送达。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Optional

from .gate import GateSchedule
from .model import (
    BlockingObservation,
    BlockReason,
    EventRecord,
    FrameSpec,
    FrameTrace,
    HopLeg,
    HopSpec,
)

# 同一时刻的事件结算顺序
_ORDER_END = 0
_ORDER_ARRIVAL = 1
_ORDER_WAKE = 2

# (time, order, seq, kind, hop_id, frame_id)
_Event = tuple[int, int, int, str, str, Optional[str]]

_DEFAULT_MAX_EVENTS = 1_000_000


@dataclass
class _LegState:
    hop_id: str
    arrival_time: Optional[int] = None
    start_time: Optional[int] = None
    end_time: Optional[int] = None
    departure_time: Optional[int] = None
    queued: bool = False  # 是否正在该跳的优先级队列中等待


class Replayer:
    """运行一次完整仿真，并提供逐帧/逐事件的只读查询。"""

    def __init__(
        self,
        hops: list[HopSpec],
        frames: list[FrameSpec],
        *,
        horizon: Optional[int] = None,
        max_events: int = _DEFAULT_MAX_EVENTS,
    ) -> None:
        """运行仿真。

        ``horizon`` 为可选的仿真视界：门状态变化唤醒事件若不早于该时刻
        则不再排期，视界到达时仍在队列中的帧记为未送达。不提供视界时
        仿真运行到事件堆耗尽；若门窗口永远放不下整帧，则由 ``max_events``
        兜底抛出 RuntimeError。
        """
        if not hops:
            raise ValueError("至少需要一条跳链路")
        if max_events <= 0:
            raise ValueError("max_events 必须为正整数")
        if horizon is not None and not isinstance(horizon, int):
            raise ValueError("horizon 必须为整数或 None")
        self._horizon = horizon
        self._hops: dict[str, HopSpec] = {}
        for hop in hops:
            if hop.hop_id in self._hops:
                raise ValueError(f"跳 ID 重复: {hop.hop_id}")
            if hop.transmit_time <= 0:
                raise ValueError(
                    f"跳 {hop.hop_id} 的 transmit_time 必须为正整数"
                )
            if hop.propagation_delay < 0:
                raise ValueError(
                    f"跳 {hop.hop_id} 的 propagation_delay 不可为负"
                )
            self._hops[hop.hop_id] = hop
        self._hop_order = [hop.hop_id for hop in hops]

        self._frames: dict[str, FrameSpec] = {}
        self._routes: dict[str, list[str]] = {}
        for fr in frames:
            if fr.frame_id in self._frames:
                raise ValueError(f"帧 ID 重复: {fr.frame_id}")
            self._frames[fr.frame_id] = fr
            route = (
                list(fr.route)
                if fr.route is not None
                else list(self._hop_order)
            )
            if not route:
                raise ValueError(f"帧 {fr.frame_id} 的路由为空")
            for hid in route:
                if hid not in self._hops:
                    raise ValueError(
                        f"帧 {fr.frame_id} 的路由引用了不存在的跳: {hid}"
                    )
            self._routes[fr.frame_id] = route

        # 门控表：gates[hop_id][priority] -> GateSchedule
        self._gates: dict[str, dict[int, GateSchedule]] = {}
        for hop in hops:
            table: dict[int, GateSchedule] = {}
            for prio, ivs in hop.open_intervals.items():
                table[prio] = GateSchedule(hop.period, hop.phase, ivs)
            self._gates[hop.hop_id] = table

        # 每跳、每优先级一个 FIFO 队列（存 frame_id）
        self._queues: dict[str, dict[int, list[str]]] = {
            hid: {} for hid in self._hop_order
        }
        # 每跳链路上正在传输的帧（非抢占，至多一帧）
        self._in_service: dict[str, Optional[str]] = {
            hid: None for hid in self._hop_order
        }
        # 每帧逐跳状态
        self._legs: dict[str, list[_LegState]] = {
            fid: [_LegState(hid) for hid in self._routes[fid]]
            for fid in self._frames
        }
        # frame_id -> 在路由中的下一跳下标
        self._next_idx: dict[str, int] = {fid: 0 for fid in self._frames}
        # 每跳已排期的唤醒时刻，避免同跳重复推入相同 wake 事件
        self._wake_scheduled: dict[str, set[int]] = {
            hid: set() for hid in self._hop_order
        }

        self._blocking: dict[str, list[BlockingObservation]] = {
            fid: [] for fid in self._frames
        }
        self._event_log: list[EventRecord] = []
        self._event_count = 0
        self._max_events = max_events
        self._seq = 0

        self._run()

    # ------------------------------------------------------------------ #
    # 仿真主循环
    # ------------------------------------------------------------------ #
    def _run(self) -> None:
        heap: list[_Event] = []
        # (time, order, seq, kind, hop_id, frame_id)
        for fid, fr in self._frames.items():
            heapq.heappush(
                heap,
                (
                    fr.arrival,
                    _ORDER_ARRIVAL,
                    self._seq,
                    "arrival",
                    self._routes[fid][0],
                    fid,
                ),
            )
            self._seq += 1

        while heap:
            if self._event_count >= self._max_events:
                raise RuntimeError(
                    "事件数超过上限，仿真可能无法在有限时间内收敛"
                    "（例如窗口永远放不下整帧）"
                )
            now = heap[0][0]
            batch: list[_Event] = []
            while heap and heap[0][0] == now:
                batch.append(heapq.heappop(heap))
            batch.sort(key=lambda e: (e[1], e[2]))

            for _, _, _, kind, hop_id, fid in batch:
                self._event_count += 1
                if kind == "end":
                    self._handle_end(now, hop_id, fid, heap)
                elif kind == "arrival":
                    self._handle_arrival(now, hop_id, fid)
                elif kind == "wake":
                    self._log(
                        now,
                        "gate_retry",
                        fid,
                        hop_id,
                        f"跳 {hop_id} 门状态变化，重新仲裁",
                    )
            # 同一时刻结算完所有传完/到达后，统一仲裁每条受影响的跳
            affected = {e[4] for e in batch}
            for hop_id in self._hop_order:
                if hop_id in affected:
                    self._arbitrate(now, hop_id, heap)

        # 事件耗尽：仍在队列中的帧永远无法送达
        for fid in self._frames:
            for leg in self._legs[fid]:
                if leg.queued and leg.start_time is None:
                    leg.queued = False

    def _handle_end(
        self,
        now: int,
        hop_id: str,
        fid: str,
        heap: list[_Event],
    ) -> None:
        hop = self._hops[hop_id]
        assert self._in_service[hop_id] == fid
        self._in_service[hop_id] = None
        idx = self._next_idx[fid] - 1
        leg = self._legs[fid][idx]
        leg.end_time = now
        delivered_at = now + hop.propagation_delay
        leg.departure_time = delivered_at
        self._log(
            now,
            "transmission_end",
            fid,
            hop_id,
            f"帧 {fid} 在跳 {hop_id} 发完",
        )

        if idx == len(self._routes[fid]) - 1:
            self._log(
                delivered_at,
                "delivery",
                fid,
                hop_id,
                f"帧 {fid} 经传播延迟 {hop.propagation_delay} 后送达",
            )
            return

        next_hop = self._routes[fid][idx + 1]
        # 传播延迟期间帧不在任何队列中；延迟为 0 时仍作为同刻“到达”，
        # 由主循环保证先结算到达、后仲裁。
        heapq.heappush(
            heap,
            (
                delivered_at,
                _ORDER_ARRIVAL,
                self._seq,
                "arrival",
                next_hop,
                fid,
            ),
        )
        self._seq += 1

    def _handle_arrival(self, now: int, hop_id: str, fid: str) -> None:
        idx = self._next_idx[fid]
        assert self._routes[fid][idx] == hop_id
        leg = self._legs[fid][idx]
        leg.arrival_time = now
        leg.queued = True
        prio = self._frames[fid].priority
        self._queues[hop_id].setdefault(prio, []).append(fid)
        self._log(
            now,
            "arrival",
            fid,
            hop_id,
            f"帧 {fid}(优先级 {prio}) 到达跳 {hop_id} 并入队",
        )

    # ------------------------------------------------------------------ #
    # 仲裁
    # ------------------------------------------------------------------ #
    def _arbitrate(
        self,
        now: int,
        hop_id: str,
        heap: list[_Event],
    ) -> None:
        if self._in_service[hop_id] is not None:
            # 链路被已开传的帧占用（不可抢占），为队列中所有帧留证
            if self._has_queued(hop_id):
                self._record_link_busy(now, hop_id)
            return

        queues = self._queues[hop_id]
        candidates: list[tuple[int, str]] = []  # (priority, frame_id)
        wake_times: list[int] = []

        for prio in sorted(queues.keys(), reverse=True):
            q = queues[prio]
            if not q:
                continue
            head = q[0]
            verdict = self._head_verdict(now, hop_id, prio, head)
            if verdict is None:
                candidates.append((prio, head))
            else:
                reason, window = verdict
                self._record_head_blocked(
                    now, hop_id, prio, head, reason, window, wake_times
                )
                # 同队列中排在队首后面的帧受 FIFO 约束
                for follower in q[1:]:
                    self._add_observation(
                        BlockingObservation(
                            time=now,
                            hop_id=hop_id,
                            frame_id=follower,
                            reason=BlockReason.QUEUE_AHEAD,
                            blocking_frame_id=head,
                            gate_window=None,
                            detail=(
                                f"同优先级 FIFO 队列中前方帧 {head} 尚未开传"
                            ),
                        )
                    )

        if candidates:
            winner_prio, winner = max(candidates, key=lambda c: c[0])
            for prio, fid in candidates:
                if fid != winner:
                    self._add_observation(
                        BlockingObservation(
                            time=now,
                            hop_id=hop_id,
                            frame_id=fid,
                            reason=BlockReason.PRIORITY_WAIT,
                            blocking_frame_id=winner,
                            gate_window=None,
                            detail=(
                                f"门已开放且窗口足够，但优先级 {winner_prio} "
                                f"高于本帧优先级 {prio}，帧 {winner} 赢得链路"
                            ),
                        )
                    )
            self._start_transmission(now, hop_id, winner, winner_prio, heap)
            return

        # 本时刻无人能发：在最早的门状态变化时刻唤醒重试
        if wake_times:
            nxt = min(wake_times)
            if nxt <= now:
                return
            if self._horizon is not None and nxt >= self._horizon:
                return
            if nxt not in self._wake_scheduled[hop_id]:
                self._wake_scheduled[hop_id].add(nxt)
                heapq.heappush(
                    heap,
                    (nxt, _ORDER_WAKE, self._seq, "wake", hop_id, None),
                )
                self._seq += 1

    def _head_verdict(
        self, now: int, hop_id: str, prio: int, fid: str
    ) -> Optional[tuple[BlockReason, Optional[tuple[Optional[int], Optional[int]]]]]:
        """队首能否开传；不能时返回 (原因, 相关门区间)。"""
        gate = self._gates[hop_id].get(prio)
        if gate is None or not gate.is_open(now):
            nxt = gate.next_open(now) if gate is not None else None
            if nxt is None:
                # 该优先级门永不开放：闭合段无界
                return BlockReason.GATE_CLOSED, (now, None)
            return BlockReason.GATE_CLOSED, (now, nxt)
        window = gate.window_containing(now)
        assert window is not None
        _, end = window
        if end is None:
            return None  # 无界常开窗口
        transmit = self._hops[hop_id].transmit_time
        if now + transmit <= end:
            return None
        return BlockReason.WINDOW_TOO_SHORT, window

    def _record_head_blocked(
        self,
        now: int,
        hop_id: str,
        prio: int,
        head: str,
        reason: BlockReason,
        window: Optional[tuple[Optional[int], Optional[int]]],
        wake_times: list[int],
    ) -> None:
        if reason is BlockReason.GATE_CLOSED:
            nxt = window[1] if window is not None else None
            detail = (
                f"优先级 {prio} 的门在 {now} 关闭"
                + (f"，将于 {nxt} 重新开放" if nxt is not None else "，永不开放")
            )
            if nxt is not None:
                wake_times.append(nxt)
        else:
            detail = (
                f"优先级 {prio} 的门开放窗口 {window} 剩余长度不足，"
                f"整帧传输需 {self._hops[hop_id].transmit_time} 个时间单位"
            )
            # 窗口结束后下一次开放时重试
            gate = self._gates[hop_id][prio]
            end = window[1] if window is not None else None
            if end is not None:
                nxt = gate.next_open(end)
                if nxt is not None:
                    wake_times.append(nxt)
        self._add_observation(
            BlockingObservation(
                time=now,
                hop_id=hop_id,
                frame_id=head,
                reason=reason,
                blocking_frame_id=None,
                gate_window=window,
                detail=detail,
            )
        )

    def _record_link_busy(self, now: int, hop_id: str) -> None:
        owner = self._in_service[hop_id]
        for prio, q in self._queues[hop_id].items():
            for fid in q:
                self._add_observation(
                    BlockingObservation(
                        time=now,
                        hop_id=hop_id,
                        frame_id=fid,
                        reason=BlockReason.LINK_BUSY,
                        blocking_frame_id=owner,
                        gate_window=None,
                        detail=(
                            f"链路正被已开传的帧 {owner} 占用，传输不可抢占"
                        ),
                    )
                )

    def _start_transmission(
        self,
        now: int,
        hop_id: str,
        fid: str,
        prio: int,
        heap: list[_Event],
    ) -> None:
        queues = self._queues[hop_id]
        queues[prio].pop(0)
        if not queues[prio]:
            del queues[prio]
        self._in_service[hop_id] = fid

        idx = self._next_idx[fid]
        leg = self._legs[fid][idx]
        leg.queued = False
        leg.start_time = now
        self._next_idx[fid] = idx + 1

        end_time = now + self._hops[hop_id].transmit_time
        heapq.heappush(
            heap,
            (end_time, _ORDER_END, self._seq, "end", hop_id, fid),
        )
        self._seq += 1
        self._log(
            now,
            "transmission_start",
            fid,
            hop_id,
            f"帧 {fid}(优先级 {prio}) 在跳 {hop_id} 开传，"
            f"预计 {end_time} 发完",
        )

    # ------------------------------------------------------------------ #
    # 观测记录辅助
    # ------------------------------------------------------------------ #
    def _add_observation(self, obs: BlockingObservation) -> None:
        history = self._blocking[obs.frame_id]
        # 同一时刻同原因的重复观测只保留一条（仲裁可能被重复触发）
        if history and (
            history[-1].time == obs.time
            and history[-1].hop_id == obs.hop_id
            and history[-1].reason == obs.reason
            and history[-1].blocking_frame_id == obs.blocking_frame_id
            and history[-1].gate_window == obs.gate_window
        ):
            return
        history.append(obs)

    def _log(
        self,
        time: int,
        kind: str,
        frame_id: Optional[str],
        hop_id: Optional[str],
        detail: str,
    ) -> None:
        self._event_log.append(
            EventRecord(
                seq=len(self._event_log),
                time=time,
                kind=kind,
                frame_id=frame_id,
                hop_id=hop_id,
                detail=detail,
            )
        )

    def _has_queued(self, hop_id: str) -> bool:
        return any(q for q in self._queues[hop_id].values())

    # ------------------------------------------------------------------ #
    # 回放查询 API
    # ------------------------------------------------------------------ #
    def gate_schedule(self, hop_id: str, priority: int) -> GateSchedule:
        """暴露门控表，便于离线核对窗口计算结果。"""
        if hop_id not in self._gates:
            raise KeyError(f"未知跳: {hop_id}")
        if priority not in self._gates[hop_id]:
            raise KeyError(f"跳 {hop_id} 上优先级 {priority} 未配置门区间")
        return self._gates[hop_id][priority]

    def trace(self, frame_id: str) -> FrameTrace:
        """返回一帧整条路径的轨迹（每跳实际起止与送达情况）。"""
        self._require_frame(frame_id)
        legs = [
            HopLeg(
                hop_id=st.hop_id,
                arrival_time=st.arrival_time,
                start_time=st.start_time,
                end_time=st.end_time,
                departure_time=st.departure_time,
            )
            for st in self._legs[frame_id]
        ]
        delivered_at = (
            legs[-1].departure_time
            if legs and legs[-1].departure_time is not None
            else None
        )
        return FrameTrace(
            frame_id=frame_id,
            legs=legs,
            delivered_at=delivered_at,
            status="delivered" if delivered_at is not None else "undelivered",
        )

    def leg(self, frame_id: str, hop_id: str) -> HopLeg:
        """返回一帧在指定跳的实际起止记录；未经过该跳则报错。"""
        self._require_frame(frame_id)
        for st in self._legs[frame_id]:
            if st.hop_id == hop_id:
                return HopLeg(
                    hop_id=st.hop_id,
                    arrival_time=st.arrival_time,
                    start_time=st.start_time,
                    end_time=st.end_time,
                    departure_time=st.departure_time,
                )
        raise KeyError(f"帧 {frame_id} 的路由不经过跳 {hop_id}")

    def start_time(self, frame_id: str, hop_id: str) -> Optional[int]:
        return self.leg(frame_id, hop_id).start_time

    def end_time(self, frame_id: str, hop_id: str) -> Optional[int]:
        return self.leg(frame_id, hop_id).end_time

    def delivery_time(self, frame_id: str) -> Optional[int]:
        """最终送达时刻（含末跳传播延迟）；未送达返回 None。"""
        return self.trace(frame_id).delivered_at

    def on_time(self, frame_id: str) -> Optional[bool]:
        """是否在帧自带 deadline 内送达；未设 deadline 返回 None。"""
        fr = self._frames[frame_id]
        if fr.deadline is None:
            return None
        delivered = self.delivery_time(frame_id)
        return delivered is not None and delivered <= fr.deadline

    def blockers(self, frame_id: str) -> list[BlockingObservation]:
        """按时间顺序返回挡住该帧的全部观测（帧或门区间证据）。"""
        self._require_frame(frame_id)
        return list(self._blocking[frame_id])

    def blocker_at(
        self, frame_id: str, time: int
    ) -> Optional[BlockingObservation]:
        """返回该帧在指定时刻的等待原因；当时不在等待则返回 None。

        帧尚未到达、已经开传或已送达时均返回 None。
        """
        self._require_frame(frame_id)
        waiting = any(
            st.queued and st.start_time is None
            for st in self._legs[frame_id]
        )
        if not waiting:
            return None
        result = None
        for obs in self._blocking[frame_id]:
            if obs.time <= time:
                result = obs
            else:
                break
        return result

    def events(self) -> list[EventRecord]:
        """全局时间轴（按时刻、事件序号有序），供逐条回放。"""
        return sorted(self._event_log, key=lambda e: (e.time, e.seq))

    def frame_events(self, frame_id: str) -> list[EventRecord]:
        self._require_frame(frame_id)
        return [
            e
            for e in self.events()
            if e.frame_id == frame_id
        ]

    def _require_frame(self, frame_id: str) -> None:
        if frame_id not in self._frames:
            raise KeyError(f"未知帧: {frame_id}")


def simulate(
    hops: list[HopSpec],
    frames: list[FrameSpec],
    *,
    horizon: Optional[int] = None,
    max_events: int = _DEFAULT_MAX_EVENTS,
) -> Replayer:
    """便捷入口：构造并运行回放器。"""
    return Replayer(hops, frames, horizon=horizon, max_events=max_events)
