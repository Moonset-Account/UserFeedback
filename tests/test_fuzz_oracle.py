"""随机合成实例的差分测试：median_gate 的结论必须与独立暴力 oracle 一致。

覆盖题面要求的交错（同一人属多个子群）、边界（单人组、值域大小 1/2/4、
空历史、矛盾候选）以及有状态 DataRoom 的多轮提交与拒绝后状态保持。
种子固定，失败可复现。
"""

from __future__ import annotations

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from median_gate import DataRoom, Status, evaluate  # noqa: E402
from support import (  # noqa: E402
    brute_worlds,
    make_random_instance,
    oracle_evaluate,
    query_holds,
)

SEED = 20261208
N_CASES = 400


class DifferentialEvaluateTests(unittest.TestCase):
    def test_random_instances_match_brute_oracle(self):
        rng = random.Random(SEED)
        for case_id in range(N_CASES):
            inst = make_random_instance(rng)
            with self.subTest(case=case_id, inst=inst):
                decision = evaluate(
                    inst["domain"],
                    inst["persons"],
                    inst["groups"],
                    inst["history"],
                    inst["candidate"],
                    protected=inst["protected"],
                )
                oracle = oracle_evaluate(
                    inst["persons"],
                    inst["domain"],
                    inst["groups"],
                    inst["history"],
                    inst["candidate"],
                    inst["protected"],
                )

                self.assertEqual(
                    decision.status.value, oracle["status"],
                    msg=f"status mismatch: {decision.to_dict()}",
                )

                # 发布前可能集逐人一致。
                for p in inst["persons"]:
                    self.assertEqual(
                        decision.before_possible[p],
                        oracle["before_possible"][p],
                        msg=f"before_possible[{p}] mismatch",
                    )

                # 拒绝时必须给出恰好与 oracle 规范顺序一致的前两个可行赋值。
                self.assertEqual(
                    list(decision.before_assignments),
                    oracle["first_two_before"],
                )
                for world in decision.before_assignments:
                    self.assertTrue(
                        all(
                            query_holds(world, inst["groups"], q)
                            for q in inst["history"]
                        )
                    )

                if oracle["status"] == "inconsistent":
                    self.assertIsNone(decision.after_possible)
                    self.assertEqual(decision.locked, ())
                    self.assertIn(
                        decision.reason_code,
                        {
                            "candidate_contradicts_history",
                            "candidate_value_out_of_domain",
                        },
                    )
                    continue

                # 自洽：发布后可能集与锁定名单完全一致。
                for p in inst["persons"]:
                    self.assertEqual(
                        decision.after_possible[p],
                        oracle["after_possible"][p],
                        msg=f"after_possible[{p}] mismatch",
                    )
                self.assertEqual(
                    list(decision.locked_protected), oracle["locked"]
                )

                if oracle["status"] == "rejected_privacy":
                    # 每条 LockInfo 的证据必须真实：见证赋值属于发布前世界，
                    # 且两条见证在该受保护者上取不同的发布前可能值。
                    for info in decision.locked:
                        self.assertIn(info.person, oracle["locked"])
                        # “原本有歧义”只要求发布前至少两个可能值；值域越大集合可越长。
                        self.assertGreaterEqual(len(info.before_values), 2)
                        self.assertEqual(len(info.witness_assignments), 2)
                        w_values = {w[info.person] for w in info.witness_assignments}
                        self.assertEqual(len(w_values), 2)
                        for world in info.witness_assignments:
                            self.assertTrue(
                                all(
                                    query_holds(world, inst["groups"], q)
                                    for q in inst["history"]
                                )
                            )
                        # 被锁定的 after 值必须是 oracle 发布后唯一值。
                        self.assertEqual(
                            info.after_value,
                            oracle["after_possible"][info.person][0],
                        )
                else:
                    self.assertEqual(decision.locked, ())

    def test_explicit_edge_shapes_included_in_fuzz_seed(self):
        # 固定种子下至少出现若干关键形状，防止生成器漂移导致覆盖退化。
        rng = random.Random(SEED)
        shapes = {"singleton_group": 0, "domain_size_1": 0,
                  "empty_history": 0, "all_protected": 0}
        for _ in range(N_CASES):
            inst = make_random_instance(rng)
            if any(len(m) == 1 for m in inst["groups"].values()):
                shapes["singleton_group"] += 1
            if len(inst["domain"]) == 1:
                shapes["domain_size_1"] += 1
            if not inst["history"]:
                shapes["empty_history"] += 1
            if tuple(inst["protected"]) == tuple(inst["persons"]):
                shapes["all_protected"] += 1
        for shape, count in shapes.items():
            self.assertGreater(count, 0, f"fuzz 未覆盖边界形状 {shape}")


class StatefulInterleavingSequenceTests(unittest.TestCase):
    def test_submit_sequence_matches_fresh_evaluation_and_oracle(self):
        rng = random.Random(SEED + 1)
        for case_id in range(120):
            inst = make_random_instance(rng)
            room = DataRoom(
                inst["domain"],
                inst["persons"],
                inst["groups"],
                protected=inst["protected"],
                history=inst["history"],
            )
            rng2 = random.Random(SEED + 1000 + case_id)
            for step in range(6):
                gid = rng2.choice(list(inst["groups"]))
                if rng2.random() < 0.7:
                    # 从某个暴力可行世界里取该组中位数作为候选（保证与当前
                    # 历史未必相容——当前历史可能已被拒绝步骤改变，因此仍可能矛盾）。
                    worlds = brute_worlds(
                        inst["persons"], inst["domain"],
                        inst["groups"], room.answers,
                    )
                    if worlds:
                        world = rng2.choice(worlds)
                        members = inst["groups"][gid]
                        ordered = sorted(world[p] for p in members)
                        answer = ordered[(len(ordered) - 1) // 2]
                        candidate = (gid, answer)
                    else:
                        candidate = (gid, rng2.choice(inst["domain"]))
                else:
                    candidate = (gid, rng2.choice(inst["domain"]))

                history_before = room.answers
                decision = room.submit(candidate)

                # 与对“提交前状态”的独立 oracle 对照。
                oracle = oracle_evaluate(
                    inst["persons"], inst["domain"], inst["groups"],
                    history_before, candidate, inst["protected"],
                )
                self.assertEqual(decision.status.value, oracle["status"],
                                 msg=f"case {case_id} step {step}")
                self.assertEqual(
                    list(decision.locked_protected), oracle["locked"]
                )

                if decision.status is Status.ACCEPTED:
                    self.assertEqual(room.answers, history_before + (candidate,))
                else:
                    # 拒绝与不自洽都必须保留旧状态。
                    self.assertEqual(room.answers, history_before)

                # 不变量：房间内全部已答复问题始终存在可行赋值。
                self.assertTrue(
                    brute_worlds(
                        inst["persons"], inst["domain"],
                        inst["groups"], room.answers,
                    )
                )

    def test_rejected_candidate_can_be_retried_after_other_accepted(self):
        # 主场景：ab=2 被拒；先插入一个不会锁定 a 的新答复并被接受，
        # 之后再次评估 ab=2 仍应拒绝（历史变长，判定基于最新状态）。
        room = DataRoom(
            [0, 1, 2], ["a", "b", "c", "d"],
            {"bc": ("b", "c"), "cd": ("c", "d"),
             "abcd": ("a", "b", "c", "d"), "ab": ("a", "b"),
             "d_only": ("d",)},
            protected=["a"],
            history=[("bc", 0), ("cd", 0), ("abcd", 1)],
        )
        first = room.submit(("ab", 2))
        self.assertEqual(first.status, Status.REJECTED_PRIVACY)

        # d_only=1：d 发布前 {1,2}（H3 下），候选 d=1 把 d 锁为 1，
        # 但 d 不受保护 -> 接受。
        mid = room.submit(("d_only", 1))
        self.assertTrue(mid.accepted, msg=mid.message)
        self.assertEqual(room.answers[-1], ("d_only", 1))

        again = room.submit(("ab", 2))
        self.assertEqual(again.status, Status.REJECTED_PRIVACY)
        self.assertEqual(again.locked_protected, ("a",))
        # 新历史下 a 的发布前集合仍为 {1,2}（d_only 固定 d=1 不改变 a 的可能）。
        self.assertEqual(again.before_possible["a"], (1, 2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
