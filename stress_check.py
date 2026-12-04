"""最大规模压力与边界实测（不进单测套件，单独运行）。"""

import time

from modulo_scheduler import (
    Dependence,
    Operation,
    Problem,
    Reservation as R,
    build_playback,
    solve,
    verify_schedule,
)


def stress_feasible() -> None:
    # 8 操作、4 个单元、跨周期尾偏移、循环携带依赖
    ops = []
    for i in range(8):
        unit = f"FU{i % 4}"
        ops.append(
            Operation(
                f"O{i}",
                latency=1 + i % 3,
                reservations=(R(unit, 0), R(unit, 2 + i % 3)),
            )
        )
    deps = [
        Dependence("O0", "O1", distance=0),
        Dependence("O3", "O0", distance=1),
        Dependence("O7", "O7", distance=1, latency=2),
    ]
    problem = Problem(
        operations=tuple(ops),
        dependences=tuple(deps),
        window=12,
        min_ii=1,
        max_ii=12,
    )
    t0 = time.perf_counter()
    result = solve(problem)
    elapsed = time.perf_counter() - t0
    assert result.feasible, result.reason
    assert verify_schedule(problem, result.ii, result.start_times) == []
    report = build_playback(problem, result.ii, result.start_times)
    assert report.valid, report.violations
    print(f"[feasible ] 8 ops, II={result.ii}, 耗时 {elapsed*1000:.1f} ms, "
          f"回放 {len(report.iterations)} 代 / {len(report.steps)} 事件")


def stress_infeasible_tight_window() -> None:
    # 8 操作抢单容量单元，窗口只有 2，II 给足也排不下 -> 回溯必须终止
    ops = tuple(
        Operation(f"O{i}", latency=1, reservations=(R("ONLY", 0),))
        for i in range(8)
    )
    problem = Problem(
        operations=ops,
        dependences=(),
        window=2,
        min_ii=8,
        max_ii=10,
    )
    t0 = time.perf_counter()
    result = solve(problem)
    elapsed = time.perf_counter() - t0
    assert not result.feasible
    print(f"[infeasible] 窗口受限无解，耗时 {elapsed*1000:.1f} ms, 结论: {result.reason}")


def stress_large_window_search() -> None:
    # 8 操作、窗口 16，验证搜索空间放大后仍可接受
    ops = tuple(
        Operation(
            f"O{i}",
            latency=1,
            reservations=(R(f"FU{i % 3}", i % 5),),
        )
        for i in range(8)
    )
    problem = Problem(
        operations=ops,
        dependences=(Dependence("O0", "O1", distance=1, latency=3),),
        window=16,
        min_ii=1,
        max_ii=16,
    )
    t0 = time.perf_counter()
    result = solve(problem)
    elapsed = time.perf_counter() - t0
    assert result.feasible, result.reason
    assert verify_schedule(problem, result.ii, result.start_times) == []
    print(f"[large win] 8 ops window=16, II={result.ii}, 耗时 {elapsed*1000:.1f} ms")


if __name__ == "__main__":
    stress_feasible()
    stress_infeasible_tight_window()
    stress_large_window_search()
    print("全部压力实测通过")
