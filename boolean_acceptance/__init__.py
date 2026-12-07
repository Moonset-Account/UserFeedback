"""布尔表达式发布前验收库。

业务背景：规则本身的真假可以对外公开，但不允许通过求值耗时额外推断出
隐私标记。本库在完全本地、离线的前提下，对布尔表达式 DAG 建模，精确
计算每一种秘密赋值在给定公开输入下的可见成本分布，并比较同一公开结果
下不同秘密赋值的成本分布是否一致。

公开 API 见 README。
"""

from .model import (
    AND,
    NOT,
    OR,
    Gate,
    Leaf,
    Node,
    NotNode,
    collect_nodes,
    collect_variables,
    gate_count,
    leaf_count,
)
from .evaluation import Evaluation, cost_distribution, evaluate
from .acceptance import (
    AcceptanceReport,
    LeakageWitness,
    accept,
    secret_assignments_for,
)

__all__ = [
    # 模型
    "Node",
    "Leaf",
    "Gate",
    "NotNode",
    "AND",
    "OR",
    "NOT",
    "collect_nodes",
    "collect_variables",
    "leaf_count",
    "gate_count",
    # 求值与成本分布
    "Evaluation",
    "evaluate",
    "cost_distribution",
    # 发布前验收
    "AcceptanceReport",
    "LeakageWitness",
    "accept",
    "secret_assignments_for",
]
