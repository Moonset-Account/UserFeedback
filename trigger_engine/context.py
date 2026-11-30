"""触发器运行时上下文。

触发器函数只通过 :class:`TriggerContext` 与引擎交互：读取工作视图、
查看 NEW/OLD、发出子语句、声明规则失败。读取视图直接建立在引擎的
工作存储上——被丢弃的派生写会通过快照恢复从工作存储移除，因此后续
触发器永远读不到它们，无需额外的可见性过滤。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, TYPE_CHECKING

from trigger_engine.errors import RuleViolation
from trigger_engine.model import DELETE, INSERT, UPDATE, Statement
from trigger_engine.policies import Policy

if TYPE_CHECKING:  # 避免循环导入，仅类型检查时可见
    from trigger_engine.engine import Engine


class TriggerContext:
    """传给每个触发器函数的上下文对象。"""

    def __init__(
        self,
        engine: "Engine",
        *,
        table: str,
        event: str,
        timing: str,
        old: Optional[dict],
        new: Optional[dict],
        depth: int,
        trigger_name: str,
        statement_label: Optional[str],
    ) -> None:
        self._engine = engine
        self.table = table
        self.event = event
        self.timing = timing
        # OLD：INSERT 时为 None；NEW：DELETE 时为 None。
        # BEFORE INSERT/UPDATE 允许触发器原地修改 new，引擎在应用时取回。
        self.old = old
        self.new = new
        self.depth = depth
        self.trigger_name = trigger_name
        self.statement_label = statement_label

    # ---- 读取视图 ----
    def table_rows(self, table: str) -> Mapping[Any, Mapping[str, Any]]:
        """读取某表当前工作视图（主键 -> 行），返回只读快照映射。"""
        return self._engine.read_view(table)

    def get_row(self, table: str, key: Any
                ) -> Optional[Mapping[str, Any]]:
        """按键读取工作视图中的一行，不存在返回 None。"""
        return self._engine.read_view(table).get(key)

    # ---- 派生写 ----
    def exec(self, statement: Statement) -> int:
        """在触发器内部发出一条子语句（嵌套语句）。

        :returns: 子语句最终成功应用的行数
        """
        if not isinstance(statement, Statement):
            raise TypeError("ctx.exec 只接受 Statement 对象")
        return self._engine.run_nested_statement(statement, self)

    # ---- 规则失败 ----
    def reject(self, message: str, policy: Policy = Policy.ROW) -> None:
        """声明规则选择失败；等价于直接 raise RuleViolation。"""
        raise RuleViolation(message, policy)

    # ---- 便捷谓词 ----
    @property
    def is_insert(self) -> bool:
        return self.event == INSERT

    @property
    def is_update(self) -> bool:
        return self.event == UPDATE

    @property
    def is_delete(self) -> bool:
        return self.event == DELETE

    def key_value(self) -> Any:
        """当前行的主键值。"""
        key_col = self._engine.schema.get(self.table).key_column
        source = self.old if self.new is None else self.new
        assert source is not None
        return source[key_col]

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return (
            f"TriggerContext({self.trigger_name}, {self.timing}/"
            f"{self.event} on {self.table}, depth={self.depth})"
        )
