#!/usr/bin/env python3
"""题面规定场景的可运行演示：

“只有两份相同的左表行才能区分的一组查询”。

构造两棵小查询树：

* q1（袋语义保留全部重数）= ``SELECT L.a, R.b FROM L JOIN R ON L.k = R.k``
* q2（在连接投影后去重）  = ``SELECT DISTINCT L.a, R.b FROM L JOIN R ...``

输入域中：

* 左表 L 只有一个候选元组 ``(k=1, u=NULL, a='x')``，重数上限 2，
  且带唯一约束 ``UNIQUE(k, u)``、``u`` 可空 —— 按题面规则，键含 NULL
  的两行相同记录允许共存；
* 右表 R 只有一个候选 ``(k=1, b='y')``，重数上限 1。

当 L 只有 1 份时两侧输出都是 ``('x','y')×1``，完全一致；只有当 L 取
2 份（两份相同左表行）且 R 取 1 份时，q1 输出 ``('x','y')×2``，
q2 去重后仍为 ``×1``，这是按 ``(总行数, 向量字典序)`` 选出的最小反例。

运行：``python3 examples/duplicate_left_case.py``（无需第三方依赖）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bagquery import (  # noqa: E402
    Distinct,
    EquiJoin,
    Project,
    QueryDomain,
    Scan,
    TableSpec,
    check_equivalence,
    evaluate,
)


def build_domain() -> QueryDomain:
    left = TableSpec(
        name="L",
        columns=("k", "u", "a"),
        candidates=((1, None, "x"),),
        caps=(2,),
        nullable=frozenset({"u"}),
        unique_keys=(("k", "u"),),
    )
    right = TableSpec(
        name="R",
        columns=("k", "b"),
        candidates=((1, "y"),),
        caps=(1,),
    )
    return QueryDomain((left, right))


def build_queries():
    joined = EquiJoin(
        left=Scan("L"),
        right=Scan("R"),
        on=((0, 0),),  # L.k (列0) = R.k (列0)
    )
    # 连接输出模式为 [L.k, L.u, L.a, R.k, R.b]，故 L.a=下标2，R.b=下标4。
    bag_query = Project(child=joined, columns=(2, 4))
    distinct_query = Distinct(child=Project(child=joined, columns=(2, 4)))
    return bag_query, distinct_query


def main() -> int:
    domain = build_domain()
    q_bag, q_distinct = build_queries()

    print("== 逐向量核对（证明仅两份相同左表行可区分） ==")
    for vector in domain.iter_vectors():
        instance = domain.build_instance(vector)
        problems = domain.constraint_problems_for_vector(vector)
        out1 = evaluate(q_bag, instance)
        out2 = evaluate(q_distinct, instance)
        status = "约束排除" if problems else (
            "一致" if out1.bag == out2.bag else "差异"
        )
        print(
            f"  vector={vector!s:>8} total={sum(vector)} "
            f"q1={dict(out1.bag.as_dict())} q2={dict(out2.bag.as_dict())} "
            f"-> {status}"
            + (f" problems={problems}" if problems else "")
        )

    report = check_equivalence(domain, q_bag, q_distinct)
    print()
    print(report.describe())
    return 0 if report.equivalent else 1


if __name__ == "__main__":
    raise SystemExit(main())
