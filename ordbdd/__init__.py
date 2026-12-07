"""有序决策图（ROBDD）规则编译与变量层换序模块。

公开 API：

- :class:`ordbdd.nodes.Node` / :class:`ordbdd.nodes.NodeFactory`
- :func:`ordbdd.nodes.evaluate`
- :class:`ordbdd.compiler.BDD`
- :func:`ordbdd.compiler.parse_expression` / :func:`ordbdd.compiler.compile_ast`
- :func:`ordbdd.reorder.adjacent_swap`
- :func:`ordbdd.reorder.plan_reorder`
- :class:`ordbdd.reorder.SwapStep` / :class:`ordbdd.reorder.ReorderPlan`
- :func:`ordbdd.reorder.equivalent`
"""

from .nodes import Node, NodeFactory, evaluate
from .compiler import BDD, parse_expression, compile_ast
from .reorder import (
    SwapStep,
    ReorderPlan,
    adjacent_swap,
    plan_reorder,
    equivalent,
)

__all__ = [
    "Node",
    "NodeFactory",
    "evaluate",
    "BDD",
    "parse_expression",
    "compile_ast",
    "adjacent_swap",
    "plan_reorder",
    "SwapStep",
    "ReorderPlan",
    "equivalent",
]
