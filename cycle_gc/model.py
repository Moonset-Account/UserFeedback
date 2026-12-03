"""分布式引用计数循环回收模块的领域模型与基础类型。

本模块只定义纯数据结构与异常，不包含任何业务流程，便于在总线
（:mod:`cycle_gc.bus`）与回收器（:mod:`cycle_gc.collector`）之间共享。

设计背景
========
远程对象总线按引用计数释放对象。对象可能由不同服务持有，服务之间
既可能互握回调（形成跨服务引用环），也可能通过消息把句柄传递给对端。
从消息发出到接收确认之间，句柄仍算被发送方持有，因此在途消息与
根句柄、普通引用边一样都是保护源。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


@dataclass(frozen=True, slots=True)
class ObjectId:
    """全局对象标识：所属服务名 + 服务内对象名。

    冻结且带 ``slots``，可安全放入集合、作为字典键。
    """

    service: str
    name: str

    def __str__(self) -> str:  # pragma: no cover - 纯展示
        return f"{self.service}/{self.name}"


class MessageState(Enum):
    """引用传递消息的生命周期状态。"""

    IN_FLIGHT = "in_flight"
    """已发送、尚未收到接收确认，期间句柄仍算发送方持有。"""

    ACKED = "acked"
    """已确认送达，保护权转移为接收方已投递的普通持有。"""


@dataclass(frozen=True, slots=True)
class Message:
    """一次尚未完成（或已完成）的引用传递。

    ``mid`` 是业务侧给出的消息标识，**重传必须复用同一个 mid**，
    回收模块据此做幂等去重。
    """

    mid: str
    sender: ObjectId
    target: ObjectId
    state: MessageState = MessageState.IN_FLIGHT


class HoldSource(Enum):
    """对象仍被保留的保护来源分类。"""

    ROOT = "root"
    """对象本身是某服务的根句柄。"""

    EXTERNAL_EDGE = "external_edge"
    """候选集合之外的对象通过引用边持有它。"""

    IN_FLIGHT = "in_flight"
    """一条在途消息正携带该对象句柄（发送方仍持有）。"""

    RETAINED_PEER = "retained_peer"
    """自身没有直接保护，但可从某个受保护对象沿候选内部边到达。"""


@dataclass(frozen=True, slots=True)
class RetentionChain:
    """单条保留证据链。

    ``source`` 为保护源；``via`` 为从受保护对象走到当前对象所经过的
    候选内部边（源对象 -> ... -> 当前对象）。直接受保护时 ``via`` 为空元组。
    """

    source: HoldSource
    via: tuple[ObjectId, ...] = ()
    origin: Optional[ObjectId] = None
    """直接持有保护的对象（根对象/外部边起点/在途消息发送方）。"""
    mid: Optional[str] = None
    """保护来自在途消息时对应的消息标识。"""


@dataclass(frozen=True, slots=True)
class RetentionInfo:
    """一个对象在本轮试删后仍被保留的全部证据。"""

    object_id: ObjectId
    chains: tuple[RetentionChain, ...]

    @property
    def direct_sources(self) -> tuple[HoldSource, ...]:
        """直接保护源（不含沿边传播得到的间接保留）。"""
        return tuple(
            chain.source
            for chain in self.chains
            if chain.source is not HoldSource.RETAINED_PEER
        )


class CycleGCError(Exception):
    """循环回收模块所有异常的公共基类。"""


class UnknownObjectError(CycleGCError):
    """操作引用了未在总线上注册的对象。"""


class DuplicateObjectError(CycleGCError):
    """注册了已存在的对象。"""


class DuplicateMessageError(CycleGCError):
    """同一 ``mid`` 被复用，但消息内容与首次发送不一致。"""


class UnknownMessageError(CycleGCError):
    """确认或查询了一条总线从未记录过的消息。"""


class RoundStateError(CycleGCError):
    """回收轮次处于不允许该操作的阶段。"""


@dataclass(frozen=True, slots=True)
class AbortedComponent:
    """因引用版本变化而作废的候选连通分量。"""

    members: frozenset[ObjectId]
    changed_services: frozenset[str]
    """快照后版本发生变化、导致决定过期的服务集合。"""
    reason: str
    recheck_evidence: Optional[str] = None
    """终判实时复核在活图上发现的新保护描述（如有）。"""


@dataclass(frozen=True, slots=True)
class CollectionResult:
    """一轮回收的完整结论。"""

    round_id: int
    reclaimed: tuple[ObjectId, ...]
    """本轮实际释放的对象。"""
    retained: dict[ObjectId, RetentionInfo]
    """仍被保留的候选对象及其证据。"""
    aborted: tuple[AbortedComponent, ...]
    """因版本过期而整体作废的候选连通分量。"""
    versions_checked: dict[str, int]
    """终判时核对过的服务 -> 期望版本（快照时版本）。"""
    internal_holds: dict[ObjectId, int] = field(default_factory=dict)
    """试删分析中每个候选对象的内部入边计数（仅候选间引用）。"""
    external_holds: dict[ObjectId, int] = field(default_factory=dict)
    """扣除内部引用后，每个候选对象仍承受的外部持有计数。"""

    @property
    def aborted_objects(self) -> frozenset[ObjectId]:
        out: set[ObjectId] = set()
        for comp in self.aborted:
            out.update(comp.members)
        return frozenset(out)
