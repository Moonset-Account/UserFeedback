"""bagquery：袋语义（bag semantics）的小规模查询树等价对照库。

公开入口见 :mod:`bagquery`。核心概念：

* :class:`~bagquery.model.Bag` —— 带重数的元组袋（多重集）；
* :class:`~bagquery.model.TableSpec` / :class:`~bagquery.model.QueryDomain`
  —— 每张基表的候选元组、逐候选重数上限、可空列与唯一约束，以及
  按“基表总行数升序、候选顺序向量字典序升序”枚举重数向量的能力；
* :mod:`bagquery.ast` —— 列投影、等值连接、左外连接、去重、并集五类算子树；
* :mod:`bagquery.evaluate` —— 袋语义求值（连接空值按未知处理，
  ``DISTINCT`` 同位置空值相等）；
* :mod:`bagquery.checker` —— 穷举约定输入范围，返回最小反例或完整边界报告。

本库只实现题面规定的防御性/判定性逻辑，不涉及任何网络或依赖安装。
"""

from __future__ import annotations

__version__ = "1.0.0"

from bagquery.ast import (
    Distinct,
    EquiJoin,
    LeftOuterJoin,
    Project,
    Scan,
    Union,
    QueryNode,
    query_from_dict,
    schema_of,
)
from bagquery.checker import (
    BoundaryInfo,
    Counterexample,
    EquivalenceReport,
    check_equivalence,
    find_counterexample,
)
from bagquery.errors import BagQueryError, QueryShapeError, SpecError
from bagquery.evaluate import evaluate, evaluate_on_vector
from bagquery.io import load_problem, problem_from_dict, spec_from_dict
from bagquery.model import (
    Bag,
    DiffEntry,
    Instance,
    QueryDomain,
    Relation,
    Row,
    Scalar,
    Slot,
    TableSpec,
    row_sort_key,
)

__all__ = [
    "__version__",
    # 错误
    "BagQueryError",
    "QueryShapeError",
    "SpecError",
    # 数据模型
    "Scalar",
    "Row",
    "Bag",
    "DiffEntry",
    "Relation",
    "Instance",
    "Slot",
    "TableSpec",
    "QueryDomain",
    "row_sort_key",
    # 查询树
    "QueryNode",
    "Scan",
    "Project",
    "EquiJoin",
    "LeftOuterJoin",
    "Distinct",
    "Union",
    "schema_of",
    "query_from_dict",
    # 求值
    "evaluate",
    "evaluate_on_vector",
    # 对照判定
    "BoundaryInfo",
    "Counterexample",
    "EquivalenceReport",
    "check_equivalence",
    "find_counterexample",
    # 声明式输入
    "spec_from_dict",
    "problem_from_dict",
    "load_problem",
]
