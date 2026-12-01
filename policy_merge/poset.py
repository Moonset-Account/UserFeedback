"""有限偏序的基础运算（传递闭包、最小上界、最大下界、格判定）。

内部以整数位集表示可达集合：``reach[i]`` 的第 ``j`` 位为 1 表示
``i <= j``（包含自反）。所有运算只依赖 Python 3.11 标准库。
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple


def transitive_closure(
    n: int, edges: Iterable[Tuple[int, int]]
) -> List[int]:
    """由有序对（严格边或含自反均可）求传递闭包位集。

    返回长度为 ``n`` 的列表，元素 ``reach[i]`` 是从 ``i`` 可达（含自身）
    的全部下标位集。输入含环时抛出 :class:`ValueError`。
    """
    reach = [1 << i for i in range(n)]
    for a, b in edges:
        if not (0 <= a < n and 0 <= b < n):
            raise ValueError(f"边引用了不存在的下标: ({a}, {b}), n={n}")
        reach[a] |= 1 << b
    # Floyd-Warshall，位集实现。
    for k in range(n):
        bit_k = 1 << k
        row_k = reach[k]
        for i in range(n):
            if reach[i] & bit_k:
                reach[i] |= row_k
    # 反对称性：i 与 j 互相可达即存在环。
    for i in range(n):
        for j in range(i + 1, n):
            if (reach[i] >> j) & 1 and (reach[j] >> i) & 1:
                raise ValueError(
                    f"输入关系存在环：下标 {i} 与 {j} 互相可达"
                )
    return reach


class Poset:
    """带标签名的有限偏序。

    Parameters
    ----------
    labels:
        按稳定顺序给出的标签名，需互不相同。
    order:
        ``a <= b`` 形式的有序对（标签名），只需给直接边，构造时做闭包；
        自反对可省略。
    """

    def __init__(
        self, labels: Sequence[str], order: Iterable[Tuple[str, str]]
    ) -> None:
        if not labels:
            raise ValueError("偏序至少需要一个标签")
        if len(set(labels)) != len(labels):
            raise ValueError(f"标签名重复: {list(labels)}")
        self.labels: Tuple[str, ...] = tuple(labels)
        self.index = {name: i for i, name in enumerate(self.labels)}
        raw_edges: List[Tuple[int, int]] = []
        for a, b in order:
            if a not in self.index or b not in self.index:
                raise ValueError(f"有序对引用了未知标签: ({a}, {b})")
            if a != b:
                raw_edges.append((self.index[a], self.index[b]))
        self.reach: List[int] = transitive_closure(len(labels), raw_edges)
        # 直接边（去掉可由其他边推出的冗余边），便于展示。
        self.cover_edges: Tuple[Tuple[str, str], ...] = tuple(
            sorted(
                (self.labels[i], self.labels[j])
                for i in range(len(labels))
                for j in range(len(labels))
                if i != j and self.le_index(i, j) and not self._has_intermediate(i, j)
            )
        )

    @property
    def n(self) -> int:
        return len(self.labels)

    def le_index(self, i: int, j: int) -> bool:
        """下标层面的 ``i <= j``。"""
        return bool((self.reach[i] >> j) & 1)

    def le(self, a: str, b: str) -> bool:
        """标签层面的 ``a <= b``。"""
        return self.le_index(self.index[a], self.index[b])

    def _has_intermediate(self, i: int, j: int) -> bool:
        for k in range(self.n):
            if k == i or k == j:
                continue
            if self.le_index(i, k) and self.le_index(k, j):
                return True
        return False

    def common_upper_bounds(self, i: int, j: int) -> int:
        return self.reach[i] & self.reach[j]

    def common_lower_bounds(self, i: int, j: int) -> int:
        mask = 0
        for k in range(self.n):
            if self.le_index(k, i) and self.le_index(k, j):
                mask |= 1 << k
        return mask

    def lub(self, i: int, j: int) -> int | None:
        """最小共同上界下标；不存在返回 ``None``。"""
        ups = self.common_upper_bounds(i, j)
        if ups == 0:
            return None
        candidates = [t for t in range(self.n) if (ups >> t) & 1]
        for t in candidates:
            # t 是最小上界 ⇔ 每个共同上界 u 都满足 t <= u。
            if all(self.le_index(t, u) for u in candidates):
                return t
        return None

    def glb(self, i: int, j: int) -> int | None:
        """最大共同下界下标；不存在返回 ``None``。"""
        lows = self.common_lower_bounds(i, j)
        if lows == 0:
            return None
        candidates = [t for t in range(self.n) if (lows >> t) & 1]
        for t in candidates:
            # t 是最大下界 ⇔ 每个共同下界 u 都满足 u <= t。
            if all(self.le_index(u, t) for u in candidates):
                return t
        return None

    def is_lattice(self) -> bool:
        """任意两个元素是否都同时拥有最小上界与最大下界。"""
        for i in range(self.n):
            for j in range(i, self.n):
                if self.lub(i, j) is None or self.glb(i, j) is None:
                    return False
        return True

    def all_lub_glb_pairs(
        self,
    ) -> Tuple[Tuple[Tuple[int, int], int | None, int | None], ...]:
        """返回所有原本存在 lub 或 glb 的元素对及结果，供保持约束使用。

        对角对（自反）不收录；两者都不存在的对也不收录。不存在的一侧
        以 ``None`` 占位，求解器只保持实际存在的那一侧。
        """
        out = []
        for i in range(self.n):
            for j in range(i + 1, self.n):
                u = self.lub(i, j)
                d = self.glb(i, j)
                if u is not None or d is not None:
                    out.append(((i, j), u, d))
        return tuple(out)

    def closure_pairs(self) -> Tuple[Tuple[str, str], ...]:
        """闭包中全部非自反有序对 ``(a, b)``（``a < b``）。"""
        return tuple(
            (self.labels[i], self.labels[j])
            for i in range(self.n)
            for j in range(self.n)
            if i != j and self.le_index(i, j)
        )
