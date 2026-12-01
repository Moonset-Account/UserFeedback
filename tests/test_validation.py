"""输入校验与随机化性质测试。"""

import random
import unittest

import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests 目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 工作区根

from numa_relayout import relayout
from numa_relayout.model import Container, Core
from numa_relayout.verifier import verify_plan
from tests.helpers import make_config


class InputValidationTests(unittest.TestCase):
    def test_non_sibling_thread_pair_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Core(core_id=0, thread_a=0, thread_b=2)  # 不是 (0,1)

    def test_duplicate_threads_rejected(self) -> None:
        from numa_relayout.model import NodeConfig

        with self.assertRaises(ValueError):
            NodeConfig(
                cores=[
                    Core(0, 0, 1),
                    Core(1, 1, 2),  # 线程 1 重复
                ],
                containers=[],
            )

    def test_duplicate_core_id_rejected(self) -> None:
        from numa_relayout.model import NodeConfig

        with self.assertRaises(ValueError):
            NodeConfig(
                cores=[Core(0, 0, 1), Core(0, 2, 3)],
                containers=[],
            )

    def test_unknown_isolated_core_rejected(self) -> None:
        with self.assertRaises(ValueError):
            make_config(
                core_reservations={0: None},
                containers=[Container("c1", "uA", 0, max_pause_steps=3)],
                isolated=[9],
            )

    def test_two_containers_on_same_core_rejected(self) -> None:
        with self.assertRaises(ValueError):
            make_config(
                core_reservations={0: None},
                containers=[
                    Container("c1", "uA", 0, max_pause_steps=3),
                    Container("c2", "uA", 0, max_pause_steps=3),
                ],
            )

    def test_initial_binding_on_foreign_reservation_rejected(self) -> None:
        with self.assertRaises(ValueError):
            make_config(
                core_reservations={0: "uB"},
                containers=[Container("c1", "uA", 0, max_pause_steps=3)],
            )

    def test_negative_pause_budget_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Container("c1", "uA", 0, max_pause_steps=-1)


class RandomizedPropertyTests(unittest.TestCase):
    """对大量随机合成节点断言：规划结果永远通过独立校验器。"""

    def test_random_nodes_always_verifiable(self) -> None:
        rng = random.Random(20261202)
        for trial in range(200):
            n_cores = rng.randint(1, 8)
            units = ["uA", "uB", "uC"]
            reservations = {
                c: (None if rng.random() < 0.4 else rng.choice(units))
                for c in range(n_cores)
            }
            n_containers = rng.randint(0, n_cores)
            occupied = rng.sample(range(n_cores), n_containers)
            containers = []
            for i, core_id in enumerate(occupied):
                res = reservations[core_id]
                unit = res if res is not None else rng.choice(units)
                containers.append(
                    Container(
                        container_id=f"c{i}",
                        unit=unit,
                        bound_core=core_id,
                        max_pause_steps=rng.choice([0, 1, 2, 3, 8, 16]),
                    )
                )
            n_iso = rng.randint(0, n_cores)
            isolated = frozenset(rng.sample(range(n_cores), n_iso))
            config = make_config(reservations, containers, isolated)

            plan = relayout(config)
            violations = verify_plan(config, plan)
            self.assertEqual(
                tuple(violations),
                (),
                msg=(
                    f"trial {trial} 出现违例: "
                    + "; ".join(f"[{v.code}] {v.message}" for v in violations)
                ),
            )
            # 每个产生步骤的容器都恰好搬迁一次（三步）。
            moved = {}
            for step in plan.steps:
                moved.setdefault(step.container_id, 0)
                moved[step.container_id] += 1
            for cid, count in moved.items():
                self.assertEqual(count, 3, f"trial {trial}: {cid} 步骤数异常")
            # 终态：可安置容器不得落在隔离核上；未安置者必须被显式列出。
            unplaceable = {u.container_id for u in plan.unplaceable}
            for cid, core_id in plan.final_bindings.items():
                if core_id in isolated:
                    self.assertIn(cid, unplaceable)
            # 所有被驱逐容器要么已搬走，要么在 unplaceable 中。
            displaced = {
                c.container_id
                for c in containers
                if c.bound_core in isolated
            }
            self.assertTrue(
                displaced.issubset(set(moved) | unplaceable)
            )


if __name__ == "__main__":
    unittest.main()
