"""端到端冒烟演示：可行方案与无解证据各一例。运行：python3 demo.py"""

from viewupdater import (
    BaseTable,
    DeleteRequest,
    DeletableRow,
    JoinCondition,
    ProjectionColumn,
    plan_view_deletion,
    render_plan,
)


def main() -> None:
    r = BaseTable("R", [{"k1": 1, "a": 1}, {"k1": 2, "a": 2}], ("k1",))
    s = BaseTable(
        "S",
        [
            {"k2": 10, "b": 1},
            {"k2": 11, "b": 1},
            {"k2": 12, "b": 2},
        ],
        ("k2",),
    )
    joins = [JoinCondition("R", "a", "S", "b")]
    projections = [
        ProjectionColumn("R", "a", "a"),
        ProjectionColumn("S", "b", "b"),
    ]

    print("===== 可行 =====")
    plan = plan_view_deletion(
        [r, s],
        joins,
        projections,
        [DeleteRequest((1, 1), 2)],
        [
            DeletableRow("R", (1,), 5),
            DeletableRow("S", (10,), 1),
            DeletableRow("S", (11,), 1),
            DeletableRow("S", (12,), 3),
        ],
    )
    print(render_plan(plan))

    print()
    print("===== 无解 =====")
    bad = plan_view_deletion(
        [r, s],
        joins,
        projections,
        [DeleteRequest((2, 2), 1)],
        [DeletableRow("R", (1,), 1)],
    )
    print(render_plan(bad))


if __name__ == "__main__":
    main()
