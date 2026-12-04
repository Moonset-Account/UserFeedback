"""独立穷举交叉校验：用与规划器不同的“产生式子集枚举”实现求最小轮换，

再与 ``ringplanner.plan`` 的结果比对。搜索代码写在测试内（独立实现），
符号执行/契约核对复用包内已被其他测试覆盖的原语。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ringplanner import plan, random_circuit_spec, sharing_spec, group_sum_spec  # noqa: E402
from ringplanner.symbolic import check_symbolic_contract, run_symbolic  # noqa: E402


def independent_min_rotation(spec):
    """枚举所有产生式子集；拒绝同目标重复选择；自行做 DFS 拓扑排序。

    返回最小轮换数；无合法计划返回 None。
    """
    prods = spec.productions
    n = len(prods)
    best = None

    def topo_order(chosen):
        by_target = {p.target: p for p in chosen}
        if len(by_target) != len(chosen):
            return None  # 同一目标选了多个实现
        # 依赖闭包
        for p in chosen:
            for r in p.refs:
                if r != spec.input_name and r not in by_target:
                    return None
        # DFS 拓扑
        color = {p.pid: 0 for p in chosen}  # 0 未访 1 访问中 2 完成
        order: list = []
        pid_map = {p.pid: p for p in chosen}

        def visit(p):
            if color[p.pid] == 1:
                return False  # 环
            if color[p.pid] == 2:
                return True
            color[p.pid] = 1
            for r in p.refs:
                dep = by_target.get(r)
                if dep is not None and dep.pid != p.pid:
                    if not visit(dep):
                        return False
            color[p.pid] = 2
            order.append(p.pid)
            return True

        for p in chosen:
            if not visit(p):
                return None
        return tuple(pid_map[pid] for pid in order)

    for bits in range(1 << n):
        chosen = [prods[i] for i in range(n) if (bits >> i) & 1]
        order = topo_order(chosen)
        if order is None:
            continue
        env = run_symbolic(spec, order)
        report = check_symbolic_contract(spec, env)
        if not report.ok:
            continue
        cost = sum(p.rotation_count for p in order)
        if best is None or cost < best:
            best = cost
    return best


class TestOptimalityCrossCheck(unittest.TestCase):
    def test_hand_scenarios_match_independent_search(self):
        for spec, expected in ((group_sum_spec(), 4), (sharing_spec(), 2)):
            with self.subTest(spec=spec.name):
                ours = plan(spec).best.cost_rotations
                independent = independent_min_rotation(spec)
                self.assertEqual(ours, expected)
                self.assertEqual(independent, expected)

    def test_random_small_specs_match_independent_search(self):
        for seed in range(18):
            spec = random_circuit_spec(700 + seed, max_productions=9)
            with self.subTest(seed=seed, m=len(spec.productions)):
                result = plan(spec)
                independent = independent_min_rotation(spec)
                if independent is None:
                    self.assertFalse(result.ok)
                else:
                    self.assertTrue(result.ok, result.reason)
                    self.assertEqual(
                        result.best.cost_rotations, independent,
                        msg=f"seed={seed}: planner={result.best.cost_rotations} "
                            f"independent={independent}",
                    )

    def test_empty_candidate_identity_contract(self):
        from ringplanner.model import spec_from_dict

        # 三个槽全部作为公开输出（契约覆盖所有槽，没有“其余槽”），
        # 根恒等向量本身即满足，空计划代价 0。
        full = spec_from_dict({
            "name": "id-full", "n_slots": 3, "input": "ct",
            "rotation_keys": [], "productions": [],
            "outputs": [
                {"target": "ct", "slot": 0, "coefficients": [1, 0, 0]},
                {"target": "ct", "slot": 1, "coefficients": [0, 1, 0]},
                {"target": "ct", "slot": 2, "coefficients": [0, 0, 1]},
            ],
        })
        result = plan(full)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.best.cost_rotations, 0)
        self.assertEqual(independent_min_rotation(full), 0)

        # 只公开槽 1 时，根向量的槽 0/2 符号非零，违反“其余槽必须为零”，
        # 且没有任何候选产生式 => 两个独立搜索都应判定无合法计划。
        sparse = spec_from_dict({
            "name": "id-sparse", "n_slots": 3, "input": "ct",
            "rotation_keys": [], "productions": [],
            "outputs": [{"target": "ct", "slot": 1,
                          "coefficients": [0, 1, 0]}],
        })
        self.assertFalse(plan(sparse).ok)
        self.assertIsNone(independent_min_rotation(sparse))


if __name__ == "__main__":
    unittest.main(verbosity=2)
