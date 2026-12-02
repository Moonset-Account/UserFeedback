"""测试用合成场景夹具（全部为本地构造数据）。"""

from __future__ import annotations

import random
from typing import Any

from cardjoin.model import (
    Column,
    JoinRequest,
    JoinSpec,
    Marginal,
    Predicate,
    TableStats,
)


def exact_three_col_request() -> JoinRequest:
    """三列等值联接且两侧统计把实例唯一钉死，联接结果恰为 1。"""
    left = TableStats(
        name="exact_L",
        total_rows=3,
        columns=(
            Column("a", ("A", "B")),
            Column("b", ("x", "y")),
            Column("c", ("p", "q")),
        ),
        allowed_rows=(
            ("A", "x", "p"),  # L0 与 R0 完全相同
            ("A", "y", "p"),  # L1
            ("B", "x", "q"),  # L2
        ),
        marginals=(
            Marginal(("a",), ("A",), 2),
            Marginal(("a",), ("B",), 1),
            Marginal(("b", "c"), ("x", "p"), 1),  # 只匹配 L0 -> m0=1
        ),
    )
    right = TableStats(
        name="exact_R",
        total_rows=3,
        columns=(
            Column("a", ("A", "B")),
            Column("b", ("x", "y")),
            Column("c", ("p", "q")),
        ),
        allowed_rows=(
            ("A", "x", "p"),  # R0 与 L0 匹配
            ("A", "x", "q"),  # R1
            ("B", "y", "q"),  # R2
        ),
        marginals=(
            Marginal(("a",), ("A",), 2),
            Marginal(("a",), ("B",), 1),
            Marginal(("b", "c"), ("x", "p"), 1),  # 只匹配 R0 -> n0=1
        ),
    )
    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(("a", "b", "c"), ("a", "b", "c")),
    )


def ambiguous_mirror_request(n: int = 4) -> JoinRequest:
    """两侧各两个互异联接键组合，统计只有冗余/显式零约束，极值为 0 与 n^2。"""
    columns = (
        Column("k1", ("X", "Y")),  # 所有允许行都用 X；Y 仅出现在显式零里
        Column("k2", ("p", "q")),
        Column("k3", (0, 1)),
    )
    rows = (
        ("X", "p", 0),  # P / U：键 K0
        ("X", "q", 1),  # Q / V：键 K1
    )
    marginals = (
        Marginal(("k1",), ("X",), n),       # 匹配全部组合，与总行数等式冗余
        Marginal(("k1",), ("Y",), 0),       # 显式零：Y 不得出现（本来也没有）
    )
    left = TableStats("mirror_L", n, columns, rows, marginals)
    right = TableStats("mirror_R", n, columns, rows, marginals)
    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(("k1", "k2", "k3"), ("k1", "k2", "k3")),
    )


def triangular_infeasible_table(name: str) -> TableStats:
    """三条单列频数各自 count=3<=N=3 且取值都在域内，但线性方程组矛盾。

    p0=(A,X,u), p1=(A,Y,Z), p2=(B,X,Z)，N=3：
      a=A: m0+m1=3
      b=X: m0+m2=3
      c=Z: m1+m2=3
    三式相加给出 2(m0+m1+m2)=9，与 m0+m1+m2=3 矛盾。
    """
    return TableStats(
        name=name,
        total_rows=3,
        columns=(
            Column("a", ("A", "B")),
            Column("b", ("X", "Y")),
            Column("c", ("u", "Z")),
        ),
        allowed_rows=(
            ("A", "X", "u"),
            ("A", "Y", "Z"),
            ("B", "X", "Z"),
        ),
        marginals=(
            Marginal(("a",), ("A",), 3),
            Marginal(("b",), ("X",), 3),
            Marginal(("c",), ("Z",), 3),
        ),
    )


def tiny_feasible_table(name: str) -> TableStats:
    return TableStats(
        name=name,
        total_rows=2,
        columns=(
            Column("a", ("A", "B")),
            Column("b", ("x", "y")),
        ),
        allowed_rows=(("A", "x"), ("B", "y")),
        marginals=(
            Marginal(("a",), ("A",), 1),
            Marginal(("a",), ("B",), 1),
        ),
    )


def contradiction_request(bad_side: str = "left") -> JoinRequest:
    bad = triangular_infeasible_table("bad_L" if bad_side == "left" else "bad_R")
    good = tiny_feasible_table("good_R" if bad_side == "left" else "good_L")
    if bad_side == "left":
        return JoinRequest(
            left=bad,
            right=good,
            join=JoinSpec(("a", "b"), ("a", "b")),
        )
    return JoinRequest(
        left=good,
        right=bad,
        join=JoinSpec(("a", "b"), ("a", "b")),
    )


def empty_match_infeasible_table() -> TableStats:
    """频数键的值在列域内、count 也不超过 N，但没有任何允许整行匹配。"""
    return TableStats(
        name="empty_match_L",
        total_rows=3,
        columns=(Column("a", ("A", "B", "C")), Column("b", ("x", "y"))),
        allowed_rows=(("A", "x"), ("A", "y"), ("B", "x")),
        marginals=(Marginal(("a", "b"), ("C", "y"), 1),),
    )


def max_profile_request() -> JoinRequest:
    """题面轮廓上限：每侧 9 行、3 列各 3 取值、6 种允许组合、无实质频数。"""
    columns = (
        Column("j1", ("a", "b", "c")),
        Column("j2", ("x", "y", "z")),
        Column("j3", ("p", "q", "r")),
    )
    rows = (
        ("a", "x", "p"),
        ("a", "y", "q"),
        ("b", "x", "r"),
        ("b", "z", "p"),
        ("c", "y", "q"),
        ("c", "z", "r"),
    )
    left = TableStats("max_L", 9, columns, rows)
    right = TableStats("max_R", 9, columns, rows)
    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(("j1", "j2", "j3"), ("j1", "j2", "j3")),
    )


def filter_interleaving_request() -> JoinRequest:
    """手工交错场景：三列联接 + 过滤列 + 显式零 + 部分 NULL + 逐列空值声明。"""
    left = TableStats(
        name="mix_L",
        total_rows=6,
        columns=(
            Column("j1", (1, 2, 3)),
            Column("j2", ("a", "b", "c")),
            Column("j3", ("p", "q")),
            Column("region", ("W", "E")),
        ),
        allowed_rows=(
            (1, "a", "p", "W"),   # L0 键 (1,a,p)
            (1, "a", None, "W"),  # L1 键第三列 NULL
            (2, "b", "q", "E"),   # L2
            (3, "c", "p", "W"),   # L3
            (1, "b", "p", "E"),   # L4
            (2, "c", None, "W"),  # L5 第三列 NULL，且 region W
        ),
        marginals=(
            Marginal(("region",), ("W",), 4),
            Marginal(("j3",), (None,), 2),
            Marginal(("j1", "j2"), (1, "a"), 2),  # L0+L1
            Marginal(("j1",), (3,), 0),          # 显式零：L3 必须重数 0
        ),
    )
    right = TableStats(
        name="mix_R",
        total_rows=6,
        columns=(
            Column("j1", (1, 2, 3)),
            Column("j2", ("a", "b", "c")),
            Column("j3", ("p", "q")),
            Column("channel", ("w", "e")),
        ),
        allowed_rows=(
            (1, "a", "p", "w"),   # R0 匹配 L0
            (1, "a", None, "w"),  # R1 NULL 第三列
            (2, "b", "q", "e"),   # R2 匹配 L2（但右过滤排除 e? 看过滤）
            (3, "c", "p", "w"),   # R3（j1=3 左显式零，不会匹配）
            (1, "b", "p", "e"),   # R4
            (2, "c", None, "w"),  # R5 NULL
        ),
        marginals=(
            Marginal(("channel",), ("w",), 4),
            Marginal(("j3",), (None,), 2),
            Marginal(("j1", "j2"), (1, "a"), 2),
            Marginal(("j1",), (3,), 0),
        ),
    )
    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(
            ("j1", "j2", "j3"),
            ("j1", "j2", "j3"),
            null_equal=(False, False, True),  # 仅第三列声明 NULL 可相等
        ),
        left_filters=(Predicate("region", "eq", "W"),),
        right_filters=(Predicate("channel", "in", ("w",)),),
    )


def random_table(rng: random.Random, name: str) -> TableStats:
    """在题面轮廓内随机生成一张表（可能随机产生不可行统计）。"""
    columns: list[Column] = []
    for j in range(3):
        size = rng.randint(1, 3)
        columns.append(Column(f"j{j + 1}", tuple(f"v{j}_{t}" for t in range(size))))
    if rng.random() < 0.85:
        fsize = rng.randint(1, 2)
        columns.append(Column("f", tuple(f"f{t}" for t in range(fsize))))

    n_cols = len(columns)
    k = rng.randint(1, 4)  # 属性测试用较小组合数，保证预言机配对很快
    seen: set[tuple[Any, ...]] = set()
    rows: list[tuple[Any, ...]] = []
    while len(rows) < k:
        row = tuple(
            None if rng.random() < 0.12 else rng.choice(col.values)
            for col in columns
        )
        if row not in seen:
            seen.add(row)
            rows.append(row)

    total = rng.randint(1, 6)
    marginals: list[Marginal] = []
    for _ in range(rng.randint(0, 4)):
        ci = rng.randrange(3)  # 单列频数主要打在联接列上
        col = columns[ci]
        key_value: Any = rng.choice(col.values) if rng.random() > 0.15 else None
        marginals.append(
            Marginal((col.name,), (key_value,), rng.randint(0, total))
        )
    for _ in range(rng.randint(0, 3)):
        i, j = rng.sample(range(min(3, n_cols)), 2)
        ci, cj = columns[i], columns[j]
        key = (
            rng.choice(ci.values) if rng.random() > 0.1 else None,
            rng.choice(cj.values) if rng.random() > 0.1 else None,
        )
        marginals.append(
            Marginal((ci.name, cj.name), key, rng.randint(0, total))
        )

    return TableStats(
        name=name,
        total_rows=total,
        columns=tuple(columns),
        allowed_rows=tuple(rows),
        marginals=tuple(marginals),
    )


def random_request(seed: int) -> JoinRequest:
    rng = random.Random(seed)
    left = random_table(rng, f"rand_L_{seed}")
    right = random_table(rng, f"rand_R_{seed}")
    flags = tuple(rng.choice([True, False]) for _ in range(3))
    left_filters: tuple[Predicate, ...] = ()
    right_filters: tuple[Predicate, ...] = ()
    if len(left.columns) == 4 and rng.random() < 0.8:
        fcol = left.columns[3]
        op = rng.choice(["eq", "in", "is_not_null"])
        if op == "eq":
            left_filters = (Predicate("f", "eq", rng.choice(fcol.values)),)
        elif op == "in":
            vals = fcol.values[: rng.randint(1, len(fcol.values))]
            left_filters = (Predicate("f", "in", vals),)
        else:
            left_filters = (Predicate("f", "is_not_null"),)
    if len(right.columns) == 4 and rng.random() < 0.8:
        fcol = right.columns[3]
        op = rng.choice(["eq", "in", "is_not_null"])
        if op == "eq":
            right_filters = (Predicate("f", "eq", rng.choice(fcol.values)),)
        elif op == "in":
            vals = fcol.values[: rng.randint(1, len(fcol.values))]
            right_filters = (Predicate("f", "in", vals),)
        else:
            right_filters = (Predicate("f", "is_not_null"),)
    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(("j1", "j2", "j3"), ("j1", "j2", "j3"), flags),
        left_filters=left_filters,
        right_filters=right_filters,
    )


def _count_key_in_rows(rows: list[dict[str, Any]], columns: tuple[str, ...],
                       key: tuple[Any, ...]) -> int:
    return sum(
        1 for row in rows
        if all(row[col] == value for col, value in zip(columns, key))
    )


def _random_filters(rng: random.Random, columns: tuple[Column, ...]):
    filters: tuple[Predicate, ...] = ()
    if len(columns) == 4 and rng.random() < 0.85:
        fcol = columns[3]
        op = rng.choice(["eq", "in", "is_not_null", "is_null"])
        if op == "eq":
            value = rng.choice(fcol.values) if fcol.values else None
            filters = (Predicate("f", "eq", value),)
        elif op == "in":
            vals = fcol.values[: rng.randint(1, len(fcol.values))]
            filters = (Predicate("f", "in", vals),)
        elif op == "is_not_null":
            filters = (Predicate("f", "is_not_null"),)
        else:
            filters = (Predicate("f", "is_null"),)
    return filters


def random_consistent_request(seed: int) -> JoinRequest:
    """生成统计必然可行的随机请求。

    先随机选一个重数向量作为“隐藏真实实例”，再从它的逐行展开中反推选定的
    单列/双列精确频数（含自然产生的显式零与 NULL 桶），因此至少隐藏实例
    满足全部统计；库与预言机仍需在全部可行实例上求极值。
    """
    rng = random.Random(10000 + seed)

    def build_side(name: str) -> TableStats:
        columns: list[Column] = []
        for j in range(3):
            size = rng.randint(1, 3)
            columns.append(Column(f"j{j + 1}", tuple(f"c{j}_{t}" for t in range(size))))
        if rng.random() < 0.9:
            columns.append(Column("f", tuple(f"ft{t}" for t in range(rng.randint(1, 2)))))
        columns_t = tuple(columns)
        n_cols = len(columns_t)

        k = rng.randint(1, 5)
        seen: set[tuple[Any, ...]] = set()
        rows: list[tuple[Any, ...]] = []
        while len(rows) < k:
            row = tuple(
                None if rng.random() < 0.15 else rng.choice(col.values)
                for col in columns_t
            )
            if row not in seen:
                seen.add(row)
                rows.append(row)
        total = rng.randint(1, 6)
        # 隐藏实例：把 total 个行球随机投到 k 个允许组合上
        hidden_vec = [0] * k
        for _ in range(total):
            hidden_vec[rng.randrange(k)] += 1
        names = tuple(c.name for c in columns_t)
        hidden_rows: list[dict[str, Any]] = []
        for pattern, mult in zip(rows, hidden_vec):
            for _ in range(mult):
                hidden_rows.append(dict(zip(names, pattern)))

        marginals: list[Marginal] = []
        # 单列频数：随机选列与键（可能是 NULL 桶），计数来自隐藏实例
        for _ in range(rng.randint(2, 5)):
            ci = rng.randrange(n_cols)
            col = columns_t[ci]
            key_value: Any = rng.choice(col.values) if rng.random() > 0.2 else None
            count = _count_key_in_rows(hidden_rows, (col.name,), (key_value,))
            marginals.append(Marginal((col.name,), (key_value,), count))
        # 双列频数：优先在三个联接列之间选，偶尔带上过滤列
        for _ in range(rng.randint(1, 4)):
            pool = list(range(min(3, n_cols)))
            if n_cols == 4 and rng.random() < 0.3:
                pool.append(3)
            i, j = rng.sample(pool, 2)
            ci, cj = columns_t[i], columns_t[j]
            key = (
                rng.choice(ci.values) if rng.random() > 0.15 else None,
                rng.choice(cj.values) if rng.random() > 0.15 else None,
            )
            count = _count_key_in_rows(
                hidden_rows, (ci.name, cj.name), key
            )
            marginals.append(Marginal((ci.name, cj.name), key, count))
        return TableStats(
            name=name, total_rows=total, columns=columns_t,
            allowed_rows=tuple(rows), marginals=tuple(marginals),
        )

    left = build_side(f"cons_L_{seed}")
    right = build_side(f"cons_R_{seed}")
    flags = tuple(rng.choice([True, False]) for _ in range(3))
    return JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(("j1", "j2", "j3"), ("j1", "j2", "j3"), flags),
        left_filters=_random_filters(rng, left.columns),
        right_filters=_random_filters(rng, right.columns),
    )
