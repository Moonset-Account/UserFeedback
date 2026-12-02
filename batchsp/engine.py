"""BSP 超步执行引擎。

屏障语义（硬性约束）：

* 超步 ``s`` 内顶点只能读取超步 ``s-1`` 屏障快照中的距离；
* 超步 ``s`` 内产生的全部更新与消息先暂存，屏障时刻一次性提交；
* 因此同一分片内先计算的顶点也不可能把本轮的新距离“顺手”传给后计算的顶点；
* 消息按收件箱分组，经 :class:`~batchsp.transport.ArrivalPolicy` 排序/复制后
  才投递，重复消息由顶点以取最小值的方式幂等消化。

超步编号：``0`` 为源点自举轮，此后每轮松弛一次。n 个顶点的图执行到
第 ``n`` 轮为止——第 ``n`` 轮仍能改进距离的顶点必然可从某个负环到达，
交由 :mod:`batchsp.shortest_path` 做最终分类。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .graph import Graph, PartitionMap
from .transport import ArrivalPolicy, DefaultArrivalPolicy, Message


@dataclass(frozen=True)
class BarrierSnapshot:
    """一次屏障之后的完整可迁移状态。

    消息按接收顶点 id 寻址，因此快照在新分片映射下恢复时语义不变：
    分片只决定“谁来执行”，不决定“消息送给谁”。
    """

    superstep: int
    """下一个待执行的超步编号。"""
    source: Any
    """单源源点 id（显式记录，恢复时无需启发式猜测）。"""
    distances: dict[Any, int]
    """屏障时刻各顶点的有限候选距离（未到达的顶点不在字典中）。"""
    pred_edge: dict[Any, Any]
    """顶点当前距离对应的前驱边 id（源点对应 ``None``）。"""
    pending: tuple[Message, ...]
    """已发出、待下一个超步投递的消息。"""
    partition: dict[Any, Any]
    """屏障时刻的分片映射（顶点 id -> 分片 id）。"""
    idle: bool = False
    """屏障后是否已无任何可做的工作（自然停机）。"""
    history: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    """截至当前各超步的执行轨迹（只读快照副本）。"""


class Engine:
    """按超步推进的批处理执行引擎。"""

    def __init__(
        self,
        graph: Graph,
        partitions: PartitionMap,
        source: Any,
        arrival_policy: Optional[ArrivalPolicy] = None,
    ) -> None:
        if not graph.has_vertex(source):
            raise KeyError(f"source vertex {source!r} not in graph")
        for v in graph.vertices:
            partitions.partition_of(v)  # 缺映射会抛 KeyError
        self.graph = graph
        self.partitions = partitions
        self.source = source
        self.policy = arrival_policy or DefaultArrivalPolicy()

        # 屏障状态：超步 0 尚未执行。
        self.superstep = 0
        self.distances: dict[Any, int] = {}
        self.pred_edge: dict[Any, Any] = {}
        self.pending: list[Message] = []
        self.idle = False
        self.history: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ #
    # 快照 / 迁移
    # ------------------------------------------------------------------ #
    def snapshot(self) -> BarrierSnapshot:
        """捕获当前屏障快照（深拷贝可变部分）。"""
        return BarrierSnapshot(
            superstep=self.superstep,
            source=self.source,
            distances=dict(self.distances),
            pred_edge=dict(self.pred_edge),
            pending=tuple(self.pending),
            partition=self.partitions.as_dict(),
            idle=self.idle,
            history=tuple(dict(h) for h in self.history),
        )

    @classmethod
    def from_snapshot(
        cls,
        graph: Graph,
        snap: BarrierSnapshot,
        arrival_policy: Optional[ArrivalPolicy] = None,
        partitions: Optional[PartitionMap] = None,
    ) -> "Engine":
        """从屏障快照恢复；可同时给出新的分片映射（超步间重新分片）。"""
        part = partitions or PartitionMap(snap.partition)
        for v in graph.vertices:
            part.partition_of(v)
        eng = cls(graph, part, snap.source, arrival_policy or DefaultArrivalPolicy())
        eng.superstep = snap.superstep
        eng.distances = dict(snap.distances)
        eng.pred_edge = dict(snap.pred_edge)
        eng.pending = list(snap.pending)
        eng.idle = snap.idle
        eng.history = [dict(h) for h in snap.history]
        return eng

    def reshard(self, new_partitions: PartitionMap) -> "Engine":
        """在两个超步之间迁移分片，返回续算引擎，自身状态不变。"""
        return type(self).from_snapshot(
            self.graph, self.snapshot(), self.policy, new_partitions
        )

    # ------------------------------------------------------------------ #
    # 单超步执行
    # ------------------------------------------------------------------ #
    def step(self) -> dict[str, Any]:
        """执行一个超步并在屏障处提交，返回该轮轨迹。

        引擎停机后再调用会抛出 :class:`RuntimeError`。
        """
        if self.idle:
            raise RuntimeError("engine has halted (idle)")
        if self.superstep == 0:
            record = self._bootstrap()
        else:
            record = self._relax()
        self.history.append(record)
        self.superstep += 1
        if not self.pending:
            self.idle = True
        self.policy.reset()
        return record

    def run(self, max_supersteps: Optional[int] = None) -> BarrierSnapshot:
        """连续执行超步，返回停机或达到轮数上限时的屏障快照。

        :param max_supersteps: 执行的超步总数上限（含超步 0）。
            默认 ``len(graph) + 1``，即保证第 ``n`` 轮松弛得以执行，
            以便识别负环可达点。
        """
        cap = len(self.graph) + 1 if max_supersteps is None else max_supersteps
        while self.superstep < cap and not self.idle:
            self.step()
        return self.snapshot()

    # ------------------------------------------------------------------ #
    # 内部：超步 0 源点自举
    # ------------------------------------------------------------------ #
    def _bootstrap(self) -> dict[str, Any]:
        staged_dist: dict[Any, int] = {self.source: 0}
        staged_pred: dict[Any, Any] = {self.source: None}
        emitted: list[Message] = []
        for e in self.graph.outgoing(self.source):
            emitted.append(
                Message(
                    sender=self.source,
                    recipient=e.dst,
                    value=e.weight,
                    via_edge=e.edge_id,
                    superstep=1,
                )
            )
        delivered_log: list[tuple[Any, tuple[Message, ...]]] = []
        self._commit(staged_dist, staged_pred, emitted)
        return {
            "superstep": 0,
            "delivered": delivered_log,
            "updated": {self.source: 0},
            "emitted": tuple(emitted),
        }

    # ------------------------------------------------------------------ #
    # 内部：超步 s >= 1 的一轮松弛
    # ------------------------------------------------------------------ #
    def _relax(self) -> dict[str, Any]:
        s = self.superstep
        # 1) 屏障处按收件箱分组（消息本就属于本轮）。
        inboxes: dict[Any, list[Message]] = {}
        for m in self.pending:
            if m.superstep != s:
                raise RuntimeError(
                    f"message for superstep {m.superstep} found in inbox of {s}"
                )
            inboxes.setdefault(m.recipient, []).append(m)

        # 2) 有消息的顶点被唤醒；分片顺序、分片内顶点顺序均确定。
        targets = [
            v
            for p in self.partitions.partitions
            for v in self.partitions.vertices_of(p)
            if v in inboxes
        ]

        staged_dist: dict[Any, int] = {}
        staged_pred: dict[Any, Any] = {}
        emitted: list[Message] = []
        delivered_log: list[tuple[Any, tuple[Message, ...]]] = []
        updated: dict[Any, int] = {}

        # 整个超步期间只读 self.distances 这份“上一轮快照”。
        old_distances = self.distances
        for v in targets:
            delivery = tuple(self.policy.order(inboxes[v]))
            delivered_log.append((v, delivery))

            best = min(m.value for m in delivery)
            current = old_distances.get(v)
            if current is not None and best >= current:
                # 没有改进：不更新、不转发（当前距离此前轮次已传播过）。
                continue

            winning_edge = next(m.via_edge for m in delivery if m.value == best)
            staged_dist[v] = best
            staged_pred[v] = winning_edge
            updated[v] = best
            # 用本轮新值发下一轮消息——下一轮屏障前任何人都读不到它。
            for e in self.graph.outgoing(v):
                emitted.append(
                    Message(
                        sender=v,
                        recipient=e.dst,
                        value=best + e.weight,
                        via_edge=e.edge_id,
                        superstep=s + 1,
                    )
                )

        self._commit(staged_dist, staged_pred, emitted)
        return {
            "superstep": s,
            "delivered": delivered_log,
            "updated": updated,
            "emitted": tuple(emitted),
        }

    def _commit(
        self,
        staged_dist: dict[Any, int],
        staged_pred: dict[Any, Any],
        emitted: list[Message],
    ) -> None:
        """屏障提交：所有顶点计算完毕后，状态才一次性可见。"""
        self.distances.update(staged_dist)
        self.pred_edge.update(staged_pred)
        self.pending = emitted
