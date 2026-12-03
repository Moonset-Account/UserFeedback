"""可逐步驱动的跨服务循环回收器。

回收流程刻意拆成三个可独立驱动的步骤，对应一次回收轮次
（:class:`CollectionRound`）的生命周期：

1. :meth:`CycleCollector.start_round` —— 拍下总线快照，锁定本轮视图与
   各服务引用版本；
2. :meth:`CollectionRound.analyze` —— 试删。先扣除候选对象之间的内部
   引用，再把仍受**根句柄 / 候选外部边 / 在途消息**保护的对象作为种子，
   沿候选内部边传播保留闭包；闭包之外的候选按无向内部边切成若干独立
   连通分量（每个封闭环一个分量）；
3. :meth:`CollectionRound.finalize` —— 正式回收前逐个分量核对相关服务
   的引用版本，版本变化即作废该分量的过期决定；同时在活总线上做一次
   实时保护复核兜底。通过核对的分量才真正释放。

试删分析完全基于不可变快照，因此步骤 2 与步骤 3 之间业务随意增连、
断连、接回根、重传消息都不会污染分析结论，只会在终判版本核对处被
如实发现。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from .bus import BusSnapshot, ReferenceBus
from .model import (
    AbortedComponent,
    CollectionResult,
    HoldSource,
    ObjectId,
    RetentionChain,
    RetentionInfo,
    RoundStateError,
    UnknownObjectError,
)


class RoundPhase(Enum):
    CREATED = "created"
    ANALYZED = "analyzed"
    FINALIZED = "finalized"


@dataclass(slots=True)
class TrialReport:
    """试删分析的中间产物，可在正式回收前检查。"""

    candidates: frozenset[ObjectId]
    internal_holds: dict[ObjectId, int]
    external_holds: dict[ObjectId, int]
    retained: dict[ObjectId, RetentionInfo]
    garbage_components: tuple[frozenset[ObjectId], ...]
    # 候选内部边的无向邻接表，连通分量切分与诊断共用
    internal_adjacency: dict[ObjectId, frozenset[ObjectId]]

    @property
    def garbage(self) -> frozenset[ObjectId]:
        out: set[ObjectId] = set()
        for comp in self.garbage_components:
            out.update(comp)
        return frozenset(out)


class CollectionRound:
    """一次可逐步驱动的回收轮次。"""

    def __init__(self, round_id: int, bus: ReferenceBus, snapshot: BusSnapshot) -> None:
        self._round_id = round_id
        self._bus = bus
        self._snapshot = snapshot
        self._phase = RoundPhase.CREATED
        self._report: Optional[TrialReport] = None
        self._result: Optional[CollectionResult] = None

    # ------------------------------------------------------------------ #
    # 属性视图
    # ------------------------------------------------------------------ #
    @property
    def round_id(self) -> int:
        return self._round_id

    @property
    def phase(self) -> RoundPhase:
        return self._phase

    @property
    def snapshot(self) -> BusSnapshot:
        return self._snapshot

    @property
    def report(self) -> Optional[TrialReport]:
        return self._report

    @property
    def result(self) -> Optional[CollectionResult]:
        return self._result

    # ------------------------------------------------------------------ #
    # 步骤 2：试删分析
    # ------------------------------------------------------------------ #
    def analyze(self, candidates: Iterable[ObjectId]) -> TrialReport:
        """对候选批执行试删，返回 :class:`TrialReport`。

        分析只读快照，不触碰活总线，可在业务并发改边时安全调用。
        """
        if self._phase is not RoundPhase.CREATED:
            raise RoundStateError(
                f"round {self._round_id} already analyzed/finalized"
            )

        candidate_set = frozenset(candidates)
        snapshot = self._snapshot
        unknown = [obj for obj in candidate_set if obj not in snapshot.objects]
        if unknown:
            raise UnknownObjectError(
                f"candidates not registered in bus: {[str(o) for o in unknown]}"
            )

        # --- 1. 统计候选内部入边持有 -----------------------------------
        internal_holds: dict[ObjectId, int] = {obj: 0 for obj in candidate_set}
        adjacency: dict[ObjectId, set[ObjectId]] = {obj: set() for obj in candidate_set}
        for src in candidate_set:
            for dst in snapshot.edges.get(src, frozenset()):
                if dst in candidate_set:
                    internal_holds[dst] += 1
                    adjacency[src].add(dst)
                    adjacency[dst].add(src)

        # --- 2. 扣除内部引用后，找仍承受外部持有的种子 -----------------
        direct_chains: dict[ObjectId, list[RetentionChain]] = {
            obj: [] for obj in candidate_set
        }
        external_holds: dict[ObjectId, int] = {obj: 0 for obj in candidate_set}

        # 2a. 根句柄直接保护
        for obj in candidate_set:
            if obj in snapshot.roots:
                external_holds[obj] += 1
                direct_chains[obj].append(
                    RetentionChain(source=HoldSource.ROOT, origin=obj)
                )

        # 2b. 候选集合之外的对象通过引用边持有
        for obj in candidate_set:
            for src in snapshot.reverse_edges.get(obj, frozenset()):
                if src not in candidate_set:
                    external_holds[obj] += 1
                    direct_chains[obj].append(
                        RetentionChain(
                            source=HoldSource.EXTERNAL_EDGE, origin=src
                        )
                    )

        # 2c. 在途消息：发出到确认之间句柄仍算发送方持有。
        #     发送方本身也在候选集合内时，这是候选内部持有（与内部边
        #     同语义），不计入外部持有；只有候选之外的发送方才提供保护。
        for msg in snapshot.in_flight:
            if msg.target in candidate_set and msg.sender not in candidate_set:
                external_holds[msg.target] += 1
                direct_chains[msg.target].append(
                    RetentionChain(
                        source=HoldSource.IN_FLIGHT,
                        origin=msg.sender,
                        mid=msg.mid,
                    )
                )

        # --- 3. 从种子沿候选内部边传播保留闭包 -------------------------
        # 边 A -> B 表示 A 持有 B；A 受保护则它发出的引用仍真实存在，
        # 因此传播沿出边方向进行。
        retained: dict[ObjectId, RetentionInfo] = {}
        propagated_via: dict[ObjectId, tuple[ObjectId, ...]] = {}
        queue: deque[ObjectId] = deque()

        for obj in candidate_set:
            if direct_chains[obj]:
                queue.append(obj)
                propagated_via[obj] = ()

        while queue:
            cur = queue.popleft()
            for dst in snapshot.edges.get(cur, frozenset()):
                if dst not in candidate_set or dst in propagated_via:
                    continue
                propagated_via[dst] = propagated_via[cur] + (cur,)
                queue.append(dst)

        for obj in candidate_set:
            chains = list(direct_chains[obj])
            if obj in propagated_via and propagated_via[obj]:
                # 间接保留：经由受保护对象沿内部边到达
                via = propagated_via[obj]
                seed = via[0]
                seed_origin = direct_chains[seed][0].origin if direct_chains[seed] else seed
                chains.append(
                    RetentionChain(
                        source=HoldSource.RETAINED_PEER,
                        via=via,
                        origin=seed_origin,
                    )
                )
            if chains:
                retained[obj] = RetentionInfo(object_id=obj, chains=tuple(chains))

        # --- 4. 闭包之外的候选按无向内部边切独立连通分量 ---------------
        garbage = candidate_set - frozenset(retained)
        components: list[frozenset[ObjectId]] = []
        seen: set[ObjectId] = set()
        for start in garbage:
            if start in seen:
                continue
            members: set[ObjectId] = set()
            comp_queue: deque[ObjectId] = deque([start])
            while comp_queue:
                cur = comp_queue.popleft()
                if cur in members:
                    continue
                members.add(cur)
                for nxt in adjacency[cur]:
                    if nxt in garbage and nxt not in members:
                        comp_queue.append(nxt)
            seen.update(members)
            components.append(frozenset(members))

        frozen_adjacency = {obj: frozenset(nb) for obj, nb in adjacency.items()}
        report = TrialReport(
            candidates=candidate_set,
            internal_holds=dict(internal_holds),
            external_holds=dict(external_holds),
            retained=retained,
            garbage_components=tuple(components),
            internal_adjacency=frozen_adjacency,
        )
        self._report = report
        self._phase = RoundPhase.ANALYZED
        return report

    # ------------------------------------------------------------------ #
    # 步骤 3：版本核对 + 实时复核 + 正式回收
    # ------------------------------------------------------------------ #
    def finalize(self) -> CollectionResult:
        """核对引用版本并回收仍确认为垃圾的连通分量。

        每个候选连通分量**独立**核对、独立结论：一个环过期作废不影响
        同批其他封闭环的回收。
        """
        if self._phase is RoundPhase.FINALIZED:
            raise RoundStateError(f"round {self._round_id} already finalized")
        if self._phase is not RoundPhase.ANALYZED or self._report is None:
            raise RoundStateError("call analyze() before finalize()")

        report = self._report
        snapshot = self._snapshot
        live = self._bus.snapshot()  # 终判时刻的活总线视图

        aborted: list[AbortedComponent] = []
        to_reclaim: set[ObjectId] = set()
        versions_checked: dict[str, int] = {}

        for component in report.garbage_components:
            involved = self._involved_services(component, snapshot)
            for service in involved:
                # 记录快照时期望版本；后写不覆盖，保持“核对项”语义
                versions_checked.setdefault(service, snapshot.versions.get(service, 0))

            changed = frozenset(
                service
                for service in involved
                if live.versions.get(service, 0) != snapshot.versions.get(service, 0)
            )
            evidence = self._live_protection_evidence(component, live)

            if changed or evidence is not None:
                reason = (
                    "reference versions changed since snapshot: "
                    f"{sorted(changed)}"
                    if changed
                    else "live recheck found a new protection"
                )
                aborted.append(
                    AbortedComponent(
                        members=component,
                        changed_services=changed,
                        reason=reason,
                        recheck_evidence=evidence,
                    )
                )
            else:
                to_reclaim.update(component)

        reclaimed_tuple = tuple(sorted(to_reclaim, key=lambda o: (o.service, o.name)))
        if to_reclaim:
            self._bus.release_objects(frozenset(to_reclaim))

        self._result = CollectionResult(
            round_id=self._round_id,
            reclaimed=reclaimed_tuple,
            retained=dict(report.retained),
            aborted=tuple(aborted),
            versions_checked=dict(versions_checked),
            internal_holds=dict(report.internal_holds),
            external_holds=dict(report.external_holds),
        )
        self._phase = RoundPhase.FINALIZED
        return self._result

    # ------------------------------------------------------------------ #
    # 内部辅助
    # ------------------------------------------------------------------ #
    @staticmethod
    def _involved_services(
        component: frozenset[ObjectId], snapshot: BusSnapshot
    ) -> frozenset[str]:
        """收集分量结论依赖到的全部服务。

        除分量成员所属服务外，还包括快照时刻对成员持有入边的外部
        对象所属服务、以及在途消息涉及的服务——这些服务的任何版本
        变化都可能改变分量的可达性。
        """
        services: set[str] = {obj.service for obj in component}
        for obj in component:
            for src in snapshot.reverse_edges.get(obj, frozenset()):
                services.add(src.service)
        for msg in snapshot.in_flight:
            if msg.target in component:
                services.add(msg.sender.service)
                services.add(msg.target.service)
        return frozenset(services)

    @staticmethod
    def _live_protection_evidence(
        component: frozenset[ObjectId], live: BusSnapshot
    ) -> Optional[str]:
        """在终判时刻的活图上复核分量是否已获得新保护。"""
        evidence: list[str] = []
        for obj in component:
            if obj not in live.objects:
                # 对象已不在活总线上（理论上由版本变化先行捕获）
                evidence.append(f"{obj} vanished from live bus")
                continue
            if obj in live.roots:
                evidence.append(f"{obj} is now a live root")
            for src in live.reverse_edges.get(obj, frozenset()):
                if src not in component and src in live.objects:
                    evidence.append(f"live external edge {src} -> {obj}")
            for msg in live.in_flight:
                if msg.target == obj:
                    evidence.append(
                        f"live in-flight message {msg.mid} carrying {obj}"
                    )
        return "; ".join(evidence) if evidence else None


class CycleCollector:
    """回收轮次工厂；持有轮次计数。"""

    def __init__(self, bus: ReferenceBus) -> None:
        self._bus = bus
        self._next_id = 1

    @property
    def bus(self) -> ReferenceBus:
        return self._bus

    def start_round(self) -> CollectionRound:
        """步骤 1：拍快照并开启一轮回收。"""
        snapshot = self._bus.snapshot()
        round_ = CollectionRound(self._next_id, self._bus, snapshot)
        self._next_id += 1
        return round_

    def collect(self, candidates: Iterable[ObjectId]) -> CollectionResult:
        """便捷接口：一轮内顺序跑完 快照 -> 试删 -> 终判。"""
        round_ = self.start_round()
        round_.analyze(candidates)
        return round_.finalize()
