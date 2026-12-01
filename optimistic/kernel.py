"""乐观执行内核。

核心概念
========

* :class:`Message`：带逻辑时刻 ``time`` 与稳定身份 ``mid`` 的消息。
  分区每派生一条消息分配一个分区内单调的 ``instance``；反消息按
  ``(mid, instance)`` 精确配对。被回滚的实例号可能在重演中重新分配，
  因此同一身份的新旧处理代际另外用分区“处理尝试号”区分（见外部输出
  的 ``instance`` 字段与审计日志的 ``attempt``）。
* :class:`EventRule`：纯函数事件规则 ``(state, message) -> Effect``，
  不得修改入参，所有变化只能通过 :class:`Effect` 描述。
* 轨迹（transport trace）：:class:`Send` / :class:`Deliver` /
  :class:`Synchronize` 三类步骤，描述外部注入、在途投递与同步截面。
  回滚产生的反消息先进入在途表，由后续 ``Deliver`` 步骤决定收发交错，
  因此“撤销先到”与“连锁回滚”都可以用短轨迹确定性地构造。
* 回滚：分区收到严格早于本地已处理键 ``(time, mid)`` 的正消息时，
  或收到指向已处理消息的反消息时，恢复到该事件之前的检查点状态，
  对被撤销段历史派生的每条消息发出反消息，并把被撤销的正消息
  （反消息的原消息除外）重新放回队列等待重演。
* 反消息先到：原消息尚未到达时先缓存反消息，原消息到达即配对湮灭，
  原消息永远不会被执行；原消息已处理则回滚。
* GVT：同步截面上取各分区进度、各分区队列最早事件、在途正反消息
  时刻三者的最小值；只有效果时刻严格早于 GVT 的外部输出才提交，
  且 ``(oid, instance)`` 全局只提交一次。
"""

from __future__ import annotations

import copy
import heapq
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

INF = float("inf")


class KernelError(RuntimeError):
    """内核违反不变量时抛出（如撤销已提交输出、投递不存在的在途消息）。"""


@dataclass(frozen=True)
class Message:
    """不可变消息。

    排序键为 ``(time, mid)``，同拍事件按稳定身份排序；``instance``
    不参与排序，只用于区分同一身份重演后的不同实例。
    ``is_anti=True`` 表示反消息（撤销消息）。
    """

    mid: str
    time: int
    src: int | None
    dst: int
    content: Any = None
    instance: int = 0
    is_anti: bool = False
    kind: str = "event"

    def key(self) -> tuple[int, str]:
        return (self.time, self.mid)

    def anti(self) -> "Message":
        """返回与本消息同身份、同实例的反消息。"""
        return Message(
            mid=self.mid,
            time=self.time,
            src=self.src,
            dst=self.dst,
            content=self.content,
            instance=self.instance,
            is_anti=not self.is_anti,
            kind="anti" if not self.is_anti else "event",
        )

    def identity(self) -> tuple[str, int]:
        return (self.mid, self.instance)

    def transit_key(self) -> tuple[str, int, bool]:
        return (self.mid, self.instance, self.is_anti)


@dataclass(frozen=True)
class Derived:
    """规则派生的新消息模板（内核补齐 src 与实例号）。"""

    mid: str
    time: int
    dst: int
    content: Any = None


@dataclass(frozen=True)
class Effect:
    """纯函数规则的返回值：新状态、派生消息、外部输出模板。"""

    state: Any
    derived: tuple[Derived, ...] = ()
    outputs: tuple["OutputTemplate", ...] = ()


@dataclass(frozen=True)
class OutputTemplate:
    """外部输出模板；``oid`` 是稳定输出身份，实例号由内核按处理尝试分配。"""

    oid: str
    time: int
    content: Any = None


@runtime_checkable
class EventRule(Protocol):
    def __call__(self, state: Any, message: Message) -> Effect: ...


# ---------------------------------------------------------------------------
# 传输轨迹步骤
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Send:
    """外部向 ``dst`` 注入一条正消息（初始事件）。"""

    message: Message


@dataclass(frozen=True)
class Deliver:
    """把在途消息 ``(mid, instance, is_anti)`` 投递给其目的分区。"""

    mid: str
    instance: int
    is_anti: bool = False


@dataclass(frozen=True)
class Synchronize:
    """同步截面：按当前全局状态计算 GVT 并提交可提交的外部输出。

    ``partition_reports`` 可由调用方给出各分区上报的进度上界；
    缺省由内核用各分区本地虚拟时间代替。空闲分区可上报 ``float('inf')``
    表示不会再有更早事件。
    """

    partition_reports: dict[int, int] | None = None


# ---------------------------------------------------------------------------
# 内部数据结构
# ---------------------------------------------------------------------------


@dataclass
class _Record:
    """分区已处理事件的历史记录（检查点 + 派生去向 + 暂定输出）。"""

    message: Message
    state_before: Any
    tentative_outputs: list["_TentativeOutput"]
    sent: list[Message]  # 该事件派生并进入传输的消息（用于构造反消息）


@dataclass
class _TentativeOutput:
    oid: str
    time: int
    content: Any
    instance: int  # 分区处理尝试号：重演后的输出与旧实例可区分
    partition: int
    retracted: bool = False


@dataclass
class _Partition:
    pid: int
    state: Any
    # 待处理正消息堆，元素 (time, mid, instance, Message)
    queue: list[tuple[int, str, int, Message]] = field(default_factory=list)
    # 撤销先到：identity -> 反消息，等待原消息配对
    pending_anti: dict[tuple[str, int], Message] = field(default_factory=dict)
    # 已排队/已处理正消息身份集合
    seen_positive: set[tuple[str, int]] = field(default_factory=set)
    history: list[_Record] = field(default_factory=list)
    next_instance: int = 1
    attempt: int = 0
    lvt: int | None = None  # 本地虚拟时间（最后处理事件的逻辑时刻）


class OptimisticKernel:
    """乐观执行内核。

    参数
    ----
    partitions:
        分区 id 到初始状态的映射（会被深拷贝）。
    rule:
        纯函数事件规则，签名 ``(state, message) -> Effect``。
    """

    def __init__(
        self,
        partitions: dict[int, Any],
        rule: Callable[[Any, Message], Effect],
    ):
        self._rule = rule
        self._parts: dict[int, _Partition] = {
            pid: _Partition(pid=pid, state=copy.deepcopy(init))
            for pid, init in partitions.items()
        }
        # 在途消息：(mid, instance, is_anti) -> Message
        # 同一身份的正消息与反消息可以同时在途，投递顺序由轨迹决定。
        self._in_transit: dict[tuple[str, int, bool], Message] = {}
        # 已提交外部输出：(oid, instance) -> _TentativeOutput
        self._committed: dict[tuple[str, int], _TentativeOutput] = {}
        # 审计日志（人类可读的结构化记录，内容均为深拷贝快照）
        self.journal: list[dict[str, Any]] = []
        self._steps = 0

    # ------------------------------------------------------------------
    # 轨迹驱动
    # ------------------------------------------------------------------

    def run(self, trace: list[Any]) -> "OptimisticKernel":
        """按顺序执行一整条传输收发轨迹，返回 self。"""
        for step in trace:
            self.step(step)
        return self

    def step(self, step: Any) -> None:
        if isinstance(step, Send):
            self._send(step.message)
        elif isinstance(step, Deliver):
            self._deliver(step)
        elif isinstance(step, Synchronize):
            self.synchronize(step.partition_reports)
        else:
            raise KernelError(f"未知轨迹步骤: {step!r}")
        self._steps += 1

    # ------------------------------------------------------------------
    # 传输：发送 / 投递
    # ------------------------------------------------------------------

    def _send(self, msg: Message) -> None:
        if msg.is_anti:
            raise KernelError("Send 步骤只能注入正消息")
        if msg.dst not in self._parts:
            raise KernelError(f"未知目的分区: {msg.dst}")
        key = msg.transit_key()
        if key in self._in_transit:
            raise KernelError(f"在途身份冲突: {key}")
        self._in_transit[key] = msg
        self.journal.append(
            {"event": "send", "mid": msg.mid, "instance": msg.instance,
             "time": msg.time, "dst": msg.dst, "content": _safe(msg.content)}
        )

    def _deliver(self, step: Deliver) -> None:
        key = (step.mid, step.instance, step.is_anti)
        msg = self._in_transit.get(key)
        if msg is None:
            raise KernelError(f"投递的在途消息不存在: {key}")
        # 离开传输层，进入目的分区
        del self._in_transit[key]
        part = self._parts[msg.dst]
        self.journal.append(
            {"event": "deliver", "mid": msg.mid, "instance": msg.instance,
             "time": msg.time, "partition": part.pid, "is_anti": msg.is_anti}
        )
        self._receive(part, msg)
        self._pump(part)

    def _receive(self, part: _Partition, msg: Message) -> None:
        """消息进入分区时的正反消息配对处理。"""
        ident = msg.identity()
        if msg.is_anti:
            if ident in part.seen_positive:
                if self._is_processed(part, ident):
                    # 原消息已处理：回滚（回滚内部负责湮灭与重入队）
                    self._rollback(part, target_identity=ident)
                else:
                    # 原消息仍在队列：直接摘除配对
                    self._remove_queued(part, ident)
                    part.seen_positive.discard(ident)
                self.journal.append(
                    {"event": "annihilate", "mid": msg.mid,
                     "instance": msg.instance, "partition": part.pid}
                )
            else:
                # 撤销先到：缓存，等待原消息配对
                if ident in part.pending_anti:
                    raise KernelError(f"重复反消息: {ident}")
                part.pending_anti[ident] = msg
                self.journal.append(
                    {"event": "anti_buffered", "mid": msg.mid,
                     "instance": msg.instance, "partition": part.pid}
                )
        else:
            if ident in part.pending_anti:
                # 原消息后到：与缓存的反消息配对湮灭，永不执行
                del part.pending_anti[ident]
                self.journal.append(
                    {"event": "annihilate", "mid": msg.mid,
                     "instance": msg.instance, "partition": part.pid}
                )
                return
            if ident in part.seen_positive:
                raise KernelError(f"重复正消息: {ident}")
            part.seen_positive.add(ident)
            heapq.heappush(part.queue, (msg.time, msg.mid, msg.instance, msg))

    # ------------------------------------------------------------------
    # 乐观处理
    # ------------------------------------------------------------------

    def _next_key(self, part: _Partition) -> tuple[int, str] | None:
        if not part.queue:
            return None
        time, mid, _inst, _msg = part.queue[0]
        return (time, mid)

    def _pump(self, part: _Partition) -> None:
        """持续处理队列；队首严格早于最后已处理事件则先回滚再重演。"""
        while part.queue:
            key = self._next_key(part)
            if part.history and key < part.history[-1].message.key():
                # 迟到的正消息（严格更早，或同拍身份更靠前）
                self._rollback(part, straggler_key=key)
                continue
            _t, _m, _i, msg = heapq.heappop(part.queue)
            self._process(part, msg)

    def _process(self, part: _Partition, msg: Message) -> None:
        state_before = copy.deepcopy(part.state)
        effect = self._rule(part.state, msg)
        part.state = effect.state
        part.attempt += 1
        attempt = part.attempt

        record = _Record(
            message=msg,
            state_before=state_before,
            tentative_outputs=[],
            sent=[],
        )
        # 外部输出：用分区处理尝试号作为实例，重演后与旧实例可区分
        for tpl in effect.outputs:
            record.tentative_outputs.append(
                _TentativeOutput(
                    oid=tpl.oid,
                    time=tpl.time,
                    content=copy.deepcopy(tpl.content),
                    instance=attempt,
                    partition=part.pid,
                )
            )

        # 派生消息：内核补 src 并分配分区内单调的实例号（不随回滚回收，
        # 因此同身份的不同派生代际编号不同；旧实例由反消息精确湮灭，
        # 处理代际的可区分性另由上方处理尝试号保证）
        for d in effect.derived:
            inst = part.next_instance
            part.next_instance += 1
            out = Message(
                mid=d.mid,
                time=d.time,
                src=part.pid,
                dst=d.dst,
                content=copy.deepcopy(d.content),
                instance=inst,
            )
            key = out.transit_key()
            if key in self._in_transit:
                raise KernelError(f"派生消息身份冲突: {key}")
            self._in_transit[key] = out
            record.sent.append(out)

        part.history.append(record)
        part.lvt = msg.time
        self.journal.append(
            {"event": "process", "mid": msg.mid, "instance": msg.instance,
             "time": msg.time, "partition": part.pid,
             "attempt": attempt,
             "content": _safe(msg.content),
             "derived": [m.identity() for m in record.sent],
             "outputs": [(o.oid, o.instance) for o in record.tentative_outputs]}
        )

    # ------------------------------------------------------------------
    # 回滚
    # ------------------------------------------------------------------

    def _is_processed(self, part: _Partition, ident: tuple[str, int]) -> bool:
        return any(r.message.identity() == ident for r in part.history)

    def _remove_queued(self, part: _Partition, ident: tuple[str, int]) -> None:
        before = len(part.queue)
        part.queue = [item for item in part.queue if item[3].identity() != ident]
        if len(part.queue) == before:
            raise KernelError(f"待湮灭消息既不在历史也不在队列: {ident}")
        heapq.heapify(part.queue)

    def _rollback(
        self,
        part: _Partition,
        *,
        target_identity: tuple[str, int] | None = None,
        straggler_key: tuple[int, str] | None = None,
    ) -> None:
        """回滚受影响历史段。

        两种入口：

        * ``target_identity``：反消息指向某条已处理消息，该消息本身
          与反消息湮灭、不重入队，其后的历史全部撤销；
        * ``straggler_key``：迟到正消息，所有键严格晚于它的历史撤销，
          被撤销的正消息全部重入队等待重演。
        """
        if target_identity is not None:
            cut = next(
                (i for i, r in enumerate(part.history)
                 if r.message.identity() == target_identity),
                None,
            )
            if cut is None:
                raise KernelError(f"反消息未找到已处理原消息: {target_identity}")
            annihilate = target_identity
            target = part.history[cut].message.key()
        else:
            if straggler_key is None:
                raise KernelError("_rollback 缺少回滚目标")
            target = straggler_key
            annihilate = None
            cut = len(part.history)
            while cut > 0 and part.history[cut - 1].message.key() > target:
                cut -= 1

        if cut == len(part.history):
            raise KernelError("回滚调用未找到需要撤销的历史段")

        canceled = part.history[cut:]
        # 1. 恢复状态到受影响段之前的检查点
        part.state = copy.deepcopy(part.history[cut].state_before)
        part.lvt = part.history[cut - 1].message.time if cut > 0 else None
        # 派生实例号单调不回收：重演得到的是新实例号，旧实例由反消息
        # 精确湮灭，重演后内容不同的派生事件天然可与旧实例区分。

        anti_emitted: list[tuple[str, int]] = []
        # 2. 撤销暂定输出；对该段派生消息发出反消息（反向遍历就近撤销）
        for record in reversed(canceled):
            for tent in record.tentative_outputs:
                if (tent.oid, tent.instance) in self._committed:
                    # 已提交输出不可再回滚——GVT 保证不会发生
                    raise KernelError(
                        f"试图撤销已提交输出: {(tent.oid, tent.instance)}"
                    )
                tent.retracted = True
            for orig in reversed(record.sent):
                anti = orig.anti()
                key = anti.transit_key()
                if key in self._in_transit:
                    raise KernelError(f"反消息重复发出: {key}")
                self._in_transit[key] = anti
                anti_emitted.append(orig.identity())

        # 3. 被撤销的正消息重入队；反消息的原消息直接湮灭
        for record in canceled:
            msg = record.message
            if annihilate is not None and msg.identity() == annihilate:
                part.seen_positive.discard(annihilate)
                continue
            heapq.heappush(part.queue, (msg.time, msg.mid, msg.instance, msg))

        del part.history[cut:]
        self.journal.append(
            {"event": "rollback", "partition": part.pid,
             "to": list(target),
             "annihilate": list(annihilate) if annihilate else None,
             "canceled": [r.message.mid for r in canceled],
             "requeued": [
                 r.message.mid for r in canceled
                 if annihilate is None or r.message.identity() != annihilate
             ],
             "anti_emitted": anti_emitted}
        )

    # ------------------------------------------------------------------
    # 同步截面 / GVT / 提交
    # ------------------------------------------------------------------

    def synchronize(
        self, partition_reports: dict[int, int] | None = None
    ) -> int | float:
        """计算 GVT，提交所有效果时刻严格早于 GVT 的外部输出。"""
        candidates: list[int | float] = []
        for pid, part in self._parts.items():
            if partition_reports is not None:
                # 调用方同步截面给出的分区进度即权威值（必须覆盖全部分区）；
                # 空闲分区可上报 float('inf')
                if pid not in partition_reports:
                    raise KernelError(f"同步截面缺少分区 {pid} 的上报")
                candidates.append(partition_reports[pid])
            else:
                # 缺省截面：用本地虚拟时间，空闲分区无上界
                candidates.append(part.lvt if part.lvt is not None else INF)
            # 队列中最早的待处理正消息（缓存的反消息不阻塞 GVT）
            if part.queue:
                candidates.append(part.queue[0][0])

        # 在途正反消息的逻辑时刻都参与 GVT
        for msg in self._in_transit.values():
            candidates.append(msg.time)

        gvt = min(candidates) if candidates else INF

        newly: list[tuple[str, int]] = []
        for part in self._parts.values():
            for record in part.history:
                for tent in record.tentative_outputs:
                    if tent.retracted:
                        continue
                    ident = (tent.oid, tent.instance)
                    if ident in self._committed:
                        continue
                    # 严格早于 GVT 才提交
                    if tent.time < gvt:
                        self._committed[ident] = tent
                        newly.append(ident)

        self.journal.append(
            {"event": "sync", "gvt": gvt,
             "committed": sorted(newly),
             "in_transit": sorted(self._in_transit.keys())}
        )
        self._fossil_collect(gvt)
        return gvt

    def _fossil_collect(self, gvt: int | float) -> None:
        """回收事件与输出时刻均早于 GVT 的历史，保留回滚检查点边界。"""
        for part in self._parts.values():
            cut = 0
            while cut < len(part.history):
                rec = part.history[cut]
                latest_out = max(
                    (o.time for o in rec.tentative_outputs),
                    default=rec.message.time,
                )
                if rec.message.time < gvt and latest_out < gvt:
                    cut += 1
                else:
                    break
            if cut:
                if cut < len(part.history):
                    # 保留剩余最早记录的回滚前状态作为新检查点边界
                    boundary = copy.deepcopy(part.history[cut].state_before)
                else:
                    # 整段历史都成为化石：边界就是当前已提交状态
                    boundary = copy.deepcopy(part.state)
                del part.history[:cut]
                if part.history:
                    part.history[0].state_before = boundary
                self.journal.append(
                    {"event": "fossil_collect", "partition": part.pid,
                     "collected": cut}
                )

    # ------------------------------------------------------------------
    # 只读观测接口
    # ------------------------------------------------------------------

    @property
    def partitions(self) -> dict[int, _Partition]:
        return self._parts

    def state(self, pid: int) -> Any:
        return copy.deepcopy(self._parts[pid].state)

    def states(self) -> dict[int, Any]:
        return {pid: copy.deepcopy(p.state) for pid, p in self._parts.items()}

    def in_transit(self) -> list[Message]:
        return sorted(
            self._in_transit.values(),
            key=lambda m: (m.time, m.mid, m.instance, m.is_anti),
        )

    def pending_anti(self, pid: int) -> list[tuple[str, int]]:
        return sorted(self._parts[pid].pending_anti)

    def rollback_count(self) -> int:
        return sum(1 for e in self.journal if e["event"] == "rollback")

    def events(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.journal if e["event"] == name]

    def committed(self) -> list[_TentativeOutput]:
        return [self._committed[k] for k in sorted(self._committed)]

    def committed_events(self) -> list[tuple[int, str, Any, int]]:
        """已提交输出，按 ``(time, oid, instance)`` 排序。"""
        return [
            (o.time, o.oid, copy.deepcopy(o.content), o.instance)
            for o in sorted(
                self._committed.values(),
                key=lambda o: (o.time, o.oid, o.instance),
            )
        ]


def _safe(value: Any) -> Any:
    """日志中保存内容的深拷贝，避免后续状态变更污染审计记录。"""
    return copy.deepcopy(value)
