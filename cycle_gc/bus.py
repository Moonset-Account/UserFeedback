"""跨服务对象引用总线。

总线维护四类可变状态：

1. 各服务注册的对象及其**根句柄**集合（roots）；
2. 对象之间的有向引用边（一条边即一次引用计数持有）；
3. 引用传递消息及其生命周期（在途 / 已确认）；
4. 每个服务单调递增的**引用版本号**——任何会改变可达性判定的业务
   操作（增边、断边、根增删、消息发送与确认、对象释放）都会令相关
   服务版本 +1，回收器据此作废试删期间过期的决定。

“发出到接收确认之间，在途句柄仍算持有”由 :meth:`ReferenceBus.snapshot`
统一体现：快照会把所有 ``IN_FLIGHT`` 消息作为持有边纳入。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .model import (
    DuplicateMessageError,
    DuplicateObjectError,
    Message,
    MessageState,
    ObjectId,
    UnknownMessageError,
    UnknownObjectError,
)


@dataclass(frozen=True, slots=True)
class BusSnapshot:
    """某一时刻总线可达性状态的不可变深拷贝。

    回收轮次持有快照做试删分析，业务后续的增连/断连不会污染快照；
    终判时再拿快照里的服务版本与活总线核对。
    """

    objects: frozenset[ObjectId]
    roots: frozenset[ObjectId]
    # 有向边 src -> 去重后的目标集合
    edges: dict[ObjectId, frozenset[ObjectId]]
    # 反向索引 target -> 来源集合，外部持有判定用
    reverse_edges: dict[ObjectId, frozenset[ObjectId]]
    in_flight: tuple[Message, ...]
    acked_messages: tuple[Message, ...]
    versions: dict[str, int]


class ReferenceBus:
    """可被业务逐步驱动的引用计数总线。"""

    def __init__(self) -> None:
        self._objects: set[ObjectId] = set()
        self._roots: set[ObjectId] = set()
        self._out: dict[ObjectId, set[ObjectId]] = {}
        self._in: dict[ObjectId, set[ObjectId]] = {}
        self._messages: dict[str, Message] = {}
        self._versions: dict[str, int] = {}

    # ------------------------------------------------------------------ #
    # 基础注册与查询
    # ------------------------------------------------------------------ #
    def register(self, obj: ObjectId, *, root: bool = False) -> None:
        """在总线上注册对象；``root=True`` 时同时登记为根句柄。"""
        if obj in self._objects:
            raise DuplicateObjectError(f"object already registered: {obj}")
        self._objects.add(obj)
        self._out.setdefault(obj, set())
        self._in.setdefault(obj, set())
        self._versions.setdefault(obj.service, 0)
        if root:
            self._roots.add(obj)
            self._bump(obj.service)

    def exists(self, obj: ObjectId) -> bool:
        return obj in self._objects

    def version_of(self, service: str) -> int:
        """返回服务当前引用版本（未见过的服务版本视为 0）。"""
        return self._versions.get(service, 0)

    @property
    def objects(self) -> frozenset[ObjectId]:
        return frozenset(self._objects)

    @property
    def roots(self) -> frozenset[ObjectId]:
        return frozenset(self._roots)

    def outgoing(self, obj: ObjectId) -> frozenset[ObjectId]:
        self._require(obj)
        return frozenset(self._out[obj])

    def incoming(self, obj: ObjectId) -> frozenset[ObjectId]:
        self._require(obj)
        return frozenset(self._in[obj])

    def messages(self) -> tuple[Message, ...]:
        return tuple(self._messages.values())

    # ------------------------------------------------------------------ #
    # 根句柄
    # ------------------------------------------------------------------ #
    def add_root(self, obj: ObjectId) -> None:
        """把对象接回根（环临时接回根即走此接口）。"""
        self._require(obj)
        if obj not in self._roots:
            self._roots.add(obj)
            self._bump(obj.service)

    def drop_root(self, obj: ObjectId) -> None:
        """摘除根句柄；若对象仍被其他边持有则继续存活。"""
        self._require(obj)
        if obj in self._roots:
            self._roots.discard(obj)
            self._bump(obj.service)

    # ------------------------------------------------------------------ #
    # 引用边（业务增连 / 断连）
    # ------------------------------------------------------------------ #
    def connect(self, src: ObjectId, dst: ObjectId) -> None:
        """新增一条引用边 ``src -> dst``，重复添加按一次计数（幂等）。"""
        self._require(src)
        self._require(dst)
        if dst not in self._out[src]:
            self._out[src].add(dst)
            self._in[dst].add(src)
            # 边的两个端点服务的引用视图都发生了变化
            self._bump(src.service)
            if dst.service != src.service:
                self._bump(dst.service)

    def disconnect(self, src: ObjectId, dst: ObjectId) -> None:
        """删除引用边；边不存在时静默返回，保证业务重试安全。"""
        if src not in self._objects or dst not in self._objects:
            return
        if dst in self._out[src]:
            self._out[src].discard(dst)
            self._in[dst].discard(src)
            self._bump(src.service)
            if dst.service != src.service:
                self._bump(dst.service)

    # ------------------------------------------------------------------ #
    # 引用传递消息：发送 / 重传 / 确认
    # ------------------------------------------------------------------ #
    def send_message(
        self,
        mid: str,
        sender: ObjectId,
        target: ObjectId,
    ) -> Message:
        """发送一条引用传递消息，返回总线记录。

        重传规则：相同 ``mid`` 必须携带完全相同的发送方与目标，总线
        幂等返回原消息（状态保持在途或已确认），不会制造第二条在途
        持有。内容不一致则抛出 :class:`DuplicateMessageError`。
        """
        self._require(sender)
        self._require(target)
        existing = self._messages.get(mid)
        if existing is not None:
            if existing.sender != sender or existing.target != target:
                raise DuplicateMessageError(
                    f"mid {mid!r} reused with different payload"
                )
            # 幂等重传：不改变状态、不重复计数、不重复推进版本
            return existing
        msg = Message(mid=mid, sender=sender, target=target)
        self._messages[mid] = msg
        # 在途期间发送方仍持有 target 的句柄
        self._bump(sender.service)
        if target.service != sender.service:
            self._bump(target.service)
        return msg

    def acknowledge(self, mid: str) -> Message:
        """确认消息送达。

        确认后在途保护消失，取而代之的是接收方已投递持有——本实现把
        它物化为一条 ``sender -> target`` 的普通引用边（若尚不存在），
        这样后续试删会自然把它识别为候选外部边或内部边。
        重复确认幂等。
        """
        existing = self._messages.get(mid)
        if existing is None:
            raise UnknownMessageError(f"unknown message id: {mid!r}")
        if existing.state is MessageState.ACKED:
            return existing
        acked = Message(
            mid=existing.mid,
            sender=existing.sender,
            target=existing.target,
            state=MessageState.ACKED,
        )
        self._messages[mid] = acked
        # 在途持有转为已投递引用
        self.connect(existing.sender, existing.target)
        # connect 已推进两端服务版本，这里无需再 bump
        return acked

    def message_state(self, mid: str) -> Optional[MessageState]:
        msg = self._messages.get(mid)
        return None if msg is None else msg.state

    # ------------------------------------------------------------------ #
    # 快照与回收
    # ------------------------------------------------------------------ #
    def snapshot(self) -> BusSnapshot:
        """深拷贝当前全部可达性状态，供回收轮次试删分析使用。"""
        edges = {obj: frozenset(self._out[obj]) for obj in self._objects}
        reverse = {obj: frozenset(self._in[obj]) for obj in self._objects}
        in_flight = tuple(
            msg for msg in self._messages.values() if msg.state is MessageState.IN_FLIGHT
        )
        acked = tuple(
            msg for msg in self._messages.values() if msg.state is MessageState.ACKED
        )
        return BusSnapshot(
            objects=frozenset(self._objects),
            roots=frozenset(self._roots),
            edges=edges,
            reverse_edges=reverse,
            in_flight=in_flight,
            acked_messages=acked,
            versions=dict(self._versions),
        )

    def release_objects(self, objs: frozenset[ObjectId]) -> None:
        """回收器专用：释放经终判确认的垃圾对象。

        清理对象自身、根登记、全部出入边以及以该对象为发送方或目标
        的消息。被释放对象所属服务版本推进一次。
        """
        if not objs:
            return
        touched_services: set[str] = set()
        for obj in objs:
            if obj not in self._objects:
                continue
            touched_services.add(obj.service)
            for dst in self._out.pop(obj, ()):  # 删除出边
                self._in.get(dst, set()).discard(obj)
                touched_services.add(dst.service)
            for src in self._in.pop(obj, ()):  # 删除入边
                self._out.get(src, set()).discard(obj)
                touched_services.add(src.service)
            self._roots.discard(obj)
            self._objects.discard(obj)
        # 清理涉及被释放对象的消息
        dead_mids = [
            mid
            for mid, msg in self._messages.items()
            if msg.sender in objs or msg.target in objs
        ]
        for mid in dead_mids:
            msg = self._messages.pop(mid)
            touched_services.add(msg.sender.service)
            touched_services.add(msg.target.service)
        for service in touched_services:
            self._bump(service)

    # ------------------------------------------------------------------ #
    # 内部辅助
    # ------------------------------------------------------------------ #
    def _require(self, obj: ObjectId) -> None:
        if obj not in self._objects:
            raise UnknownObjectError(f"unknown object: {obj}")

    def _bump(self, service: str) -> None:
        self._versions[service] = self._versions.get(service, 0) + 1
