"""可重放的内存行级触发器执行层。

公开 API 见 README，核心入口：

* :class:`trigger_engine.model.Schema` / :class:`TableSpec`：主键表定义
* :class:`trigger_engine.model.Trigger`：行级触发器（声明序号、时机、深度）
* :class:`trigger_engine.model.Statement` / ``insert_row`` / ``update_row`` /
  ``delete_row`` / :class:`Script`：输入语句（只支持主键表增删改）
* :class:`trigger_engine.engine.Engine`：执行器，产出
  :class:`trigger_engine.records.ExecutionResult`
* :class:`trigger_engine.policies.Policy`：行 / 语句 / 事务三种失败处置
* :func:`trigger_engine.reporter.render_report`：最终表 + 父子执行记录渲染
"""

from trigger_engine.model import (
    DELETE,
    INSERT,
    UPDATE,
    AFTER,
    BEFORE,
    Script,
    Statement,
    TableSpec,
    Trigger,
    Schema,
    delete_row,
    insert_row,
    update_row,
)
from trigger_engine.policies import Policy
from trigger_engine.errors import RuleViolation, TriggerDepthExceeded
from trigger_engine.engine import Engine
from trigger_engine.records import ExecRecord, ExecutionResult
from trigger_engine.reporter import render_report

__all__ = [
    "Schema",
    "TableSpec",
    "Trigger",
    "Statement",
    "Script",
    "insert_row",
    "update_row",
    "delete_row",
    "Engine",
    "Policy",
    "RuleViolation",
    "TriggerDepthExceeded",
    "ExecRecord",
    "ExecutionResult",
    "render_report",
    "INSERT",
    "UPDATE",
    "DELETE",
    "BEFORE",
    "AFTER",
]
