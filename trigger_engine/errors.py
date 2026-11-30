"""触发器规则失败与深度越界异常。

触发器函数（或内置完整性检查）通过抛出 :class:`RuleViolation` 声明
"规则选择失败"，异常携带的 :class:`~trigger_engine.policies.Policy`
决定回滚与丢弃范围；深度越界由执行器抛 :class:`TriggerDepthExceeded`。
"""

from __future__ import annotations

from trigger_engine.policies import Policy


class RuleViolation(Exception):
    """规则选择失败。

    :param message: 失败原因（写入执行记录）
    :param policy: 处置策略——ROW 丢弃当前行连同派生写，
        STATEMENT 丢弃整条外层语句，TRANSACTION 结束整个事务
    """

    def __init__(self, message: str, policy: Policy = Policy.ROW) -> None:
        super().__init__(message)
        if not isinstance(policy, Policy):
            raise TypeError("policy 必须是 Policy 枚举成员")
        self.message = message
        self.policy = policy

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"RuleViolation({self.message!r}, {self.policy.name})"


class TriggerDepthExceeded(RuleViolation):
    """递归触发深度超过界限。

    它是 :class:`RuleViolation` 的子类，处置策略可在 Engine 构造时配置，
    默认 TRANSACTION（结束整个事务）。
    """

    def __init__(self, depth: int, limit: int, policy: Policy) -> None:
        super().__init__(
            f"触发器递归深度 {depth} 超过界限 {limit}", policy
        )
        self.depth = depth
        self.limit = limit
