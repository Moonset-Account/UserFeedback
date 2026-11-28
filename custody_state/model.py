"""保全状态模块的数据模型。

谱系中每个节点要么是袋层（``bag``），要么是可独立抽取的见证片
（``witness_slide``）。袋层持有封条，见证片本身没有封条、没有开封许可，
其取出/归袋按父袋的规则登记。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


class CustodyError(Exception):
    """保全模块所有异常的基类。"""


class InvalidLineageError(CustodyError):
    """嵌套袋谱系定义非法（重名、断链、多根、成环等）。"""


class OperationError(CustodyError):
    """一次操作不满足保全规则而被拒绝。"""


@dataclass
class Node:
    """谱系节点基类。"""

    node_id: str
    parent_id: Optional[str]
    kind: str

    @property
    def is_bag(self) -> bool:
        return self.kind == "bag"

    @property
    def is_witness_slide(self) -> bool:
        return self.kind == "witness_slide"


@dataclass
class BagNode(Node):
    """袋层节点。

    ``sealed`` 为 ``True`` 时 ``current_seal`` 是当前有效封条编号；
    被拆开但尚未换封条时 ``sealed`` 为 ``False``，``current_seal`` 为
    ``None``，上一张被破坏的封条编号保留在 ``last_broken_seal`` 中，
    以便封条更换回执核对。
    """

    kind: str = "bag"
    sealed: bool = True
    current_seal: Optional[str] = None
    last_broken_seal: Optional[str] = None
    used_seal_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind != "bag":
            raise ValueError(f"BagNode 的 kind 必须是 bag，收到 {self.kind!r}")


@dataclass
class WitnessSlideNode(Node):
    """可独立抽取的见证片，无封条、无开封许可。"""

    kind: str = "witness_slide"
    in_place: bool = True

    def __post_init__(self) -> None:
        if self.kind != "witness_slide":
            raise ValueError(
                f"WitnessSlideNode 的 kind 必须是 witness_slide，收到 {self.kind!r}"
            )


@dataclass
class Grant:
    """某授权对象针对某一袋层的开封许可。

    许可与封条是两件独立的事：换封条不会增加、重置或撤销许可次数，
    撤销许可也不影响当前封条状态。
    """

    grant_id: str
    subject: str
    node_id: str
    limit: int
    used: int = 0
    revoked: bool = False

    @property
    def remaining(self) -> int:
        if self.revoked:
            return 0
        return max(0, self.limit - self.used)

    @property
    def status(self) -> str:
        if self.revoked:
            return "revoked"
        if self.used >= self.limit:
            return "exhausted"
        return "active"


@dataclass
class ReceiptRecord:
    """封条更换回执的登记记录。"""

    receipt_id: str
    node_id: str
    old_seal: Optional[str]
    new_seal: str
    duplicate: bool = False


@dataclass
class LogEntry:
    """一次操作的审计记录，含操作前后的完整状态快照。"""

    sequence: int
    operation: str
    args: dict
    result: dict
    before: dict
    after: dict
