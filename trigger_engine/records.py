"""执行记录：带父子关系的实际执行树与执行结果。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional, Tuple

# 记录状态
FIRED = "fired"                  # 正常执行完成
SKIPPED = "skipped"              # when 条件为假，触发器未执行
UNDONE = "undone"                # 曾执行，但副作用随祖先范围回滚被撤销
ROLLED_BACK = "rolled_back"      # 作用域（语句/行）整体回滚
FAILED = "failed"                # 自身抛出规则失败

# 记录类别
STMT = "statement"
ROW = "row"
TRIG = "trigger"


@dataclass
class ExecRecord:
    """一条实际执行记录。

    :param node_id: 稳定节点编号，按执行顺序分配，重放结果一致
    :param kind: statement / row / trigger
    :param name: 可读名称（语句标签或触发器名）
    :param parent_id: 父记录编号；顶层语句为 None
    :param detail: 结构化细节（操作类型、表、键、深度等）
    :param status: fired / skipped / rolled_back / failed
    :param message: 失败原因或备注
    :param children: 子记录（嵌套语句挂在触发器下）
    """

    node_id: int
    kind: str
    name: str
    parent_id: Optional[int] = None
    detail: Mapping[str, Any] = field(default_factory=dict)
    status: str = FIRED
    message: Optional[str] = None
    children: List["ExecRecord"] = field(default_factory=list)

    def to_dict(self) -> dict:
        """转成可 JSON 化的普通字典（便于重放比对）。"""
        return {
            "node_id": self.node_id,
            "kind": self.kind,
            "name": self.name,
            "parent_id": self.parent_id,
            "detail": dict(self.detail),
            "status": self.status,
            "message": self.message,
            "children": [c.to_dict() for c in self.children],
        }

    def flat(self) -> List["ExecRecord"]:
        """先序展开为扁平列表，父子关系仍由 parent_id 表达。"""
        out: List[ExecRecord] = [self]
        for child in self.children:
            out.extend(child.flat())
        return out

    def mark_descendants_rolled_back(self, reason: str) -> None:
        """把整棵子树（不含自身）标记为回滚撤销。

        已触发（fired）或被 when 跳过（skipped）的节点说明确实进入过
        执行流程，标 ``undone``；已是 failed / rolled_back / undone 的
        节点保持原状态，避免覆盖失败原因。
        """
        for child in self.children:
            if child.status in (FIRED, SKIPPED):
                child.status = UNDONE
                child.message = reason
            child.mark_descendants_rolled_back(reason)


@dataclass
class ExecutionResult:
    """一次事务执行的完整结果。"""

    final_tables: Mapping[str, Mapping[Any, Mapping[str, Any]]]
    records: List[ExecRecord]
    outcome: str  # committed / aborted
    abort_message: Optional[str] = None

    # ---- 便捷查询 ----
    def flat_records(self) -> List[ExecRecord]:
        """全部记录的先序扁平视图。"""
        out: List[ExecRecord] = []
        for rec in self.records:
            out.extend(rec.flat())
        return out

    def table_rows(self, table: str) -> Tuple[Mapping[str, Any], ...]:
        """某张表的最终行，按主键排序，便于断言。"""
        rows = self.final_tables.get(table, {})
        return tuple(rows[k] for k in sorted(rows, key=_sort_key))

    def to_dict(self) -> dict:
        """可 JSON 化的完整结果（重放比对用，不含任何易变字段）。"""
        return {
            "final_tables": {
                table: {
                    str(key): dict(row)
                    for key, row in sorted(
                        rows.items(), key=lambda kv: _sort_key(kv[0])
                    )
                }
                for table, rows in sorted(self.final_tables.items())
            },
            "outcome": self.outcome,
            "abort_message": self.abort_message,
            "records": [r.to_dict() for r in self.records],
        }

    def replay_signature(self) -> str:
        """稳定文本签名：两次重放签名相同即证明可重放。"""
        import json

        return json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True
        )


def _sort_key(value: Any) -> Any:
    """支持异构主键（数字 / 字符串）的稳定排序键。"""
    return (type(value).__name__, value)
