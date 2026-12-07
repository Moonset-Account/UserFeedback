"""中位数约束的精确求解器。

值域用位次掩码（bitmask）表示：第 r 位为 1 表示该人可以取域中第 r 个值。
每个中位数答复被等价改写为两条基数（计数）约束，然后用带回溯的 DFS 求解：

* 每个节点先对全部基数约束做**定点域传播**（标准 cardinality 传播：
  紧界时强制灵活变量取/不取谓词值），传播失败即剪枝；
* 分支变量默认 MRV（当前域最小），值按位次升序；规范枚举时使用给定顺序；
* 传播只删除“任何可行解都不可能保留”的值，因此求解结果精确。

公开能力：

* :func:`find_assignments` 返回满足全部约束的完整赋值（值为位次）；
* :func:`possible_ranks` 逐个探测某人能否取某个位次，得到精确可能集。

仅使用标准库，面向本地合成的小 / 中等体量数据。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .model import lower_median_index

__all__ = [
    "LE",
    "GE",
    "CardConstraint",
    "median_constraints",
    "initial_domains",
    "propagate",
    "find_assignments",
    "possible_ranks",
    "assignments_to_values",
    "MedianGateOrderError",
]

LE = "<="
GE = ">="


class MedianGateOrderError(RuntimeError):
    """枚举顺序参数与变量集合不一致。"""


@dataclass(frozen=True)
class CardConstraint:
    """一条基数约束：``# {p in scope: rank(x_p) 落在 pred_mask 中} op bound``。

    ``pred_mask`` 的第 r 位为 1 表示位次 r 满足计数谓词。
    """

    scope: tuple[Any, ...]
    pred_mask: int
    op: str
    bound: int

    def count_bounds(self, domains: Mapping[Any, int]) -> tuple[int, int]:
        """在当前各变量域下，计数可达到的（最小可能值, 最大可能值）。

        对每个成员：若其当前域全部满足谓词则贡献固定 1；全部不满足固定 0；
        两者都有则贡献可 0 可 1。各变量独立择值，故求和即松弛上下界。
        """
        lo = 0
        hi = 0
        for person in self.scope:
            mask = domains[person]
            hit = mask & self.pred_mask
            if hit == 0:
                continue  # 固定贡献 0
            if hit == mask:
                lo += 1
                hi += 1  # 固定贡献 1
            else:
                hi += 1  # 混合：最小 0、最大 1
        return lo, hi

    def still_possible(self, domains: Mapping[Any, int]) -> bool:
        lo, hi = self.count_bounds(domains)
        if self.op == LE:
            return lo <= self.bound
        if self.op == GE:
            return hi >= self.bound
        raise ValueError(f"未知基数约束算子：{self.op!r}")  # pragma: no cover


def median_constraints(
    members: Sequence[Any], answer_rank: int, domain_size: int
) -> tuple[CardConstraint, CardConstraint]:
    """把“子群 lower-median 等于域中第 answer_rank 个值”改写为两条计数约束。

    设子群人数 n，较低中位数位次 k=(n-1)//2（0-based），答复值位次 r：

    * 严格小于答复值的成员数 ``# {x < a} <= k``
      （第 k 顺序统计量等于 a，至多 k 个数严格更小）；
    * 小于等于答复值的成员数 ``# {x <= a} >= k+1``
      （至少 k+1 个数不大于 a）。

    这两条合起来与“lower median == a”完全等价，对偶数人数取较低中位数
    的约定也由同一个 k 统一保证。
    """
    del domain_size  # 掩码由调用方按域大小构造；此处谓词只依赖 r
    n = len(members)
    k = lower_median_index(n)
    if answer_rank < 0:
        raise ValueError("answer_rank 必须非负")
    lt_mask = (1 << answer_rank) - 1          # 位次 0..r-1：rank < r
    le_mask = (1 << (answer_rank + 1)) - 1     # 位次 0..r：  rank <= r
    scope = tuple(members)
    return (
        CardConstraint(scope=scope, pred_mask=lt_mask, op=LE, bound=k),
        CardConstraint(scope=scope, pred_mask=le_mask, op=GE, bound=k + 1),
    )


def initial_domains(persons: Sequence[Any], domain_size: int) -> dict[Any, int]:
    full = (1 << domain_size) - 1
    return {p: full for p in persons}


def _iter_bits(mask: int):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def propagate(
    domains: Mapping[Any, int],
    constraints: Sequence[CardConstraint],
) -> dict[Any, int] | None:
    """对基数约束做定点域传播。

    返回收缩后的新域字典；若任一约束在当前域下已不可能满足则返回 ``None``。

    对一条计数约束，把作用域成员分为“必满足谓词 / 必不满足 / 灵活”三类，
    设必满足数为 m1、灵活数为 f：

    * ``count <= B``：若 m1 > B 则失败；令 cap = B - m1，当 cap == 0 时
      所有灵活成员必须取不满足谓词的值；
    * ``count >= A``：若 m1 + f < A 则失败；令 need = A - m1，当 need == f
      时所有灵活成员必须取满足谓词的值。

    跨约束共享人员，故循环到域不再变化（掩码只收缩，必终止）。
    """
    dom: dict[Any, int] = dict(domains)
    while True:
        changed = False
        for constraint in constraints:
            m1 = 0
            flexible: list[tuple[Any, int]] = []
            pred = constraint.pred_mask
            for person in constraint.scope:
                mask = dom[person]
                satisfied = mask & pred
                if satisfied == 0:
                    continue  # 该成员当前所有值都不满足谓词：固定贡献 0
                if satisfied == mask:
                    m1 += 1  # 该成员当前所有值都满足谓词：固定贡献 1
                else:
                    flexible.append((person, mask))

            f = len(flexible)
            if constraint.op == LE:
                cap = constraint.bound - m1
                if cap < 0:
                    return None
                if cap == 0 and flexible:
                    # 灵活成员一个都不能再贡献计数 -> 强制取谓词外的值。
                    for person, mask in flexible:
                        narrowed = mask & ~pred
                        if narrowed == 0:
                            return None
                        if narrowed != mask:
                            dom[person] = narrowed
                            changed = True
            elif constraint.op == GE:
                need = constraint.bound - m1
                if need > f:
                    return None
                if need == f and flexible:
                    # 所有灵活成员都必须贡献计数 -> 强制取谓词内的值。
                    for person, mask in flexible:
                        narrowed = mask & pred
                        if narrowed == 0:
                            return None
                        if narrowed != mask:
                            dom[person] = narrowed
                            changed = True
            else:  # pragma: no cover
                raise ValueError(f"未知基数约束算子：{constraint.op!r}")
        if not changed:
            return dom


def find_assignments(
    domains: Mapping[Any, int],
    constraints: Sequence[CardConstraint],
    *,
    order: Sequence[Any] | None = None,
    limit: int | None = None,
) -> list[dict[Any, int]]:
    """DFS 枚举满足约束的完整赋值（值为位次）。

    :param domains: 每人当前的位次掩码（通常是初始全域，探测时可把某人收窄）。
    :param constraints: 全部基数约束。
    :param order: 固定的变量赋值顺序；给出时按该顺序、位次升序产出，
        即字典序规范枚举（传播可能先行把某些变量收窄为单值，不影响顺序语义）。
        为 ``None`` 时使用 MRV 动态选变量（求可行性更快）。
    :param limit: 最多返回多少个解；``None`` 表示全部枚举。
    """
    all_vars = list(domains.keys())
    if order is not None:
        order_tuple = tuple(order)
        if len(order_tuple) != len(all_vars) or set(order_tuple) != set(all_vars):
            raise MedianGateOrderError("order 必须恰好是 domains 中全部变量的一个排列")
    else:
        order_tuple = None

    root = propagate(domains, constraints)
    if root is None:
        return []

    solutions: list[dict[Any, int]] = []

    def leaf_assignment(dom: Mapping[Any, int]) -> dict[Any, int]:
        return {p: (dom[p] & -dom[p]).bit_length() - 1 for p in all_vars}

    def dfs(dom: Mapping[Any, int]) -> None:
        if limit is not None and len(solutions) >= limit:
            return

        # 所有变量都已收窄为单值 -> 一个完整可行赋值（传播已保证约束）。
        if all(mask.bit_count() == 1 for mask in dom.values()):
            solutions.append(leaf_assignment(dom))
            return

        if order_tuple is not None:
            person = next(p for p in order_tuple if dom[p].bit_count() > 1)
        else:
            person = min(
                (p for p in all_vars if dom[p].bit_count() > 1),
                key=lambda p: (dom[p].bit_count(), all_vars.index(p)),
            )

        mask = dom[person]
        for rank in _iter_bits(mask):  # 位次升序，保证规范枚举顺序
            child = dict(dom)
            child[person] = 1 << rank
            propagated = propagate(child, constraints)
            if propagated is not None:
                dfs(propagated)
            if limit is not None and len(solutions) >= limit:
                return

    dfs(root)
    return solutions


def possible_ranks(
    person: Any,
    domains: Mapping[Any, int],
    constraints: Sequence[CardConstraint],
) -> frozenset[int]:
    """精确计算 ``person`` 在给定约束下仍可取值的位次集合。

    对该人域中的每个位次做一次“固定为该值 + 求一个可行解”的探测；
    探测使用 MRV、传播与解数上限 1。
    """
    if person not in domains:
        raise KeyError(f"未知人员 {person!r}")
    feasible: set[int] = set()
    for rank in _iter_bits(domains[person]):
        narrowed = dict(domains)
        narrowed[person] = 1 << rank
        if find_assignments(narrowed, constraints, limit=1):
            feasible.add(rank)
    return frozenset(feasible)


def assignments_to_values(
    rank_assignments: Sequence[Mapping[Any, int]],
    domain_values: Sequence[Any],
    persons: Sequence[Any],
) -> tuple[dict[Any, Any], ...]:
    """把位次赋值列表转换成原始域值赋值元组，键顺序按 ``persons`` 规范排列。"""
    return tuple(
        {person: domain_values[rank_assignment[person]] for person in persons}
        for rank_assignment in rank_assignments
    )
