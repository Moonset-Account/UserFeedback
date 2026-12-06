"""隐私发布核心：五的整数倍受控舍入。

问题概述
========
输入：

* 非负整数交叉表 ``X``（r 行 c 列）；
* 禁止出现记录的格子集合 ``forbidden``：发布值必须为 0；
* 每个格子的非负权重 ``weights``；
* 可选的上一稿已获准锁定值 ``locks``（格子值 / 行边际 / 列边际 / 总计）。

规则：

1. 每个格子只能发布原数向上或向下最近的五的倍数（本身已是五的倍数时
   只能保持不变）；禁止格必须发布 0；
2. 发布表的每行边际、每列边际、总计都必须等于实际公开单元格相加的结果，
   且边际、总计同样只能取各自原数向上/向下最近的五的倍数；
3. 最小化加权单元格绝对误差之和；
4. 同分时取行优先字典序最小的发布表；
5. 锁定后无解时，返回一组互相冲突、且删去其中任意一项即可恢复可行的
   锁定条件（包含意义下的最小冲突集，IIS）。

建模
====
对格子 (i,j)，令 ``base = 5 * (x // 5)``、``r = x % 5``，引入 0/1 变量
``z_ij``，发布值 ``y_ij = base + 5 * z_ij``（r=0 或禁止格时 z 固定）。
行/列/总计的舍入选择转化为二分网络上的带下界最小费用环流，用
:mod:`privacy_publish.flow` 求解；锁定即收紧对应边的上下界。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .flow import BoundedMinCostFlow

# ---------------------------------------------------------------------------
# 对外数据类型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Lock:
    """一条锁定条件（上一稿已获准的公开值）。

    :param kind:  ``"cell" | "row" | "column" | "total"``
    :param target: 格子为 ``(i, j)``，行/列为下标，总计为 ``None``
    :param value: 锁定的发布值，必须是非负的五的倍数
    :param lock_id: 可选标识，冲突回报时原样带回
    """

    kind: str
    target: Any
    value: int
    lock_id: Any = None

    @staticmethod
    def cell(i: int, j: int, value: int, lock_id: Any = None) -> "Lock":
        return Lock("cell", (i, j), value, lock_id)

    @staticmethod
    def row(i: int, value: int, lock_id: Any = None) -> "Lock":
        return Lock("row", i, value, lock_id)

    @staticmethod
    def column(j: int, value: int, lock_id: Any = None) -> "Lock":
        return Lock("column", j, value, lock_id)

    @staticmethod
    def total(value: int, lock_id: Any = None) -> "Lock":
        return Lock("total", None, value, lock_id)

    def label(self) -> str:
        """便于阅读的冲突说明。"""
        ident = f"[{self.lock_id}] " if self.lock_id is not None else ""
        if self.kind == "cell":
            i, j = self.target
            return f"{ident}格子({i},{j})锁定为{self.value}"
        if self.kind == "row":
            return f"{ident}第{self.target}行边际锁定为{self.value}"
        if self.kind == "column":
            return f"{ident}第{self.target}列边际锁定为{self.value}"
        return f"{ident}总计锁定为{self.value}"


class InfeasibleError(Exception):
    """不带锁定的基础发布问题本身无解（例如禁止格原值不小于 5）。"""


class LockConflictError(Exception):
    """锁定条件导致无解；携带一组包含意义下最小的冲突锁定。"""

    def __init__(self, conflicting_locks: List[Lock], message: str = ""):
        self.conflicting_locks = conflicting_locks
        if not message:
            message = "锁定条件互相冲突：" + "；".join(
                lock.label() for lock in conflicting_locks
            )
        super().__init__(message)


@dataclass
class PublishResult:
    """发布结果。"""

    table: List[List[int]]
    row_marginals: List[int]
    column_marginals: List[int]
    total: int
    objective: float
    locks: List[Lock] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 输入规整与校验
# ---------------------------------------------------------------------------


def _normalize_locks(
    locks: Optional[Sequence[Any]], r: int, c: int
) -> List[Lock]:
    if locks is None:
        return []
    normalized: List[Lock] = []
    used_auto_ids: set = set()
    for pos, item in enumerate(locks):
        if isinstance(item, Lock):
            lock = item
        elif isinstance(item, dict):
            lock = Lock(
                kind=item["kind"],
                target=item.get("target"),
                value=item["value"],
                lock_id=item.get("lock_id"),
            )
        elif isinstance(item, (tuple, list)):
            kind = item[0]
            if kind == "cell":
                _, i, j, value = item
                lock = Lock.cell(i, j, value)
            elif kind == "row":
                _, i, value = item
                lock = Lock.row(i, value)
            elif kind in ("column", "col"):
                _, j, value = item
                lock = Lock.column(j, value)
            elif kind == "total":
                _, value = item
                lock = Lock.total(value)
            else:
                raise ValueError(f"未知锁定类型：{kind!r}")
        else:
            raise TypeError(f"无法识别的锁定条件：{item!r}")

        if lock.kind not in ("cell", "row", "column", "total"):
            raise ValueError(f"未知锁定类型：{lock.kind!r}")
        if not isinstance(lock.value, int) or lock.value < 0 or lock.value % 5 != 0:
            raise ValueError(
                f"锁定值必须是非负的五的倍数：{lock.label()}"
            )
        if lock.kind == "cell":
            i, j = lock.target
            if not (0 <= i < r and 0 <= j < c):
                raise ValueError(f"锁定格子越界：{lock.label()}")
        elif lock.kind == "row" and not 0 <= lock.target < r:
            raise ValueError(f"行锁定越界：{lock.label()}")
        elif lock.kind == "column" and not 0 <= lock.target < c:
            raise ValueError(f"列锁定越界：{lock.label()}")

        if lock.lock_id is None:
            auto_id = f"lock#{pos}"
            while auto_id in used_auto_ids:
                auto_id += "'"
            used_auto_ids.add(auto_id)
            lock = Lock(lock.kind, lock.target, lock.value, auto_id)
        normalized.append(lock)
    return normalized


@dataclass
class _CellPrep:
    base: int          # 向下取整到 5 的倍数
    rem: int           # x % 5
    weight: float
    forbidden: bool
    fixed_z: Optional[int]  # 非 None 表示该格子 z 被结构性固定
    c0: float          # z=0 时的绝对误差费用 w * rem
    delta: float       # z=1 相对 z=0 的费用增量 w * (5 - 2*rem)


@dataclass
class _Prep:
    r: int
    c: int
    cells: List[List[_CellPrep]]
    row_lower: List[int]   # k_i
    col_lower: List[int]   # l_j
    row_upper_extra: List[int]  # 行边际原值非五倍数时为 1，否则 0
    col_upper_extra: List[int]  # 列边际原值非五倍数时为 1，否则 0
    total_lower: int       # w0
    total_upper_extra: int  # rem(总计) > 0 时为 1
    constant_cost: float


def _prepare(
    table: Sequence[Sequence[int]],
    forbidden: Sequence[Tuple[int, int]],
    weights: Any,
) -> _Prep:
    if not isinstance(table, (list, tuple)):
        raise TypeError("table 必须是二维序列")
    r = len(table)
    if r == 0:
        raise ValueError("交叉表至少需要一行")
    row0 = table[0]
    if not isinstance(row0, (list, tuple)) or len(row0) == 0:
        raise ValueError("交叉表至少需要一列")
    c = len(row0)
    for row in table:
        if not isinstance(row, (list, tuple)) or len(row) != c:
            raise ValueError("table 必须是矩形二维数组")
        for x in row:
            if not isinstance(x, int) or isinstance(x, bool) or x < 0:
                raise ValueError("table 中每个元素必须是非负整数")

    forbidden_set = set()
    for pair in forbidden:
        i, j = pair
        if not (0 <= i < r and 0 <= j < c):
            raise ValueError(f"禁止格坐标越界：{(i, j)}")
        forbidden_set.add((i, j))

    if weights is None:
        wmat = [[1.0] * c for _ in range(r)]
    elif isinstance(weights, (int, float)):
        if weights < 0:
            raise ValueError("权重必须非负")
        wmat = [[float(weights)] * c for _ in range(r)]
    else:
        if len(weights) != r or any(len(row) != c for row in weights):
            raise ValueError("weights 形状必须与 table 一致")
        wmat = []
        for row in weights:
            for w in row:
                if not isinstance(w, (int, float)) or isinstance(w, bool) or w < 0:
                    raise ValueError("权重必须是非负数字")
            wmat.append([float(w) for w in row])

    cells: List[List[_CellPrep]] = []
    constant_cost = 0.0
    for i in range(r):
        row_prep: List[_CellPrep] = []
        for j in range(c):
            x = table[i][j]
            base = 5 * (x // 5)
            rem = x % 5
            w = wmat[i][j]
            is_forbidden = (i, j) in forbidden_set
            if is_forbidden and base > 0:
                # 禁止格必须发布 0，但 0 不是该原值最近的两个五倍数之一。
                raise InfeasibleError(
                    f"禁止格 ({i},{j}) 原值为 {x}，无法发布为 0（0 不在其"
                    f"允许的五倍数舍入选项中），基础问题无解"
                )
            if rem == 0:
                fixed_z: Optional[int] = 0
            elif is_forbidden:
                fixed_z = 0
            else:
                fixed_z = None
            c0 = w * rem
            delta = w * (5 - 2 * rem)
            constant_cost += c0
            row_prep.append(
                _CellPrep(
                    base=base,
                    rem=rem,
                    weight=w,
                    forbidden=is_forbidden,
                    fixed_z=fixed_z,
                    c0=c0,
                    delta=delta,
                )
            )
        cells.append(row_prep)

    # 行/列下界：base 总和对应的配额之外，必须向上舍入的最少格子数。
    # 上界扩展位：仅当对应边际原值不是五的倍数时，才允许再向上舍入一次。
    row_lower = [0] * r
    col_lower = [0] * c
    row_upper_extra = [0] * r
    col_upper_extra = [0] * c
    total_base_units = 0
    for i in range(r):
        row_sum = sum(table[i])
        row_base_sum = sum(cells[i][j].base for j in range(c))
        row_lower[i] = row_sum // 5 - row_base_sum // 5
        row_upper_extra[i] = 1 if row_sum % 5 != 0 else 0
        total_base_units += row_base_sum // 5
    for j in range(c):
        col_sum = sum(table[i][j] for i in range(r))
        col_base_sum = sum(cells[i][j].base for i in range(r))
        col_lower[j] = col_sum // 5 - col_base_sum // 5
        col_upper_extra[j] = 1 if col_sum % 5 != 0 else 0

    grand_total = sum(sum(row) for row in table)
    total_lower = grand_total // 5 - total_base_units
    total_upper_extra = 1 if grand_total % 5 != 0 else 0

    return _Prep(
        r=r,
        c=c,
        cells=cells,
        row_lower=row_lower,
        col_lower=col_lower,
        row_upper_extra=row_upper_extra,
        col_upper_extra=col_upper_extra,
        total_lower=total_lower,
        total_upper_extra=total_upper_extra,
        constant_cost=constant_cost,
    )


# ---------------------------------------------------------------------------
# 网络求解
# ---------------------------------------------------------------------------


def _build_and_solve(
    prep: _Prep,
    fixed_z: Dict[Tuple[int, int], int],
    fixed_u: Dict[int, int],
    fixed_v: Dict[int, int],
    fixed_w: Optional[int],
):
    """构造并求解一次带下界最小费用环流。

    返回 ``(最小费用, 网络对象)``；不可行返回 ``(None, None)``。
    网络对象的边流量可用于还原 z/u/v/w。
    """
    r, c = prep.r, prep.c
    # 节点布局：S'（显式源点）、S（内部源）、行节点、列节点、T（汇点）。
    sp = 0
    s = 1
    row_node = 2
    col_node = 2 + r
    t = 2 + r + c
    n = t + 1
    flow = BoundedMinCostFlow(n)

    # S' -> S：总计舍入选择。其流量等于整张网络的 s->t 总流量，
    # 上下界即总计允许的五倍数对应区间；锁定总计时收紧为单点。
    lo = prep.total_lower
    hi = lo + prep.total_upper_extra
    if fixed_w is not None:
        lo = hi = fixed_w
    flow.add_edge(sp, s, lo, hi, 0, key=("w",))

    # S -> 行节点：行边际舍入选择。
    for i in range(r):
        lo = prep.row_lower[i]
        hi = lo + prep.row_upper_extra[i]
        if i in fixed_u:
            lo = hi = fixed_u[i]
        flow.add_edge(s, row_node + i, lo, hi, 0, key=("u", i))

    # 行节点 -> 列节点：格子的 0/1 舍入变量。
    for i in range(r):
        for j in range(c):
            cell = prep.cells[i][j]
            if cell.fixed_z is not None:
                lo = hi = cell.fixed_z
            elif (i, j) in fixed_z:
                lo = hi = fixed_z[(i, j)]
            else:
                lo, hi = 0, 1
            flow.add_edge(
                row_node + i,
                col_node + j,
                lo,
                hi,
                cell.delta,
                key=("z", i, j),
            )

    # 列节点 -> T：列边际舍入选择。
    for j in range(c):
        lo = prep.col_lower[j]
        hi = lo + prep.col_upper_extra[j]
        if j in fixed_v:
            lo = hi = fixed_v[j]
        flow.add_edge(col_node + j, t, lo, hi, 0, key=("v", j))

    cost = flow.solve(source=sp, sink=t)
    if cost is None:
        return None, None
    return cost, flow


def _edge_flow_map(flow: BoundedMinCostFlow) -> Dict[Any, int]:
    return {edge.key: edge.flow for edge in flow.edges}


def _cost_equal(a: float, b: float) -> bool:
    if a == b:
        return True
    scale = max(1.0, abs(a), abs(b))
    return abs(a - b) <= 1e-9 * scale


# ---------------------------------------------------------------------------
# 锁定 -> 固定变量
# ---------------------------------------------------------------------------


def _locks_to_fixings(
    prep: _Prep, locks: Sequence[Lock]
) -> Tuple[Dict[Tuple[int, int], int], Dict[int, int], Dict[int, int], Dict[str, int]]:
    """把锁定值翻译成网络固定量；超出舍入选项时抛出 ``ValueError``。

    这里只做「该锁定值是否是对应对象允许的五倍数选项」的单条校验；
    多条锁定之间、锁定与禁止格之间的组合冲突交给网络可行性与 IIS 处理。
    """
    fixed_z: Dict[Tuple[int, int], int] = {}
    fixed_u: Dict[int, int] = {}
    fixed_v: Dict[int, int] = {}
    fixed_w: Dict[str, int] = {}

    for lock in locks:
        if lock.kind == "cell":
            i, j = lock.target
            cell = prep.cells[i][j]
            options = {cell.base}
            if cell.fixed_z is None:
                options.add(cell.base + 5)
            if cell.forbidden:
                # 禁止格只允许发布 0。
                options = {0}
            if lock.value not in options:
                raise ValueError(
                    f"{lock.label()} 不是格子({i},{j})允许的舍入值"
                    f"（允许值：{sorted(options)}）"
                )
            fixed_z[(i, j)] = (lock.value - cell.base) // 5
        elif lock.kind == "row":
            i = lock.target
            base_sum = sum(prep.cells[i][j].base for j in range(prep.c))
            k = prep.row_lower[i]
            options = {base_sum + 5 * k}
            if prep.row_upper_extra[i]:
                options.add(base_sum + 5 * (k + 1))
            if lock.value not in options:
                raise ValueError(
                    f"{lock.label()} 不是第{i}行边际允许的舍入值"
                    f"（允许值：{sorted(options)}）"
                )
            fixed_u[i] = (lock.value - base_sum) // 5
        elif lock.kind == "column":
            j = lock.target
            base_sum = sum(prep.cells[i][j].base for i in range(prep.r))
            l = prep.col_lower[j]
            options = {base_sum + 5 * l}
            if prep.col_upper_extra[j]:
                options.add(base_sum + 5 * (l + 1))
            if lock.value not in options:
                raise ValueError(
                    f"{lock.label()} 不是第{j}列边际允许的舍入值"
                    f"（允许值：{sorted(options)}）"
                )
            fixed_v[j] = (lock.value - base_sum) // 5
        else:  # total
            base_sum = sum(
                prep.cells[i][j].base
                for i in range(prep.r)
                for j in range(prep.c)
            )
            w0 = prep.total_lower
            options = {base_sum + 5 * w0}
            if prep.total_upper_extra:
                options.add(base_sum + 5 * (w0 + 1))
            if lock.value not in options:
                raise ValueError(
                    f"{lock.label()} 不是总计允许的舍入值"
                    f"（允许值：{sorted(options)}）"
                )
            fixed_w["w"] = (lock.value - base_sum) // 5

    return fixed_z, fixed_u, fixed_v, fixed_w


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def solve_publish(
    table: Sequence[Sequence[int]],
    forbidden: Optional[Sequence[Tuple[int, int]]] = None,
    weights: Any = None,
    locks: Optional[Sequence[Any]] = None,
) -> PublishResult:
    """求满足全部发布规则的最优整张发布表。

    :param table: 非负整数二维交叉表
    :param forbidden: 必须发布为 0 的格子坐标列表
    :param weights: 每格权重（二维数组、标量或 ``None`` 表示全 1）
    :param locks: :class:`Lock` 列表（也接受简写元组/字典）
    :raises InfeasibleError: 无锁定时基础问题本身无解
    :raises LockConflictError: 锁定导致无解，异常中带最小冲突锁定集
    :raises ValueError: 输入形状/取值非法，或锁定值根本不是允许的五倍数
    """
    forbidden = list(forbidden or [])
    prep = _prepare(table, forbidden, weights)
    r, c = prep.r, prep.c
    lock_list = _normalize_locks(locks, r, c)

    # 1) 基础问题（无锁定）必须可行。
    base_cost, _ = _build_and_solve(prep, {}, {}, {}, None)
    if base_cost is None:  # pragma: no cover - _prepare 已拦截常见情形
        raise InfeasibleError("基础发布问题无解：舍入约束无法同时满足")

    # 2) 单条锁定值合法性（非法值直接 ValueError，不进入冲突分析）。
    fixed_z, fixed_u, fixed_v, fixed_w_map = _locks_to_fixings(prep, lock_list)
    fixed_w = fixed_w_map.get("w")

    # 3) 全部锁定一起求解。
    full_cost, _ = _build_and_solve(
        prep, fixed_z, fixed_u, fixed_v, fixed_w
    )

    if full_cost is None:
        # 4) 删除过滤求包含意义下最小的冲突锁定集（IIS）。
        conflict = _find_conflict_subset(
            prep, lock_list, fixed_z, fixed_u, fixed_v, fixed_w
        )
        raise LockConflictError(conflict)

    best_delta = full_cost

    # 5) 同分字典序决胜：按行优先逐格尝试把 z 固定为 0。
    # 只把「固定为 0 后仍存在最优解」的格子写入固定集合；其余格子保持
    # 自由，在后续格子的决策中继续参与流量调整。
    lex_fixed_z = dict(fixed_z)
    for i in range(r):
        for j in range(c):
            cell = prep.cells[i][j]
            if cell.fixed_z is not None or (i, j) in fixed_z:
                continue  # 结构固定或已锁定，没有选择空间
            trial = dict(lex_fixed_z)
            trial[(i, j)] = 0
            trial_cost, _ = _build_and_solve(
                prep, trial, fixed_u, fixed_v, fixed_w
            )
            if trial_cost is not None and _cost_equal(trial_cost, best_delta):
                lex_fixed_z[(i, j)] = 0
            # 否则不固定：隐含该格在任一最优解中都取 1。

    # 6) 用决胜后的网络流量还原整张发布表。
    final_cost, final_flow = _build_and_solve(
        prep, lex_fixed_z, fixed_u, fixed_v, fixed_w
    )
    assert final_cost is not None and _cost_equal(final_cost, best_delta)
    flows = _edge_flow_map(final_flow)

    published: List[List[int]] = [[0] * c for _ in range(r)]
    for i in range(r):
        for j in range(c):
            cell = prep.cells[i][j]
            z = flows[("z", i, j)]
            published[i][j] = cell.base + 5 * z

    row_marginals = [0] * r
    base_rows = [sum(prep.cells[i][j].base for j in range(c)) for i in range(r)]
    for i in range(r):
        row_marginals[i] = base_rows[i] + 5 * flows[("u", i)]

    col_marginals = [0] * c
    base_cols = [sum(prep.cells[i][j].base for i in range(r)) for j in range(c)]
    for j in range(c):
        col_marginals[j] = base_cols[j] + 5 * flows[("v", j)]

    base_total = sum(
        prep.cells[i][j].base for i in range(r) for j in range(c)
    )
    total = base_total + 5 * flows[("w",)]

    objective = prep.constant_cost + final_cost

    # 7) 审计不变量：边际/总计必须等于公开单元格实际相加结果。
    assert all(
        sum(published[i]) == row_marginals[i] for i in range(r)
    )
    assert all(
        sum(published[i][j] for i in range(r)) == col_marginals[j]
        for j in range(c)
    )
    assert sum(row_marginals) == total
    assert sum(col_marginals) == total

    return PublishResult(
        table=published,
        row_marginals=row_marginals,
        column_marginals=col_marginals,
        total=total,
        objective=objective,
        locks=list(lock_list),
    )


def _find_conflict_subset(
    prep: _Prep,
    locks: List[Lock],
    fixed_z: Dict[Tuple[int, int], int],
    fixed_u: Dict[int, int],
    fixed_v: Dict[int, int],
    fixed_w: Optional[int],
) -> List[Lock]:
    """删除过滤：得到包含意义下最小的不可行锁定子集。

    初始全集已确认不可行。逐条尝试移除：移除后仍不可行则永久删除
    （它不是冲突所必需的），恢复可行则保留。结束时保留下来的集合满足
    「整体不可行，且删去任意一项即可行」。
    """

    def feasible_with(active: List[Lock]) -> bool:
        fz, fu, fv, fw_map = _locks_to_fixings(prep, active)
        cost, _ = _build_and_solve(prep, fz, fu, fv, fw_map.get("w"))
        return cost is not None

    kept = list(locks)
    for lock in locks:
        candidate = [item for item in kept if item is not lock]
        if not feasible_with(candidate):
            kept = candidate  # 没有它仍不可行：它对冲突不是必需的
    # 复核：整体不可行。
    assert not feasible_with(kept)
    # 复核：删去任意单项后可行（最小性）。
    for lock in kept:
        assert feasible_with([item for item in kept if item is not lock])
    return kept
