"""README「快速上手」对应的可运行示例（全部为本地合成数据）。

运行: python3 examples/quickstart.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cardjoin import (  # noqa: E402
    Column,
    InfeasibleStatsError,
    JoinRequest,
    JoinSpec,
    Marginal,
    TableStats,
    analyze_join,
)


def main() -> None:
    # 1) 两张各 4 行的表：3 个联接列、每列至多 3 取值、2 种允许整行组合。
    cols = (
        Column("k1", ("X", "Y")),
        Column("k2", ("p", "q")),
        Column("k3", (0, 1)),
    )
    allowed = (("X", "p", 0), ("X", "q", 1))
    stats = (
        Marginal(("k1",), ("X",), 4),  # 与总行数一致的冗余边际
        Marginal(("k1",), ("Y",), 0),  # 显式零
    )
    left = TableStats("L", total_rows=4, columns=cols,
                      allowed_rows=allowed, marginals=stats)
    right = TableStats("R", total_rows=4, columns=cols,
                       allowed_rows=allowed, marginals=stats)

    request = JoinRequest(
        left=left,
        right=right,
        join=JoinSpec(("k1", "k2", "k3"), ("k1", "k2", "k3")),
    )
    result = analyze_join(request)
    print("联接行数区间:", result.min_rows, "..", result.max_rows)
    print("最小端点左样表(值, 重数):",
          [(r.values, r.multiplicity) for r in result.minimum.left_sample.rows])
    print("最大端点联接组:",
          [(g.key, g.result_count) for g in result.maximum.groups])

    # 2) 频数单看都合理（每条计数 3 <= 总行数 3），但三条边际线性矛盾。
    bad = TableStats(
        name="bad", total_rows=3,
        columns=(Column("a", ("A", "B")), Column("b", ("X", "Y")),
                 Column("c", ("u", "Z"))),
        allowed_rows=(("A", "X", "u"), ("A", "Y", "Z"), ("B", "X", "Z")),
        marginals=(
            Marginal(("a",), ("A",), 3),
            Marginal(("b",), ("X",), 3),
            Marginal(("c",), ("Z",), 3),
        ),
    )
    good = TableStats(
        name="good", total_rows=2,
        columns=(Column("a", ("A", "B")), Column("b", ("x", "y"))),
        allowed_rows=(("A", "x"), ("B", "y")),
        marginals=(
            Marginal(("a",), ("A",), 1),
            Marginal(("a",), ("B",), 1),
        ),
    )
    try:
        analyze_join(JoinRequest(bad, good, JoinSpec(("a", "b"), ("a", "b"))))
    except InfeasibleStatsError as exc:
        print("无可行实例的一侧:", exc.side)
        print("极小冲突核键:", [m.key for m in exc.report.unsat_core])


if __name__ == "__main__":
    main()
