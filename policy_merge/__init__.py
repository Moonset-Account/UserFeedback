"""策略合并库：两个有限偏序保密体系的共同（格）体系构造。

公开入口见 :mod:`policy_merge.model` 与 :func:`policy_merge.solver.solve`。
"""

from .poset import Poset, transitive_closure
from .model import (
    Ref,
    L,
    R,
    M,
    PosetSpec,
    MergeSpec,
    MergeResult,
    ConflictCore,
    MergeTableRow,
    SearchLimitError,
    solve,
)

__all__ = [
    "Poset",
    "transitive_closure",
    "Ref",
    "L",
    "R",
    "M",
    "PosetSpec",
    "MergeSpec",
    "MergeResult",
    "ConflictCore",
    "MergeTableRow",
    "SearchLimitError",
    "solve",
]
