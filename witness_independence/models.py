"""领域模型：见证票与求解/核验结果对象。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, FrozenSet, List, Optional, Tuple


@dataclass(frozen=True)
class WitnessTicket:
    """一张已验签的见证票。

    :param ticket_id: 票号，同价时按票号字典序决胜，必须全局唯一。
    :param person: 持票人员标识。同一人可选多张票，但一次见证至多用一张。
    :param role: 该票承担的岗位（角色）。
    :param cost: 选用代价，非负数，越小越优。
    :param issued_at: 签发时刻，解析关系时使用的"时点"。
    """

    ticket_id: Any
    person: Any
    role: Any
    cost: float
    issued_at: Any

    def __post_init__(self) -> None:
        if self.cost < 0:
            raise ValueError(f"票据 {self.ticket_id!r} 的代价不能为负：{self.cost}")


@dataclass(frozen=True)
class PlannedTicket:
    """求解结果中被选中的一张票，附带其在签发时点解析出的信息。"""

    ticket: WitnessTicket
    device: Any
    control_domain: FrozenSet[Any]


@dataclass(frozen=True)
class Blocker:
    """阻断补齐的具体冲突项。

    :param blocking_domains: 与当前见证集合相交的控制域节点集合
        （已按节点标识排序的元组形式）。
    :param shared_device: 若因共用设备被阻断，记录该设备；否则为 ``None``。
    :param reason: 人类可读的阻断原因。
    """

    blocking_domains: Tuple[Any, ...]
    shared_device: Optional[Any]
    reason: str


@dataclass(frozen=True)
class RoleBlockage:
    """某个无法满足的岗位（含门槛中缺额的每一个席位）的阻断信息。"""

    role: Any
    candidate_ticket_ids: Tuple[Any, ...]
    blockers: Tuple[Blocker, ...]


@dataclass(frozen=True)
class WitnessPlan:
    """见证集合求解结果。

    :param feasible: 是否满足全部岗位门槛。
    :param selected: 选中的票据（含解析信息），按票号排序。
    :param total_cost: 选中票据代价之和。
    :param satisfied_roles: 实际满足的岗位组合（按角色标识排序），
        每个角色满足其在 ``requirements`` 中要求的席位数。
    :param requirement_counts: 输入的岗位门槛快照。
    :param role_blockages: 仅在 ``feasible=False`` 时填充，
        描述每个缺额席位为何无法补齐以及阻断控制域。
    """

    feasible: bool
    selected: Tuple[PlannedTicket, ...]
    total_cost: float
    satisfied_roles: Tuple[Any, ...]
    requirement_counts: dict
    role_blockages: Tuple[RoleBlockage, ...] = field(default_factory=tuple)

    @property
    def ticket_ids(self) -> Tuple[Any, ...]:
        return tuple(p.ticket.ticket_id for p in self.selected)

    @property
    def blocking_domains(self) -> Tuple[Any, ...]:
        """所有阻断项涉及的控制域节点的并集（已排序去重）。"""
        nodes = set()
        for rb in self.role_blockages:
            for b in rb.blockers:
                nodes.update(b.blocking_domains)
        return tuple(sorted(nodes))


@dataclass(frozen=True)
class EvidenceEvaluation:
    """旧票据在接管边界上的核验结论。

    :param ticket_id: 被核验的票号。
    :param issued_at: 签发时刻。
    :param as_of: 本次核验采用的当前时刻。
    :param independent: 按签发时点解析后，该票与参照票据是否仍相互独立。
    :param stale: 关系当前视图与签发视图是否不同（设备或恢复控制域发生变化）。
    :param issuance_device / current_device: 两个时点解析出的设备。
    :param issuance_domain / current_domain: 两个时点解析出的控制域闭包。
    :param notes: 核验说明，逐条记录含义变化。
    """

    ticket_id: Any
    issued_at: Any
    as_of: Any
    independent: bool
    stale: bool
    issuance_device: Optional[Any]
    current_device: Optional[Any]
    issuance_domain: FrozenSet[Any]
    current_domain: FrozenSet[Any]
    notes: Tuple[str, ...] = field(default_factory=tuple)
