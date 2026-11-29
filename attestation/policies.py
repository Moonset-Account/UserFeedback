"""代理更换后的再确认策略（由输入决定，引擎不内置业务假设）。

每个策略都是无状态的可调用对象，满足
:class:`attestation.events.ReconfirmationPolicy` 协议。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import AbstractSet

from .events import AgentChange

__all__ = [
    "AllGroupsReconfirmation",
    "NoReconfirmation",
    "ConfiguredGroupsReconfirmation",
    "CallableReconfirmationPolicy",
]


class AllGroupsReconfirmation:
    """代理一更换，所有字段组都需要本人重新确认。"""

    def requires_principal_reconfirmation(
        self,
        group_id: str,
        change: AgentChange,
    ) -> bool:
        return True

    def __repr__(self) -> str:
        return "AllGroupsReconfirmation()"


class NoReconfirmation:
    """代理更换不触发任何重新确认（组可由新代理继续办理）。"""

    def requires_principal_reconfirmation(
        self,
        group_id: str,
        change: AgentChange,
    ) -> bool:
        return False

    def __repr__(self) -> str:
        return "NoReconfirmation()"


class ConfiguredGroupsReconfirmation:
    """只有显式配置的组在代理更换后需要本人重新确认。"""

    def __init__(self, group_ids: AbstractSet[str] | Sequence[str]) -> None:
        self._group_ids = frozenset(group_ids)

    def requires_principal_reconfirmation(
        self,
        group_id: str,
        change: AgentChange,
    ) -> bool:
        return group_id in self._group_ids

    def __repr__(self) -> str:
        return f"ConfiguredGroupsReconfirmation(sorted={sorted(self._group_ids)!r})"


class CallableReconfirmationPolicy:
    """把普通函数 ``(group_id, change) -> bool`` 包装成策略对象。"""

    def __init__(
        self,
        fn: Callable[[str, AgentChange], bool],
    ) -> None:
        self._fn = fn

    def requires_principal_reconfirmation(
        self,
        group_id: str,
        change: AgentChange,
    ) -> bool:
        return bool(self._fn(group_id, change))

    def __repr__(self) -> str:
        return f"CallableReconfirmationPolicy(fn={self._fn!r})"
