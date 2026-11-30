"""有向图可达性（仅依据当前激活边集合）。"""

from __future__ import annotations

from collections import deque
from typing import FrozenSet, Iterable, Mapping, Set, Tuple

from .model import Edge


def reachable_from(edges: FrozenSet[Edge], source: str) -> Set[str]:
    """从 ``source`` 出发沿激活有向边可达的全部虚拟区（含自身）。"""

    seen = {source}
    queue = deque([source])
    adjacency: dict = {}
    for src, dst in edges:
        adjacency.setdefault(src, []).append(dst)
    while queue:
        cur = queue.popleft()
        for nxt in adjacency.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def is_reachable(edges: FrozenSet[Edge], source: str, target: str) -> bool:
    return target in reachable_from(edges, source)


def evaluate_constraints(
    edges: FrozenSet[Edge], constraints: Iterable
) -> list:
    """返回当前边集合下所有被违反的约束（空列表表示全部满足）。

    * ``allow``（允许访问/必要连通）：``src`` 不可达 ``dst`` 即违反；
    * ``forbid``（必须隔离）：``src`` 可达 ``dst`` 即违反。
    """

    violations = []
    for constraint in constraints:
        ok = is_reachable(edges, constraint.src, constraint.dst)
        if constraint.is_isolation:
            ok = not ok
        if not ok:
            violations.append(constraint)
    return violations


def adjacency_map(edges: FrozenSet[Edge]) -> Mapping[str, Tuple[str, ...]]:
    adjacency: dict = {}
    for src, dst in edges:
        adjacency.setdefault(src, []).append(dst)
    return {src: tuple(sorted(dsts)) for src, dsts in adjacency.items()}
