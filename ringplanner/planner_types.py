"""跨模块共享的轻量类型协议，避免 ``executor`` 与 ``planner`` 循环导入。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Sequence

if TYPE_CHECKING:
    from .model import Production, Spec


class PlanLike(Protocol):
    """任何携带规格与已排序步骤序列的计划对象。"""

    spec: "Spec"
    steps: "Sequence[Production]"
