"""手工构造的场景测试：正常路径、边界条件与交错（多线程/多页组）情况。

每个“可达”用例都同时用独立模拟器逐步验收：
- 每个快照的实际权限 ∈ 新旧权限并集；
- 持续可读对在每个快照都可读；
- 钉住页组从不换键；
- 终态逐格等于目标矩阵。
"""

import unittest

from mpk import plan_transition, simulate, prepare, SafetyViolation, InvalidSpec
from mpk.model import PERM_MASK, READABLE_MASK, NUM_KEYS


def full_regs(threads, mapping=None):
    """mapping: {thread: {key: perm}}，自动补齐未列出的键为 N。"""
    mapping = mapping or {}
    out = {}
    for t in threads:
        row = dict(mapping.get(t, {}))
        for k in range(NUM_KEYS):
            row.setdefault(k, "N")
        out[t] = row
    return out


def assert_safe_snapshots(test_case, spec, result, prep):
    """对模拟器产出的每个快照做独立安全断言。"""
    sim = simulate(prep, result["operations"])
    test_case.assertTrue(sim["target_ok"])
    test_case.assertEqual(sim["n_swaps"], result["swap_count"])
    for snap in sim["steps"]:
        for t in prep.threads:
            for g in prep.groups:
                p = snap["effective"][f"{t}|{g}"]
                mask = PERM_MASK[p]
                test_case.assertNotEqual(
                    mask & prep.allowed_mask[(t, g)], 0,
                    f"快照 {snap['step']} 权限 {p} 超出并集",
                )
        for t, g in prep.require_read:
            p = snap["effective"][f"{t}|{g}"]
            test_case.assertIn(
                PERM_MASK[p] & READABLE_MASK, (2, 4, 6),
                f"快照 {snap['step']} 持续可读被破坏：{p}",
            )
    # 钉住页组绝不出现在 swap_key 操作里
    swapped = {
        op["group"] for op in result["operations"] if op["op"] == "swap_key"
    }
    test_case.assertTrue(swapped.isdisjoint(prep.pinned))
    return sim


class TestRegisterOnly(unittest.TestCase):
    def test_zero_swap_register_tightening(self):
        """W -> R：只需收紧寄存器，0 次换键，过程中权限只在 {W,R} 内。"""
        spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": full_regs(["t0"], {"t0": {0: "W"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "R"}}},
        }
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        self.assertEqual(res["swap_count"], 0)
        sim = assert_safe_snapshots(self, spec, res, prep)
        perms = [s["effective"]["t0|g0"] for s in sim["steps"]]
        self.assertEqual(set(perms), {"W", "R"})  # 绝不出现 N

    def test_noop_when_already_at_target(self):
        spec = {
            "groups": ["g0", "g1"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 1},
                "registers": full_regs(["t0"], {"t0": {0: "R", 1: "N"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "R", "g1": "N"}}},
        }
        res = plan_transition(spec)
        self.assertEqual(res["status"], "reachable")
        self.assertEqual(res["swap_count"], 0)
        self.assertEqual(res["register_writes"], 0)


class TestSharedKeySplit(unittest.TestCase):
    def test_split_shared_key_one_swap(self):
        """两个页组共享一键、目标列不同：拆键，最少 1 次换键。"""
        spec = {
            "groups": ["g0", "g1"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 0},
                "registers": full_regs(["t0"], {"t0": {0: "R"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "W", "g1": "N"}}},
        }
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        self.assertEqual(res["swap_count"], 1)
        sim = assert_safe_snapshots(self, spec, res, prep)
        # 换键那一步 g0 仍必须可读（W 或 R）
        for snap in sim["steps"]:
            self.assertIn(snap["effective"]["t0|g0"], ("R", "W"))


class TestFourKeyDeadlock(unittest.TestCase):
    def _deadlock_spec(self, n, with_spare):
        """满键死锁构造（原理：各组允许集向量两两无法安全共键）。

        每个页组 g_i 配专属线程 t_i：t_i 对 g_i 恒为 R、对其余组恒为 N。
        于是 g_i 与 g_j 共键时，线程 t_i 面对 {R} 与 {N} 的交集为空，
        任何合并分配都不可栖息。
        - n=4：4 键全占，无空闲键周转 => 终态可表示但无法安全过渡；
        - n=3：空出键 3 作为周转 => 可达。
        显式目标分配要求各页组循环换一个键。
        """
        groups = [f"g{i}" for i in range(n)]
        threads = [f"t{i}" for i in range(n)]
        alloc = {f"g{i}": i for i in range(n)}
        regs = {
            t: {k: ("R" if k == i else "N") for k in range(NUM_KEYS)}
            for i, t in enumerate(threads)
        }
        # 目标与初始同形（对角 R、其余 N），只是要求轮换挂键
        matrix = {
            t: {g: ("R" if j == i else "N") for j, g in enumerate(groups)}
            for i, t in enumerate(threads)
        }
        target_alloc = {
            f"g{i}": (i + 1) % n for i in range(n)
        }
        return {
            "groups": groups,
            "threads": threads,
            "current": {
                "allocation": alloc,
                "registers": regs,
            },
            "new_policy": {"matrix": matrix, "allocation": target_alloc},
        }

    def test_no_spare_four_keys_deadlocks(self):
        """4 页组占满 4 键且无法安全共键 -> 可表示但无法安全过渡。"""
        spec = self._deadlock_spec(4, with_spare=False)
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unreachable")
        self.assertIsNone(res["swap_count"])
        # 终态本身是可表示的（4 种不同权限列 ≤ 4 个键）
        prep = prepare(spec)
        columns = {
            tuple(prep.target_matrix[(t, g)] for t in prep.threads)
            for g in prep.groups
        }
        self.assertEqual(len(columns), 4)
        self.assertLessEqual(len(columns), NUM_KEYS)

    def test_with_spare_key_same_pattern_reachable(self):
        """同样的不共键模式但留一个空闲键 -> 可达（经空闲键周转）。"""
        spec = self._deadlock_spec(3, with_spare=True)
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        # 3 个组最终都要离开原键，BFS 给出的最小换键次数（先并后拆为 4）
        self.assertEqual(res["swap_count"], 4)
        assert_safe_snapshots(self, spec, res, prep)


class TestContinuousRead(unittest.TestCase):
    def test_cr_terminal_unreadable_is_unreachable(self):
        spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": full_regs(["t0"], {"t0": {0: "R"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "N"}}},
            "require_read": {"pairs": [("t0", "g0")]},
        }
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unreachable")

    def test_cr_initial_unreadable_is_unreachable(self):
        spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": full_regs(["t0"], {"t0": {0: "N"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "R"}}},
            "require_read": {"pairs": [("t0", "g0")]},
        }
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unreachable")

    def test_cr_held_through_swap(self):
        """拆键过程中两个持续可读页组每一步都保持可读。"""
        spec = {
            "groups": ["g0", "g1"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 0},
                "registers": full_regs(["t0"], {"t0": {0: "R"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "W", "g1": "R"}}},
            "require_read": {"threads": ["t0"], "groups": ["g0", "g1"]},
        }
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        sim = assert_safe_snapshots(self, spec, res, prep)
        for snap in sim["steps"]:
            self.assertIn(snap["effective"]["t0|g0"], ("R", "W"))
            self.assertEqual(snap["effective"]["t0|g1"], "R")


class TestPinnedGroups(unittest.TestCase):
    def _split_spec(self):
        return {
            "groups": ["g0", "g1"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 0},
                "registers": full_regs(["t0"], {"t0": {0: "R"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "W", "g1": "N"}}},
        }

    def test_pinning_one_group_other_moves(self):
        spec = self._split_spec()
        spec["pinned_groups"] = ["g0"]
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        self.assertEqual(res["swap_count"], 1)
        assert_safe_snapshots(self, spec, res, prep)
        swapped = [op for op in res["operations"] if op["op"] == "swap_key"]
        self.assertEqual([op["group"] for op in swapped], ["g1"])

    def test_pinning_both_makes_split_impossible(self):
        spec = self._split_spec()
        spec["pinned_groups"] = ["g0", "g1"]
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unreachable")

    def test_explicit_target_moving_pinned_rejected(self):
        spec = self._split_spec()
        spec["pinned_groups"] = ["g0"]
        spec["new_policy"]["allocation"] = {"g0": 1, "g1": 0}
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unreachable")
        self.assertIn("钉住", res["reason"])


class TestRepresentability(unittest.TestCase):
    def test_five_distinct_columns_unrepresentable(self):
        # 两个线程可组合出 9 种列，取其中 5 种不同列 -> 4 键无法表示
        cols = [("N", "N"), ("N", "R"), ("R", "N"), ("R", "W"), ("W", "R")]
        groups = [f"g{i}" for i in range(5)]
        threads = ["t0", "t1"]
        matrix = {
            t: {groups[i]: cols[i][j] for i in range(5)}
            for j, t in enumerate(threads)
        }
        spec = {
            "groups": groups,
            "threads": threads,
            "current": {
                "allocation": {g: 0 for g in groups},
                "registers": full_regs(threads),
            },
            "new_policy": {"matrix": matrix},
        }
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unrepresentable")

    def test_explicit_alloc_mixing_columns_unrepresentable(self):
        spec = {
            "groups": ["g0", "g1"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 1},
                "registers": full_regs(["t0"], {"t0": {0: "R", 1: "R"}}),
            },
            "new_policy": {
                "matrix": {"t0": {"g0": "W", "g1": "N"}},
                "allocation": {"g0": 2, "g1": 2},  # 不同列强行共键
            },
        }
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unrepresentable")


class TestExplicitTargetAllocation(unittest.TestCase):
    def test_forced_longer_plan_honored(self):
        """本可 0 次换键达成；显式目标分配强制 1 次换键，规划器必须照做。"""
        base = {
            "groups": ["g0", "g1"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 0},
                "registers": full_regs(["t0"], {"t0": {0: "R"}}),
            },
            "new_policy": {"matrix": {"t0": {"g0": "W", "g1": "W"}}},
        }
        res_free = plan_transition(dict(base))
        self.assertEqual(res_free["swap_count"], 0)

        forced = dict(base)
        forced["new_policy"] = {
            "matrix": {"t0": {"g0": "W", "g1": "W"}},
            "allocation": {"g0": 0, "g1": 1},
        }
        prep = prepare(forced)
        res_forced = plan_transition(prep)
        self.assertEqual(res_forced["status"], "reachable")
        self.assertEqual(res_forced["swap_count"], 1)
        self.assertEqual(res_forced["final_allocation"], {"g0": 0, "g1": 1})
        assert_safe_snapshots(self, forced, res_forced, prep)


class TestUnionDiscipline(unittest.TestCase):
    def test_forbidden_perm_never_introduced(self):
        """旧 R -> 新 W：允许并集为 {R,W}，任何快照都不得出现 N。"""
        spec = {
            "groups": ["g0", "g1"],
            "threads": ["t0", "t1"],
            "current": {
                "allocation": {"g0": 0, "g1": 0},
                "registers": full_regs(
                    ["t0", "t1"],
                    {"t0": {0: "R"}, "t1": {0: "R"}},
                ),
            },
            "new_policy": {
                "matrix": {
                    "t0": {"g0": "W", "g1": "R"},
                    "t1": {"g0": "W", "g1": "W"},
                },
            },
        }
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        sim = assert_safe_snapshots(self, spec, res, prep)
        for snap in sim["steps"]:
            for pair, perm in snap["effective"].items():
                self.assertIn(perm, ("R", "W"),
                              f"{pair} 出现并集外权限 {perm}")

    def test_effective_permission_equals_register_of_attached_key(self):
        """机器语义：页组实际权限始终等于所挂键的寄存器值。"""
        spec = {
            "groups": ["g0", "g1", "g2"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0, "g1": 1, "g2": 1},
                "registers": full_regs(["t0"], {"t0": {0: "W", 1: "R"}}),
            },
            "new_policy": {
                "matrix": {"t0": {"g0": "R", "g1": "W", "g2": "N"}},
            },
        }
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        sim = simulate(prep, res["operations"])
        for snap in sim["steps"]:
            for g in prep.groups:
                k = snap["allocation"][g]
                for t in prep.threads:
                    self.assertEqual(
                        snap["effective"][f"{t}|{g}"],
                        snap["registers"][t][k],
                    )


class TestInvalidInput(unittest.TestCase):
    def test_bad_permission(self):
        spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": {"t0": {0: "X", 1: "N", 2: "N", 3: "N"}},
            },
            "new_policy": {"matrix": {"t0": {"g0": "R"}}},
        }
        with self.assertRaises(InvalidSpec):
            prepare(spec)
        self.assertEqual(plan_transition(spec)["status"], "invalid_input")

    def test_too_many_groups(self):
        groups = [f"g{i}" for i in range(9)]
        spec = {
            "groups": groups,
            "threads": ["t0"],
            "current": {
                "allocation": {g: 0 for g in groups},
                "registers": full_regs(["t0"]),
            },
            "new_policy": {
                "matrix": {"t0": {g: "N" for g in groups}},
            },
        }
        self.assertEqual(plan_transition(spec)["status"], "invalid_input")

    def test_missing_register_key(self):
        spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": {"t0": {0: "N", 1: "N", 2: "N"}},  # 缺键 3
            },
            "new_policy": {"matrix": {"t0": {"g0": "R"}}},
        }
        self.assertEqual(plan_transition(spec)["status"], "invalid_input")

    def test_unknown_pinned_group(self):
        spec = {
            "groups": ["g0"],
            "threads": ["t0"],
            "current": {
                "allocation": {"g0": 0},
                "registers": full_regs(["t0"]),
            },
            "new_policy": {"matrix": {"t0": {"g0": "R"}}},
            "pinned_groups": ["ghost"],
        }
        self.assertEqual(plan_transition(spec)["status"], "invalid_input")


class TestInterleavingEightGroups(unittest.TestCase):
    def test_three_threads_eight_groups_interleaving(self):
        """上限规模：8 页组 × 3 线程，初始共键 -> 目标 3 种列交错落键。"""
        groups = [f"g{i}" for i in range(8)]
        threads = ["t0", "t1", "t2"]
        # 三档权限循环，制造 3 种不同的目标列
        col_pattern = [
            ("W", "R", "N"),
            ("R", "N", "W"),
            ("N", "W", "R"),
        ]
        matrix = {
            t: {g: col_pattern[i % 3][j] for i, g in enumerate(groups)}
            for j, t in enumerate(threads)
        }
        spec = {
            "groups": groups,
            "threads": threads,
            "current": {
                "allocation": {g: 0 for g in groups},
                "registers": full_regs(
                    threads,
                    {t: {0: "W"} for t in threads},
                ),
            },
            "new_policy": {"matrix": matrix},
            "require_read": {"pairs": [("t0", "g0"), ("t2", "g2")]},
        }
        prep = prepare(spec)
        res = plan_transition(prep)
        self.assertEqual(res["status"], "reachable")
        # 3 种列各需一个键，初始全在键 0，至少两组要换；BFS 给出最小值
        self.assertLessEqual(res["swap_count"], 8)
        assert_safe_snapshots(self, spec, res, prep)


if __name__ == "__main__":
    unittest.main()
