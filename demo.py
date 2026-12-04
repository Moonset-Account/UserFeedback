"""端到端演示：最小 II 搜索 + 多迭代回放。"""

from modulo_scheduler import (
    Dependence,
    Operation,
    Problem,
    Reservation as R,
    build_playback,
    lower_bounds,
    solve,
)


def main() -> None:
    problem = Problem(
        operations=(
            Operation("A", latency=1, reservations=(R("FU0", 0),)),
            Operation("B", latency=1, reservations=(R("FU0", 1),)),
        ),
        dependences=(
            Dependence("A", "B", distance=0),       # 同迭代依赖
            Dependence("B", "A", distance=1),       # 循环首尾反馈
        ),
        window=4,
        min_ii=1,
        max_ii=4,
    )

    print("下界信息:", lower_bounds(problem))
    result = solve(problem)
    print("可行:", result.feasible, "| 最小 II =", result.ii)
    print("起始拍:", result.start_times)
    print("注: 下界 II=2 时数据约束与模数槽约束联合无解，回溯排除后落到 II=3")

    report = build_playback(problem, result.ii, result.start_times, iterations=5)
    print("回放代数:", report.iterations, "| 校验通过:", report.valid)
    print("FU0 时间线 (拍 -> 占用者):")
    for t, users in sorted(report.resource_timeline["FU0"].items()):
        print(f"  t={t:2d}: {users}")


if __name__ == "__main__":
    main()
