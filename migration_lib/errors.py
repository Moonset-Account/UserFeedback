"""库内异常类型。

规划阶段的“无可行链”通常通过 :class:`~migration_lib.planner.MigrationPlan`
的 ``feasible=False`` + 诊断信息返回；只有调用方显式要求
``plan.require_feasible()`` 时才抛 :class:`NoFeasibleChain`。

凭证签发被拒绝时抛 :class:`CredentialRefused`，并携带结构化的
:class:`~migration_lib.replay.Refusal` 列表，便于调用方逐条定位原因。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from .replay import Refusal


class MigrationError(Exception):
    """迁移库所有异常的基类。"""


class NoFeasibleChain(MigrationError):
    """在给定约束下不存在能签出凭证的最低代价迁移链。"""

    def __init__(self, message: str, diagnostics: Sequence[str] | None = None):
        super().__init__(message)
        self.diagnostics: tuple[str, ...] = tuple(diagnostics or ())


class CredentialRefused(MigrationError):
    """回放未通过全部防御性校验，权威机构拒绝签出最终迁移凭证。"""

    def __init__(self, refusals: Sequence["Refusal"]):
        self.refusals: tuple["Refusal", ...] = tuple(refusals)
        codes = ", ".join(r.code.value if hasattr(r.code, "value") else str(r.code)
                          for r in self.refusals)
        super().__init__(f"最终迁移凭证被拒绝，原因码: {codes}")


class ReplayError(MigrationError):
    """回放输入本身无法解析或缺少必要上下文（区别于校验不通过）。"""
