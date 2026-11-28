"""随机合成库交叉校验：规划器结果必须与独立显式枚举完全一致。

每个随机用例都在小尺寸内生成（块 2~5、每块 1~3 种编码），保证
暴力笛卡尔积可承受；随机注入差分环、悬空父块与多快照交错，并对
不同深度上限分别比较两个求解器的输出。
"""

import random
import unittest

from backup_pack import (
    Encoding,
    InfeasiblePlanError,
    PlanRequest,
    Snapshot,
    brute_force_plan,
    plan_packing,
    verify_plan,
)
from backup_pack.model import DELTA, FULL


def generate_case(rng, block_count, encoding_budget):
    """随机生成一个合成库与若干快照，返回 (encodings, snapshots)。"""
    blocks = [f"B{i}" for i in range(block_count)]
    encodings = []
    next_id = 1
    for block in blocks:
        # 每块至少一种编码；约 70% 概率带完整编码（可能只有差分）
        has_full = rng.random() < 0.7
        if has_full:
            encodings.append(
                Encoding(next_id, block, FULL, rng.randint(1, 100))
            )
            next_id += 1
        option_count = rng.randint(1, 3)
        for _ in range(option_count):
            if encoding_budget <= 0:
                break
            parent = rng.choice(blocks)
            if parent == block:
                continue
            encodings.append(
                Encoding(
                    next_id,
                    block,
                    DELTA,
                    rng.randint(1, 100),
                    parent=parent,
                )
            )
            encoding_budget -= 1
            next_id += 1
        # 保证块至少有一种编码
        if not any(e.block == block for e in encodings):
            encodings.append(Encoding(next_id, block, FULL, rng.randint(1, 100)))
            next_id += 1

    snapshots = []
    for sid in range(rng.randint(1, 3)):
        length = rng.randint(0, block_count + 1)
        seq = tuple(rng.choice(blocks) for _ in range(length))
        snapshots.append(Snapshot(f"s{sid}", seq))
    return encodings, snapshots


class RandomCrossCheckTest(unittest.TestCase):
    def test_planner_matches_bruteforce_on_synthetic_cases(self):
        rng = random.Random(20261129)
        feasible_count = 0
        infeasible_count = 0
        for iteration in range(60):
            block_count = rng.randint(2, 5)
            encodings, snapshots = generate_case(
                rng, block_count, encoding_budget=8
            )
            all_ids = [s.snapshot_id for s in snapshots]
            # 随机挑选快照子集（含空集）
            keep = rng.sample(
                all_ids, k=rng.randint(0, len(all_ids))
            )
            depth_limit = rng.randint(0, 4)
            request = PlanRequest(
                encodings=encodings,
                snapshots=snapshots,
                selected_snapshot_ids=tuple(keep),
                max_delta_depth=depth_limit,
            )

            try:
                plan = plan_packing(request)
            except InfeasiblePlanError:
                with self.assertRaises(InfeasiblePlanError):
                    brute_force_plan(request)
                infeasible_count += 1
                continue

            brute = brute_force_plan(request)
            self.assertEqual(
                plan.chosen_encoding_ids,
                brute.chosen_encoding_ids,
                msg=f"迭代 {iteration} 决胜序列不一致: {request}",
            )
            self.assertEqual(
                plan.total_bytes,
                brute.total_bytes,
                msg=f"迭代 {iteration} 体积不一致",
            )
            self.assertEqual(
                plan.block_encoding,
                brute.block_encoding,
                msg=f"迭代 {iteration} 块映射不一致",
            )
            # 每个方案都必须通过端到端恢复校验
            lengths = verify_plan(plan, request)
            self.assertTrue(
                all(d <= depth_limit for d in lengths.values())
            )
            feasible_count += 1

        # 随机种子固定，这里同时断言两类场景确实都被覆盖到了
        self.assertGreater(feasible_count, 30)
        self.assertGreater(infeasible_count, 0)


if __name__ == "__main__":
    unittest.main()
