"""签认核查的输入事件模型。

模块只定义不可变的数据结构，不包含任何 I/O 或全局状态，保证引擎是
确定性的纯事件核查接口。所有事件都带：

* ``observed_at``：事件发生时间（统一时间轴上的单调整数/可比较值）；
* ``terminal_id``：事件来源的合成终端，用来呈现跨终端交错；
* ``arrival_index``：事件到达引擎的次序（同一时间戳上的决胜次序）。

注意：业务顺序一律以 ``observed_at`` 为准，而不是事件在输入列表中的
位置——这正是"确认和编辑在不同终端交错到达"场景所要求的。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence, runtime_checkable

__all__ = [
    "FieldSpec",
    "FieldGroup",
    "ReadbackReceipt",
    "ConfirmationReceipt",
    "FieldCorrection",
    "AgentChange",
    "ReconfirmationPolicy",
]


@dataclass(frozen=True)
class FieldSpec:
    """待确认字段的声明。"""

    field_id: str
    label: str
    expected_value: str


@dataclass(frozen=True)
class FieldGroup:
    """一组绑定在同一次柜台签认里的待确认字段。

    ``principal_id`` 是该组本人（访客本人）的身份标识；确认回执里的
    ``principal`` 与之相等表示本人确认，否则表示代办人/代理确认。
    缺省回退为 ``group_id``，便于简单场景直接使用。
    """

    group_id: str
    fields: Sequence[FieldSpec] = field(default_factory=tuple)
    principal_id: str | None = None

    def __post_init__(self) -> None:
        # 冻结 dataclass 里固化为 tuple，避免外部再修改。
        object.__setattr__(self, "fields", tuple(self.fields))
        if self.principal_id is None:
            object.__setattr__(self, "principal_id", self.group_id)

    @property
    def field_ids(self) -> tuple[str, ...]:
        return tuple(spec.field_id for spec in self.fields)

    def spec(self, field_id: str) -> FieldSpec | None:
        for candidate in self.fields:
            if candidate.field_id == field_id:
                return candidate
        return None


@dataclass(frozen=True)
class ReadbackReceipt:
    """合成终端的读回回执：某个字段按某版本念出的内容。"""

    receipt_id: str
    group_id: str
    field_id: str
    version: int
    readback_value: str
    observed_at: int
    terminal_id: str
    arrival_index: int = 0


@dataclass(frozen=True)
class ConfirmationReceipt:
    """访客确认回执：确认绑定到某一张读回回执。

    一次确认只确认其绑定读回所承载的字段（而不是整组），并且由
    ``principal`` 标识确认人是否为本人。
    """

    receipt_id: str
    bound_readback_id: str
    principal: str
    observed_at: int
    terminal_id: str
    arrival_index: int = 0


@dataclass(frozen=True)
class FieldCorrection:
    """访客回退更正某组中的一个字段。"""

    group_id: str
    field_id: str
    new_value: str
    observed_at: int
    terminal_id: str
    arrival_index: int = 0


@dataclass(frozen=True)
class AgentChange:
    """代理（代办人）更换事件。

    更换后哪些组需要本人重新确认，交给输入策略
    :class:`ReconfirmationPolicy` 决定，引擎不内置业务假设。
    """

    new_agent: str
    observed_at: int
    terminal_id: str
    arrival_index: int = 0


@runtime_checkable
class ReconfirmationPolicy(Protocol):
    """代理更换后，判断某组是否需要本人重新确认的策略协议。

    任何实现该签名的可调用对象都可以作为策略传入；``attestation.policies``
    中提供了开箱即用的几种实现。
    """

    def requires_principal_reconfirmation(
        self,
        group_id: str,
        change: AgentChange,
    ) -> bool:
        ...
