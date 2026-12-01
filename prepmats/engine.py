"""协调引擎: 发送/回执/锁定/撤销规则、掉电重放与状态查询。

事件溯源
========
Workbench 把每一次状态变化追加为不可变事件 (``Reserved`` / ``Locked`` /
``Sent`` / ``ReceiptDelivered`` / ``Consumed`` / ``Revoked``)。
``to_durable()`` 导出事件日志, ``from_durable()`` 在全新进程中重放,
等价于一次掉电恢复。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from prepmats.allocator import Allocator
from prepmats.exceptions import (
    ReplayError,
    RevocationError,
    UnknownInstanceError,
    WorkbenchError,
)
from prepmats.graph import Graph, Mul
from prepmats.store import MaterialState, PartyStore


def payload_hash(payload: bytes) -> str:
    """对轮次消息载荷计算摘要 (SHA-256), 用于重放一致性比对。"""
    if not isinstance(payload, (bytes, bytearray)):
        raise WorkbenchError("消息载荷必须是 bytes")
    return hashlib.sha256(bytes(payload)).hexdigest()


# ----------------------------------------------------------------------
# 发送日志 (每方一份, 持久)
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class SentRecord:
    """一条已对外发出的轮次消息记录。"""

    party: str
    instance_id: str
    material_id: int
    round_no: int
    payload_hash: str


class SendJournal:
    """单个参与方的持久发送日志。"""

    def __init__(self, party: str):
        self.party = party
        self._records: Dict[str, SentRecord] = {}

    def key(self, instance_id: str) -> str:
        return f"{self.party}:{instance_id}"

    def record_for(self, instance_id: str) -> Optional[SentRecord]:
        return self._records.get(self.key(instance_id))

    def has_sent(self, instance_id: str) -> bool:
        return self.key(instance_id) in self._records

    def append_or_replay(
        self, instance_id: str, material_id: int, round_no: int, payload: bytes
    ) -> SentRecord:
        """登记一次发送; 同实例同材料同载荷的重发幂等通过。"""
        digest = payload_hash(payload)
        key = self.key(instance_id)
        existing = self._records.get(key)
        if existing is not None:
            if (
                existing.material_id != material_id
                or existing.payload_hash != digest
            ):
                # 只能重发原消息; 换材料或换载荷都视为非法重放。
                raise ReplayError(
                    f"方 {self.party!r} 实例 {instance_id!r} 的重放与已发消息"
                    f"不一致 (材料 {existing.material_id}->{material_id} 或载荷不同)"
                )
            return existing
        record = SentRecord(
            party=self.party,
            instance_id=instance_id,
            material_id=material_id,
            round_no=round_no,
            payload_hash=digest,
        )
        self._records[key] = record
        return record

    def restore(self, record: SentRecord) -> None:
        """事件重放入口。"""
        self._records[self.key(record.instance_id)] = record

    def all_records(self) -> List[SentRecord]:
        return list(self._records.values())


# ----------------------------------------------------------------------
# 回执 (到达顺序可能不同, 由 ReceiptBook 缓冲与去重)
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Receipt:
    """某方对某轮次消息的确认回执。"""

    party: str
    instance_id: str
    material_id: int
    payload_hash: str
    round_no: int


class ReceiptBook:
    """收集各方回执, 容忍乱序到达, 并缓存尚未预留实例的提前回执。"""

    def __init__(self) -> None:
        # instance_id -> party -> Receipt
        self.confirmed: Dict[str, Dict[str, Receipt]] = {}
        self.pending: List[Receipt] = []

    def get(self, instance_id: str, party: str) -> Optional[Receipt]:
        return self.confirmed.get(instance_id, {}).get(party)

    def parties_for(self, instance_id: str) -> List[str]:
        return sorted(self.confirmed.get(instance_id, {}))

    def count_for(self, instance_id: str) -> int:
        return len(self.confirmed.get(instance_id, {}))

    def has_any(self, instance_id: str) -> bool:
        return bool(self.confirmed.get(instance_id))

    def add_confirmed(self, receipt: Receipt) -> None:
        self.confirmed.setdefault(receipt.instance_id, {})[receipt.party] = receipt

    def add_pending(self, receipt: Receipt) -> None:
        self.pending.append(receipt)

    def drain_pending(self, instance_id: str) -> List[Receipt]:
        kept: List[Receipt] = []
        drained: List[Receipt] = []
        for receipt in self.pending:
            if receipt.instance_id == instance_id:
                drained.append(receipt)
            else:
                kept.append(receipt)
        self.pending = kept
        return drained


# ----------------------------------------------------------------------
# 持久事件 (事件溯源)
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Event:
    name: str
    payload: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "payload": self.payload}

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "Event":
        return Event(name=data["name"], payload=data["payload"])


# ----------------------------------------------------------------------
# 查询结果
# ----------------------------------------------------------------------
@dataclass
class PartyStatus:
    """某方当前的材料台账。"""

    party: str
    available: List[int]
    reserved: List[int]
    locked: List[int]
    consumed: List[int]
    # material_id -> 绑定的乘法实例 (RESERVED / LOCKED 材料)
    bindings: Dict[int, str]

    @property
    def occupied(self) -> List[int]:
        """已占用但尚未耗用 = 预留 + 锁定。"""
        return sorted(self.reserved + self.locked)


@dataclass
class EarliestOp:
    """某方视角下最早能继续推进的运算。"""

    instance_id: str
    material_id: Optional[int]
    # awaiting_material: 还没分到材料;
    # ready_to_send: 材料已预留, 可以发出本方轮次消息;
    # awaiting_confirmations: 已有消息发出/回执, 等待其余方确认;
    # done: 全部运算均已耗用。
    stage: str
    detail: str


# ----------------------------------------------------------------------
# 工作台 (协调器)
# ----------------------------------------------------------------------
class Workbench:
    """材料分配与恢复的中央协调器 (模拟多方共享的协调视图)。"""

    def __init__(self, graph: Graph, stores: Sequence[PartyStore]):
        self.graph = graph
        self.allocator = Allocator(stores)
        self.parties: List[str] = list(self.allocator.party_names)
        self.journals: Dict[str, SendJournal] = {
            p: SendJournal(p) for p in self.parties
        }
        self.receipts = ReceiptBook()
        self.events: List[Event] = []
        active: List[Mul] = graph.active_instances()
        self._active_order: List[str] = [m.instance_id for m in active]
        self._active_set = set(self._active_order)
        self._rounds: Dict[str, int] = {
            inst: idx + 1 for idx, inst in enumerate(self._active_order)
        }

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _require_active(self, instance_id: str) -> None:
        if instance_id not in self._active_set:
            raise UnknownInstanceError(
                f"实例 {instance_id!r} 不在当前执行轨迹的活跃乘法集合中"
            )

    def _record(self, name: str, payload: Dict[str, Any]) -> Event:
        event = Event(name, payload)
        self.events.append(event)
        return event

    def _all_confirmed(self, instance_id: str) -> bool:
        return self.receipts.count_for(instance_id) == len(self.parties)

    def _any_signal_sent(self, instance_id: str) -> bool:
        if self.receipts.has_any(instance_id):
            return True
        return any(j.has_sent(instance_id) for j in self.journals.values())

    # ------------------------------------------------------------------
    # 预留 / 分配
    # ------------------------------------------------------------------
    def reserve(
        self, instance_id: str, material_id: Optional[int] = None
    ) -> int:
        """为实例预留材料; 不指定编号时自动选取合格的最小编号。"""
        self._require_active(instance_id)
        if self.allocator.is_bound(instance_id):
            return self.allocator.material_for(instance_id)  # 幂等
        if material_id is None:
            material_id = self.allocator.reserve_next(instance_id)
        else:
            self.allocator.bind(instance_id, material_id)
        self._record(
            "Reserved",
            {"instance_id": instance_id, "material_id": material_id},
        )
        # 回执可能早于预留到达, 预留建立后立即补处理。
        self._drain_pending(instance_id)
        return material_id

    def reserve_plan(self) -> Dict[str, int]:
        """按活跃顺序为所有尚未预留的实例依次预留材料。"""
        plan: Dict[str, int] = {}
        for instance_id in self._active_order:
            plan[instance_id] = self.reserve(instance_id)
        return plan

    # ------------------------------------------------------------------
    # 发送轮次消息
    # ------------------------------------------------------------------
    def send(self, party: str, instance_id: str, payload: bytes) -> SentRecord:
        if party not in self.journals:
            raise WorkbenchError(f"未知参与方 {party!r}")
        self._require_active(instance_id)
        material_id = self.allocator.material_for(instance_id)

        # 防御性深度检查: 该方日志里这份材料是否已被别的实例用掉。
        for rec in self.journals[party].all_records():
            if rec.material_id == material_id and rec.instance_id != instance_id:
                raise ReplayError(
                    f"方 {party!r} 的材料 {material_id} 已随实例 "
                    f"{rec.instance_id!r} 发出, 拒绝跨实例重用"
                )

        record = self.journals[party].append_or_replay(
            instance_id, material_id, self._rounds[instance_id], payload
        )
        self._record(
            "Sent",
            {
                "party": party,
                "instance_id": instance_id,
                "material_id": material_id,
                "round_no": record.round_no,
                "payload_hash": record.payload_hash,
            },
        )
        # 任一方发出消息 => 材料在所有参与方处锁定, 不可改派。
        store = self.allocator.stores[party]
        if store.state_of(material_id) == MaterialState.RESERVED:
            self.allocator.lock(instance_id)
            self._record(
                "Locked",
                {"instance_id": instance_id, "material_id": material_id},
            )
        return record

    # ------------------------------------------------------------------
    # 回执 (乱序容忍)
    # ------------------------------------------------------------------
    def deliver_receipt(self, receipt: Receipt) -> None:
        if receipt.party not in self.journals:
            raise WorkbenchError(f"回执来自未知参与方 {receipt.party!r}")
        self._require_active(receipt.instance_id)

        if not self.allocator.is_bound(receipt.instance_id):
            # 预留尚未建立: 缓存, 等 reserve 后按到达顺序补处理。
            self.receipts.add_pending(receipt)
            self._record(
                "ReceiptPending",
                {
                    "party": receipt.party,
                    "instance_id": receipt.instance_id,
                    "material_id": receipt.material_id,
                    "payload_hash": receipt.payload_hash,
                    "round_no": receipt.round_no,
                },
            )
            return
        self._accept_receipt(receipt)

    def _accept_receipt(self, receipt: Receipt) -> None:
        bound = self.allocator.material_for(receipt.instance_id)
        if bound != receipt.material_id:
            raise ReplayError(
                f"回执材料 {receipt.material_id} 与实例 "
                f"{receipt.instance_id!r} 的绑定材料 {bound} 不一致"
            )
        existing = self.receipts.get(receipt.instance_id, receipt.party)
        if existing is not None:
            if (
                existing.material_id != receipt.material_id
                or existing.payload_hash != receipt.payload_hash
            ):
                raise ReplayError(
                    f"方 {receipt.party!r} 对实例 {receipt.instance_id!r} "
                    f"的重复回执内容不一致"
                )
            return  # 完全相同的重复回执: 幂等忽略

        first_signal = not self.receipts.has_any(receipt.instance_id)
        self.receipts.add_confirmed(receipt)
        self._record(
            "ReceiptDelivered",
            {
                "party": receipt.party,
                "instance_id": receipt.instance_id,
                "material_id": receipt.material_id,
                "payload_hash": receipt.payload_hash,
                "round_no": receipt.round_no,
            },
        )
        # 首个确认信号 => 全局锁定 (若发送阶段尚未锁定)。
        if first_signal:
            any_store = next(iter(self.allocator.stores.values()))
            if any_store.state_of(bound) == MaterialState.RESERVED:
                self.allocator.lock(receipt.instance_id)
                self._record(
                    "Locked",
                    {"instance_id": receipt.instance_id, "material_id": bound},
                )
        # 全部参与方确认 => 材料正式耗用。
        if self._all_confirmed(receipt.instance_id):
            self.allocator.consume(receipt.instance_id)
            self._record(
                "Consumed",
                {"instance_id": receipt.instance_id, "material_id": bound},
            )

    def _drain_pending(self, instance_id: str) -> None:
        for receipt in self.receipts.drain_pending(instance_id):
            self._accept_receipt(receipt)

    # ------------------------------------------------------------------
    # 撤销: 只有全部确认尚未发出才能撤销预留
    # ------------------------------------------------------------------
    def revoke(self, instance_id: str) -> int:
        self._require_active(instance_id)
        if not self.allocator.is_bound(instance_id):
            raise UnknownInstanceError(f"实例 {instance_id!r} 没有可撤销的预留")
        blockers: List[str] = []
        for party, journal in self.journals.items():
            if journal.has_sent(instance_id):
                blockers.append(f"发送:{party}")
        if self.receipts.has_any(instance_id):
            blockers.append(
                "回执:" + ",".join(self.receipts.parties_for(instance_id))
            )
        if self.receipts.pending:
            pending_here = [
                r.party
                for r in self.receipts.pending
                if r.instance_id == instance_id
            ]
            if pending_here:
                blockers.append("待处理回执:" + ",".join(pending_here))
        if blockers:
            raise RevocationError(
                f"实例 {instance_id!r} 已有对外信号 ({'; '.join(blockers)}), "
                "材料不能改派"
            )
        material_id = self.allocator.release(instance_id)
        self._record(
            "Revoked",
            {"instance_id": instance_id, "material_id": material_id},
        )
        return material_id

    # ------------------------------------------------------------------
    # 状态查询
    # ------------------------------------------------------------------
    def status(self, party: str) -> PartyStatus:
        store = self.allocator.stores[party]
        return PartyStatus(
            party=party,
            available=store.ids_by_state(MaterialState.AVAILABLE),
            reserved=store.ids_by_state(MaterialState.RESERVED),
            locked=store.ids_by_state(MaterialState.LOCKED),
            consumed=store.ids_by_state(MaterialState.CONSUMED),
            bindings={
                mid: inst
                for mid, inst in store.bindings.items()
                if store.state_of(mid)
                in (MaterialState.RESERVED, MaterialState.LOCKED)
            },
        )

    def earliest(self, party: str) -> EarliestOp:
        """返回该方最早能继续的运算 (按活跃实例的拓扑顺序)。"""
        store = self.allocator.stores[party]
        for instance_id in self._active_order:
            if not self.allocator.is_bound(instance_id):
                return EarliestOp(
                    instance_id,
                    None,
                    "awaiting_material",
                    "实例尚未预留材料, 下一步是分配材料",
                )
            material_id = self.allocator.material_for(instance_id)
            state = store.state_of(material_id)
            if state == MaterialState.CONSUMED:
                continue
            if state == MaterialState.RESERVED:
                if self.journals[party].has_sent(instance_id):
                    # 理论上发出即锁定; 保留分支以稳健处理重放数据。
                    return EarliestOp(
                        instance_id,
                        material_id,
                        "awaiting_confirmations",
                        "本方已发送, 等待其余方回执",
                    )
                return EarliestOp(
                    instance_id,
                    material_id,
                    "ready_to_send",
                    "材料已预留且未锁定, 可以发出本方轮次消息",
                )
            if state == MaterialState.LOCKED:
                return EarliestOp(
                    instance_id,
                    material_id,
                    "awaiting_confirmations",
                    "材料已锁定, 等待各方回执到齐后耗用",
                )
        return EarliestOp(None, None, "done", "所有活跃乘法均已耗用材料")

    # ------------------------------------------------------------------
    # 持久化与重放恢复
    # ------------------------------------------------------------------
    def to_durable(self) -> Dict[str, Any]:
        return {"events": [e.to_dict() for e in self.events]}

    @classmethod
    def from_durable(
        cls,
        durable: Dict[str, Any],
        graph: Graph,
        stores: Sequence[PartyStore],
    ) -> "Workbench":
        bench = cls(graph, stores)
        for data in durable["events"]:
            bench._replay(Event.from_dict(data))
        return bench

    def _replay(self, event: Event) -> None:
        name = event.name
        p = event.payload
        if name == "Reserved":
            # 全新 stores 上直接走完整绑定流程 (含承诺核对)。
            self.allocator.bind(p["instance_id"], p["material_id"])
            self.events.append(event)
            self._drain_pending(p["instance_id"])
        elif name == "Locked":
            self.allocator.lock(p["instance_id"])
            self.events.append(event)
        elif name == "Sent":
            # 防御: 持久日志中的发送记录必须与材料绑定一致, 拒绝损坏日志。
            if self.allocator.is_bound(p["instance_id"]):
                bound = self.allocator.material_for(p["instance_id"])
                if bound != p["material_id"]:
                    raise ReplayError(
                        f"重放损坏: 实例 {p['instance_id']!r} 绑定材料 {bound}, "
                        f"但发送日志引用材料 {p['material_id']}"
                    )
            record = SentRecord(
                party=p["party"],
                instance_id=p["instance_id"],
                material_id=p["material_id"],
                round_no=p["round_no"],
                payload_hash=p["payload_hash"],
            )
            self.journals[p["party"]].restore(record)
            self.events.append(event)
        elif name == "ReceiptPending":
            self.receipts.add_pending(
                Receipt(
                    party=p["party"],
                    instance_id=p["instance_id"],
                    material_id=p["material_id"],
                    payload_hash=p["payload_hash"],
                    round_no=p["round_no"],
                )
            )
            self.events.append(event)
        elif name == "ReceiptDelivered":
            self.receipts.add_confirmed(
                Receipt(
                    party=p["party"],
                    instance_id=p["instance_id"],
                    material_id=p["material_id"],
                    payload_hash=p["payload_hash"],
                    round_no=p["round_no"],
                )
            )
            self.events.append(event)
        elif name == "Consumed":
            self.allocator.consume(p["instance_id"])
            self.events.append(event)
        elif name == "Revoked":
            self.allocator.replay_drop_binding(p["instance_id"], p["material_id"])
            for store in self.allocator.stores.values():
                store.release(p["material_id"])
            self.events.append(event)
        else:  # pragma: no cover - 未知事件属于数据损坏
            raise WorkbenchError(f"未知事件类型 {name!r}")


# ----------------------------------------------------------------------
# 参与方代理: 提供每方视角, 并显式模拟崩溃/恢复
# ----------------------------------------------------------------------
class PartyAgent:
    """参与方在工作台前的本地代理。

    ``crash()`` 清空进程内易失缓存; 持久状态 (材料账本、发送日志、事件
    日志) 保留在 Workbench 中, ``recover()`` 后可继续工作并按原消息重发。
    """

    def __init__(self, workbench: Workbench, party: str):
        self.workbench = workbench
        if party not in workbench.parties:
            raise WorkbenchError(f"未知参与方 {party!r}")
        self.party = party
        # 仅进程内有效的易失缓存, 崩溃即清空。
        self._session_cache: Dict[str, Any] = {}

    def send(self, instance_id: str, payload: bytes) -> SentRecord:
        self._session_cache[instance_id] = "sent"
        return self.workbench.send(self.party, instance_id, payload)

    def status(self) -> PartyStatus:
        return self.workbench.status(self.party)

    def earliest(self) -> EarliestOp:
        return self.workbench.earliest(self.party)

    def crash(self) -> None:
        """模拟掉电: 丢弃易失内存, 持久数据不动。"""
        self._session_cache.clear()

    @classmethod
    def recover(cls, workbench: Workbench, party: str) -> "PartyAgent":
        """在新进程中重建代理; 历史发送记录从持久日志中可见。"""
        agent = cls(workbench, party)
        return agent

    def journal(self) -> SendJournal:
        return self.workbench.journals[self.party]
