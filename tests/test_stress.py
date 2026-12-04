"""压力/鲁棒性回归测试（默认 unittest 套件内，保持快速）。

真正的 N=14 极端对抗形状（14 个单符号码字被整线窗口封锁、紧约束下
字典序最优交织落在数千个序列之后）由 ``scripts/stress_probe.py`` 手工
探针验证并在 README 记录实测耗时；本文件只保留缩放后的快速回归：

* 缩放的“整线封锁 + cap=0”形状，验证可行性闸门不会在多档不可行 horizon
  上发生阶乘级词枚举；
* 中等规模混合窗口场景的结构不变量与最短性旁证。
"""

import time
import unittest

from interleave_scheduler import (
    Codeword,
    ErasureWindow,
    Problem,
    WindowGroup,
    solve_problem,
)
from interleave_scheduler.evaluate import evaluate_problem
from interleave_scheduler.solve import build_resources, horizon_is_feasible


class ScaledAdversarialTests(unittest.TestCase):
    def test_eight_singleton_blocked_line_is_fast_and_optimal(self):
        # 8 个单符号码字、cap=0；A 线全程被擦 -> 只能 B 线串行。
        n = 8
        cws = [Codeword(id=i + 1, symbols=1, deadline=n - 1, max_erasures=0)
               for i in range(n)]
        availability = {t: ("A", "B") for t in range(n)}
        problem = Problem(
            codewords=tuple(cws),
            availability=availability,
            windows=(ErasureWindow(line="A", start=0, end=n - 1, id="wA"),),
            groups=(WindowGroup(id="gA", windows=("wA",)),),
        )
        t0 = time.perf_counter()
        result = solve_problem(problem)
        elapsed = time.perf_counter() - t0

        self.assertTrue(result.feasible, result)
        self.assertLess(elapsed, 3.0, msg=f"耗时过长: {elapsed:.2f}s")
        sched = result.require_schedule()
        self.assertEqual(sched.word, tuple(range(1, n + 1)))
        self.assertEqual(sched.last_slot, n - 1)
        self.assertTrue(all(p.line == "B" for p in sched.placements))
        # M=n-2 时只有 n-1 个干净 B 资源，可行性闸门必须判否。
        ok, _ = horizon_is_feasible(
            problem, build_resources(problem, n - 2)
        )
        self.assertFalse(ok)

    def test_mixed_ten_symbols_invariants_and_minimality(self):
        cws = [Codeword(id=i, symbols=2, deadline=5, max_erasures=2)
               for i in range(1, 6)]  # 5*2 = 10
        availability = {t: ("A", "B") for t in range(6)}
        windows = [
            ErasureWindow(line="A", start=1, end=2, id="wA1"),
            ErasureWindow(line="B", start=3, end=4, id="wB1"),
        ]
        groups = [
            WindowGroup(id="g1", windows=("wA1",)),
            WindowGroup(id="g2", windows=("wB1",)),
        ]
        problem = Problem(
            codewords=tuple(cws),
            availability=availability,
            windows=tuple(windows),
            groups=tuple(groups),
        )
        t0 = time.perf_counter()
        result = solve_problem(problem)
        elapsed = time.perf_counter() - t0
        self.assertTrue(result.feasible, result)
        self.assertLess(elapsed, 3.0, msg=f"耗时过长: {elapsed:.2f}s")

        sched = result.require_schedule()
        self.assertEqual(len(sched.placements), 10)
        resources_used = [(p.slot, p.line) for p in sched.placements]
        self.assertEqual(len(set(resources_used)), 10)  # 资源不冲突
        for cw in cws:  # 码字内顺序 + 截止时隙
            slots = [p.slot for p in sched.placements_of(cw.id)]
            self.assertEqual(slots, sorted(slots))
            self.assertTrue(all(t <= cw.deadline for t in slots))
        self.assertEqual(evaluate_problem(problem, sched), result.report)
        self.assertTrue(result.report.all_recoverable)

        m = sched.last_slot
        prev_slots = [t for t in problem.availability if t < m]
        if prev_slots:
            m_prev = max(prev_slots)
            ok, _ = horizon_is_feasible(
                problem, build_resources(problem, m_prev)
            )
            self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
