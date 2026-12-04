"""用独立的全枚举暴力求解器交叉验证精确求解器的最优性与并列打破。

暴力枚举覆盖模型的完整空间：所有交织序列 × 所有资源下标递增组合，
直接用 :func:`evaluate_problem` 判可行，再按完整并列键取最小。
N 很小（<=6），枚举量可控；随机数据使用固定种子，保证可复现。
"""

import random
import unittest
from itertools import combinations

from interleave_scheduler import (
    Codeword,
    ErasureWindow,
    Placement,
    Problem,
    Schedule,
    WindowGroup,
)
from interleave_scheduler.evaluate import evaluate_problem
from interleave_scheduler.solve import iter_lex_words, schedule_tie_key, solve_problem


def brute_force_best(problem: Problem):
    """独立暴力：返回全局最优并列键（不可行返回 None）。"""

    resources = build_resources_from(problem)
    ids = problem.codeword_ids
    counts = [c.symbols for c in problem.codewords]
    deadlines = {c.id: c.deadline for c in problem.codewords}
    n = sum(counts)
    best_key = None

    for word in iter_lex_words(ids, counts):
        for combo in combinations(range(len(resources)), n):
            placements = []
            seen: dict[int, int] = {}
            valid = True
            for cid, r in zip(word, combo):
                slot, line = resources[r]
                if slot > deadlines[cid]:
                    valid = False
                    break
                idx = seen.get(cid, 0)
                seen[cid] = idx + 1
                placements.append(Placement(cid, idx, slot, line))
            if not valid:
                continue
            schedule = Schedule(tuple(placements))
            report = evaluate_problem(problem, schedule)
            if not report.all_recoverable:
                continue
            key = schedule_tie_key(schedule)
            if best_key is None or key < best_key:
                best_key = key
    return best_key


def build_resources_from(problem: Problem):
    resources: set[tuple[int, str]] = set()
    for slot, lines in problem.availability.items():
        for line in lines:
            resources.add((slot, line))
    return tuple(sorted(resources, key=lambda r: (r[0], r[1])))


def random_problem(rng: random.Random) -> Problem:
    # 总符号数控制在 2..6，保证暴力枚举可行；码字数量不超过符号总数。
    total = rng.randint(2, 6)
    n_codewords = rng.randint(1, min(4, total))
    cuts = (
        sorted(rng.sample(range(1, total), n_codewords - 1))
        if n_codewords > 1
        else []
    )
    sizes = []
    prev = 0
    for cut in cuts + [total]:
        sizes.append(cut - prev)
        prev = cut

    horizon = rng.randint(1, 3)  # 时隙 0..horizon
    availability = {}
    used_lines: set[str] = set()
    for t in range(horizon + 1):
        line_count = rng.randint(1, 2)
        lines = rng.sample(["A", "B"], line_count)
        availability[t] = tuple(lines)
        used_lines.update(lines)
    line_pool = sorted(used_lines)

    codewords = [
        Codeword(
            id=i + 1,
            symbols=sizes[i],
            deadline=rng.randint(0, horizon),
            max_erasures=rng.randint(0, 2),
        )
        for i in range(n_codewords)
    ]

    windows = []
    n_windows = rng.randint(0, 4)
    for wi in range(n_windows):
        line = rng.choice(line_pool)
        start = rng.randint(0, horizon)
        end = rng.randint(start, horizon)
        windows.append(ErasureWindow(line=line, start=start, end=end, id=f"w{wi}"))

    groups = []
    if windows and rng.random() < 0.85:
        n_groups = rng.randint(1, min(3, len(windows) + 1))
        for gi in range(n_groups):
            members = rng.sample(windows, rng.randint(1, len(windows)))
            groups.append(WindowGroup(id=f"g{gi}", windows=tuple(w.id for w in members)))
    # 偶尔加入重合窗口组（同一线路上区间交叠）。
    if len(windows) >= 2 and rng.random() < 0.4:
        overlapping = [
            ErasureWindow(line=line_pool[0], start=0, end=horizon, id="wo1"),
            ErasureWindow(line=line_pool[0], start=max(0, horizon - 1), end=horizon, id="wo2"),
        ]
        windows.extend(overlapping)
        groups.append(WindowGroup(id="goverlap", windows=("wo1", "wo2")))

    return Problem(
        codewords=tuple(codewords),
        availability=availability,
        windows=tuple(windows),
        groups=tuple(groups),
    )


class OptimalityPropertyTests(unittest.TestCase):
    def test_solver_matches_independent_brute_force_on_seeded_cases(self):
        rng = random.Random(20261205)
        cases = [random_problem(rng) for _ in range(24)]
        for case_index, problem in enumerate(cases):
            with self.subTest(case=case_index):
                result = solve_problem(problem)
                brute_key = brute_force_best(problem)

                self.assertEqual(
                    result.feasible,
                    brute_key is not None,
                    msg=f"case {case_index} feasibility mismatch",
                )
                if result.feasible:
                    self.assertIsNotNone(result.schedule)
                    solver_key = schedule_tie_key(result.schedule)
                    self.assertEqual(
                        solver_key,
                        brute_key,
                        msg=(
                            f"case {case_index} 最优键不一致\n"
                            f"solver={solver_key}\nbrute ={brute_key}\n"
                            f"problem={problem!r}"
                        ),
                    )
                    # 报告必须与日程独立评估一致且全部可恢复。
                    self.assertTrue(result.report.all_recoverable)
                    self.assertEqual(
                        result.report,
                        evaluate_problem(problem, result.schedule),
                    )

    def test_known_tiny_case_brute_agrees_on_tie_break(self):
        # 两个单符号码字、两条线路、无时隙窗口：最优 M=0，
        # 字典序最优交织为 (1,2)，资源取 (0,A),(0,B)。
        problem = Problem(
            codewords=(
                Codeword(id=1, symbols=1, deadline=0, max_erasures=0),
                Codeword(id=2, symbols=1, deadline=0, max_erasures=0),
            ),
            availability={0: ("A", "B")},
        )
        result = solve_problem(problem)
        self.assertTrue(result.feasible)
        self.assertEqual(result.schedule.word, (1, 2))
        self.assertEqual(
            [(p.slot, p.line) for p in result.schedule.placements],
            [(0, "A"), (0, "B")],
        )
        self.assertEqual(brute_force_best(problem), schedule_tie_key(result.schedule))


if __name__ == "__main__":
    unittest.main()
