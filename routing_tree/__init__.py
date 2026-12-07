"""routing_tree：精确路由、期望取值成本最低的决策树生成库。

公开 API：
    build_tree, route, explain, expected_cost, format_tree,
    Leaf, Node, InfeasibleEventError,
    以及 subscriptions 子模块中的短路订阅组合子。
"""

from __future__ import annotations

from .model import (
    DecisionTree,
    InfeasibleEventError,
    Leaf,
    Node,
    Rational,
    build_tree,
    expected_cost,
    explain,
    format_tree,
    route,
)
from .subscriptions import (
    AccessRecorder,
    Predicate,
    all_of,
    any_of,
    attribute_equals,
    attribute_in,
    labels_for_events,
    negate,
)

__all__ = [
    "DecisionTree",
    "InfeasibleEventError",
    "Leaf",
    "Node",
    "Rational",
    "build_tree",
    "expected_cost",
    "explain",
    "format_tree",
    "route",
    "AccessRecorder",
    "Predicate",
    "all_of",
    "any_of",
    "attribute_equals",
    "attribute_in",
    "labels_for_events",
    "negate",
]
