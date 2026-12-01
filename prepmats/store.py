"""每方的预处理材料存储: 编号区间、批次承诺与本地材料状态。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterable, List, Optional

from prepmats.exceptions import CommitmentMismatchError, WorkbenchError


class MaterialState(str, Enum):
    """单份材料在某一方处的本地状态。"""

    AVAILABLE = "available"  # 可用 (未预留)
    RESERVED = "reserved"    # 已为某实例预留, 尚未有任何一方发出消息
    LOCKED = "locked"        # 已有方发出轮次消息, 禁止改派
    CONSUMED = "consumed"    # 已耗用 (一次性材料生命周期结束)


@dataclass(frozen=True)
class BatchCommitment:
    """一个批次的公开承诺。

    真实系统中这里通常是哈希承诺; 本模块只做登记值比对, 不引入任何
    密码学实现。``commitment`` 是不透明字符串, 由调用方提供。
    """

    batch_id: str
    start: int
    end: int  # 含端点
    commitment: str

    def contains(self, material_id: int) -> bool:
        return self.start <= material_id <= self.end


@dataclass
class MaterialRange:
    """一方持有的一段材料编号区间及其所属批次承诺。"""

    start: int
    end: int  # 含端点
    batch_id: str

    def ids(self) -> range:
        return range(self.start, self.end + 1)


class PartyStore:
    """单个参与方的材料账本。

    * ``ranges``      该方存好的材料编号区间 (可跨多个批次);
    * ``commitments`` 批次承诺登记表, 材料被使用前必须能对上承诺;
    * ``states``      每份材料的当前状态;
    * ``bindings``    material_id -> 预留/绑定的乘法实例编号。
    """

    def __init__(
        self,
        party: str,
        ranges: Iterable[MaterialRange],
        commitments: Iterable[BatchCommitment],
    ):
        self.party = party
        self.ranges: List[MaterialRange] = list(ranges)
        self.commitments: Dict[str, BatchCommitment] = {
            c.batch_id: c for c in commitments
        }
        self._held: set[int] = set()
        self.states: Dict[int, MaterialState] = {}
        self.bindings: Dict[int, str] = {}

        for rng in self.ranges:
            if rng.end < rng.start:
                raise CommitmentMismatchError(
                    f"方 {party!r} 区间 {rng.batch_id}[{rng.start},{rng.end}] 非法"
                )
            overlap = self._held.intersection(rng.ids())
            if overlap:
                raise CommitmentMismatchError(
                    f"方 {party!r} 的材料区间重叠: {sorted(overlap)}"
                )
            if rng.batch_id not in self.commitments:
                raise CommitmentMismatchError(
                    f"方 {party!r} 的区间 {rng.batch_id} 缺少批次承诺"
                )
            comm = self.commitments[rng.batch_id]
            if not (comm.start <= rng.start and rng.end <= comm.end):
                raise CommitmentMismatchError(
                    f"方 {party!r} 区间 {rng.batch_id}[{rng.start},{rng.end}] "
                    f"超出承诺范围 [{comm.start},{comm.end}]"
                )
            for mid in rng.ids():
                self._held.add(mid)
                self.states[mid] = MaterialState.AVAILABLE

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def held_ids(self) -> List[int]:
        return sorted(self._held)

    def holds(self, material_id: int) -> bool:
        return material_id in self._held

    def state_of(self, material_id: int) -> MaterialState:
        if not self.holds(material_id):
            raise CommitmentMismatchError(
                f"方 {self.party!r} 不持有材料 {material_id}"
            )
        return self.states[material_id]

    def verify_commitment(self, material_id: int) -> None:
        """使用前核对批次承诺: 材料必须落在某个已登记批次内。"""
        for rng in self.ranges:
            if rng.start <= material_id <= rng.end:
                comm = self.commitments.get(rng.batch_id)
                if comm is None or not comm.contains(material_id):
                    raise CommitmentMismatchError(
                        f"方 {self.party!r} 材料 {material_id} 的批次 "
                        f"{rng.batch_id} 承诺核对失败"
                    )
                return
        raise CommitmentMismatchError(
            f"方 {self.party!r} 找不到材料 {material_id} 的批次承诺"
        )

    def ids_by_state(self, state: MaterialState) -> List[int]:
        return sorted(mid for mid, st in self.states.items() if st == state)

    # ------------------------------------------------------------------
    # 状态迁移 (单一事实来源, 迁移合法性在此集中判断)
    # ------------------------------------------------------------------
    def reserve(self, material_id: int, instance_id: str) -> None:
        self.verify_commitment(material_id)
        if self.states[material_id] != MaterialState.AVAILABLE:
            raise WorkbenchError(
                f"方 {self.party!r} 材料 {material_id} 状态为 "
                f"{self.states[material_id].value}, 无法预留"
            )
        self.states[material_id] = MaterialState.RESERVED
        self.bindings[material_id] = instance_id

    def lock(self, material_id: int) -> None:
        if self.states[material_id] not in (
            MaterialState.RESERVED,
            MaterialState.LOCKED,
        ):
            raise WorkbenchError(
                f"方 {self.party!r} 材料 {material_id} 状态为 "
                f"{self.states[material_id].value}, 无法锁定"
            )
        self.states[material_id] = MaterialState.LOCKED

    def consume(self, material_id: int) -> None:
        if self.states[material_id] not in (
            MaterialState.LOCKED,
            MaterialState.CONSUMED,
        ):
            raise WorkbenchError(
                f"方 {self.party!r} 材料 {material_id} 状态为 "
                f"{self.states[material_id].value}, 无法标记耗用"
            )
        self.states[material_id] = MaterialState.CONSUMED

    def release(self, material_id: int) -> None:
        """撤销预留: 仅 RESERVED 可回到 AVAILABLE。"""
        if self.states[material_id] != MaterialState.RESERVED:
            raise WorkbenchError(
                f"方 {self.party!r} 材料 {material_id} 状态为 "
                f"{self.states[material_id].value}, 无法撤销预留"
            )
        self.states[material_id] = MaterialState.AVAILABLE
        self.bindings.pop(material_id, None)

    def force_binding(self, material_id: int, instance_id: str) -> None:
        """事件重放入口: 直接建立绑定 (状态由对应事件另行设置)。"""
        self.bindings[material_id] = instance_id
