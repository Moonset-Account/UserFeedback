"""N=14 对抗形状的手工压力探针（不属于 tests/test_*.py，不参与 unittest 发现）。

运行：python3 scripts/stress_probe.py
用于记录记忆化可行性判定 + 字典序求解在题面上限规模、极端窗口形状下的
实际耗时与结果。所有数据均为本地合成。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from interleave_scheduler import (  # noqa: E402
    Codeword,
    ErasureWindow,
    Problem,
    WindowGroup,
    solve_problem,
)
from interleave_scheduler.solve import build_resources, horizon_is_feasible  # noqa: E402


def probe_blocked_singleton() -> None:
    cws = [Codeword(id=i + 1, symbols=1, deadline=13, max_erasures=0)
           for i in range(14)]
    availability = {t: ("A", "B") for t in range(14)}
    problem = Problem(
        codewords=tuple(cws),
        availability=availability,
        windows=(ErasureWindow(line="A", start=0, end=13, id="wA"),),
        groups=(WindowGroup(id="gA", windows=("wA",)),),
    )
    print("== 形状1: 14 单符号码字, A 线全程擦除, cap=0 ==")
    for m in range(6, 14):
        res = build_resources(problem, m)
        t0 = time.perf_counter()
        ok, states = horizon_is_feasible(problem, res)
        dt = time.perf_counter() - t0
        print(f"  M={m:2d} resources={len(res):2d} feasible={ok!s:5} "
              f"states={states:7d} time={dt:6.3f}s")
    t0 = time.perf_counter()
    result = solve_problem(problem)
    dt = time.perf_counter() - t0
    sched = result.require_schedule()
    print(f"  solve: feasible={result.feasible} last_slot={sched.last_slot} "
          f"word={sched.word} time={dt:.3f}s")


def probe_mixed() -> None:
    cws = [Codeword(id=i, symbols=2, deadline=8, max_erasures=1)
           for i in range(1, 8)]
    availability = {t: ("A", "B") for t in range(9)}
    windows = [
        ErasureWindow(line="A", start=1, end=3, id="wA1"),
        ErasureWindow(line="B", start=2, end=4, id="wB1"),
        ErasureWindow(line="A", start=5, end=7, id="wA2"),
    ]
    groups = [
        WindowGroup(id="g1", windows=("wA1", "wB1")),
        WindowGroup(id="g2", windows=("wA2",)),
    ]
    problem = Problem(
        codewords=tuple(cws),
        availability=availability,
        windows=tuple(windows),
        groups=tuple(groups),
    )
    print("== 形状2: 7 码字 x 2 符号, 两组交错窗口, cap=1 ==")
    for m in range(6, 9):
        res = build_resources(problem, m)
        t0 = time.perf_counter()
        ok, states = horizon_is_feasible(problem, res)
        dt = time.perf_counter() - t0
        print(f"  M={m:2d} resources={len(res):2d} feasible={ok!s:5} "
              f"states={states:7d} time={dt:6.3f}s")
    t0 = time.perf_counter()
    result = solve_problem(problem)
    dt = time.perf_counter() - t0
    sched = result.require_schedule()
    print(f"  solve: feasible={result.feasible} last_slot={sched.last_slot} "
          f"word={sched.word} time={dt:.3f}s states={result.states_explored}")
    print("  placements:",
          [(p.codeword_id, p.symbol_index, p.slot, p.line) for p in sched.placements])


if __name__ == "__main__":
    probe_blocked_singleton()
    probe_mixed()
