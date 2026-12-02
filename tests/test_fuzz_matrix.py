"""合成交错场景的随机化断点矩阵测试（固定种子，可复现）。

生成器在“同一页内不同事务使用不同槽”的题面形状下随机编排：
多事务交替 begin / update / flush / commit / abort，部分事务在脚本中
正常终止，其余会在矩阵枚举的断电点成为恢复失败者。每个种子都跑完整的
断点矩阵并对所有叶做独立不变量校验。
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_kernel.simulator import breakpoint_matrix, trace_clean_run  # noqa: E402
from recovery_kernel.verification import verify_final_state  # noqa: E402

POOL = {
    1: {0: 100, 1: 200, 2: 300, 3: 400},
    2: {0: 500, 1: 600},
}


def generate_actions(seed: int) -> list[tuple]:
    rnd = random.Random(seed)
    actions: list[tuple] = []
    active: list[str] = []
    owner: dict[tuple[int, int], str] = {}
    next_txn = 0

    steps = rnd.randint(14, 22)
    for _ in range(steps):
        choices = ["begin"] if len(active) < 4 else []
        if active:
            choices += ["update"] * 4 + ["flush"] * 2 + ["commit"] * 2 + ["abort"] * 2
        choice = rnd.choice(choices)

        if choice == "begin":
            tid = f"F{next_txn}"
            next_txn += 1
            actions.append(("begin", tid))
            active.append(tid)
        elif choice == "update":
            tid = rnd.choice(active)
            candidates = [
                (pid, slot)
                for pid, slots in POOL.items()
                for slot in slots
                if owner.get((pid, slot)) in (None, tid)
            ]
            pid, slot = rnd.choice(candidates)
            owner[(pid, slot)] = tid
            actions.append(("update", tid, pid, slot, rnd.randint(1, 9999)))
        elif choice == "flush":
            actions.append(("flush", rnd.choice(list(POOL))))
        elif choice == "commit":
            tid = rnd.choice(active)
            active.remove(tid)
            actions.append(("commit", tid))
        elif choice == "abort":
            tid = rnd.choice(active)
            active.remove(tid)
            actions.append(("abort", tid))

    # 收尾：所有仍活跃的事务随机提交或正常终止。
    for tid in list(active):
        actions.append((rnd.choice(["commit", "abort"]), tid))
        active.remove(tid)
    return actions


def make_script(actions: list[tuple]):
    def script(engine):
        for action in actions:
            kind = action[0]
            if kind == "begin":
                engine.begin(action[1])
            elif kind == "update":
                _, txn, pid, slot, value = action
                engine.update(txn, pid, slot, value)
            elif kind == "flush":
                engine.flush_page(action[1])
            elif kind == "commit":
                engine.commit(action[1])
            elif kind == "abort":
                engine.abort(action[1])
            else:  # pragma: no cover
                raise AssertionError(f"未知动作 {action}")
        # 负载结束做一次全页落盘检查点，使无故障参照的磁盘镜像即最终映像；
        # 这些落盘本身也是可选断电断点，矩阵会一并枚举。
        engine.flush_all_pages()

    script.__name__ = f"generated_script_seed"
    return script


class TestSeededInterleavingMatrix(unittest.TestCase):
    SEEDS = (101, 202, 303, 404, 505, 606)

    def test_each_seed_full_matrix(self):
        total_leaves = 0
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                actions = generate_actions(seed)
                script = make_script(actions)

                trace = trace_clean_run(POOL, script)
                verify_final_state(trace.disk, POOL).assert_ok()
                self.assertGreaterEqual(len(trace.events), 6)

                summary = breakpoint_matrix(POOL, script, chain_max_rounds=40)
                self.assertGreater(len(summary.leaves), 30)
                total_leaves += len(summary.leaves)

                for leaf in summary.leaves:
                    result = verify_final_state(leaf.disk, POOL)
                    if not result.ok:
                        self.fail(
                            f"seed={seed} leaf={leaf.description} 失败：\n"
                            + "\n".join(result.errors)
                        )

        self.assertGreaterEqual(total_leaves, 300)


class TestSameTransactionSameSlotChain(unittest.TestCase):
    """同一事务对同一槽连续两次更新后终止：CLR 链必须逐级恢复到最初值。"""

    def test_double_update_same_slot_abort(self):
        from recovery_kernel import DatabaseEngine, build_disk

        initial = {1: {0: 100}}
        disk = build_disk(initial)
        eng = DatabaseEngine(disk)
        eng.begin("T")
        eng.update("T", 1, 0, 101)  # before 100
        eng.update("T", 1, 0, 102)  # before 101（读到的是本事务已改的值）
        eng.abort("T")
        clrs = [r for r in disk.log if r.kind == "clr"]
        self.assertEqual([c.target_lsn for c in clrs], [2, 1])
        self.assertEqual([c.redo_value for c in clrs], [101, 100])
        self.assertEqual(disk.pages[1].slots[0], 100)
        verify_final_state(disk, initial).assert_ok()


if __name__ == "__main__":
    unittest.main(verbosity=2)
