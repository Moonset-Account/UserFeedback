"""固定种子的随机交错压力测试：增删改、提交、保存点回滚与参考实现对拍。"""

from __future__ import annotations

import random
import unittest

from candidate_keys import CandidateKeyEngine

from oracle import assert_engine_matches_reference


class RandomInterleaveTest(unittest.TestCase):
    def _run_scenario(self, nulls_equal: bool, seed: int) -> None:
        rng = random.Random(seed)
        n = 5
        names = [f"c{i}" for i in range(n)]
        # 每列一张小归并表，制造额外等值。
        merge_tables = {
            i: {0: 100, 1: 100} for i in range(n)
        }
        engine = CandidateKeyEngine(
            names, merge_tables=merge_tables, nulls_equal=nulls_equal
        )
        # 影子行表：回滚时手工恢复，与引擎状态独立。
        shadow: dict[int, list] = {}
        next_row_id = 1

        def random_row() -> list:
            row = []
            for _ in range(n):
                roll = rng.randrange(10)
                if roll == 0:
                    row.append(None)  # 10% 空值
                else:
                    row.append(rng.randrange(4))
            return row

        for step in range(400):
            action = rng.randrange(10)
            if action < 5 or not shadow:
                # 插入新稳定行号。
                row_id = next_row_id
                next_row_id += 1
                values = random_row()
                engine.insert(row_id, values)
                shadow[row_id] = list(values)
            elif action < 7:
                # 更新已有行。
                row_id = rng.choice(list(shadow))
                values = random_row()
                engine.update(row_id, values)
                shadow[row_id] = list(values)
            else:
                # 删除已有行。
                row_id = rng.choice(list(shadow))
                engine.delete(row_id)
                del shadow[row_id]

            # 每一步都与朴素参考实现逐掩码对拍。
            assert_engine_matches_reference(self, engine, shadow)

            # 周期性提交。
            if step % 50 == 49:
                result = engine.commit()
                # 提交差异与提交后即时重算的最小键一致。
                self.assertEqual(
                    set(result.minimal_keys), set(engine.minimal_keys())
                )

        result = engine.commit()
        self.assertEqual(set(result.minimal_keys), set(engine.minimal_keys()))

    def test_nulls_ignored_scenario(self) -> None:
        self._run_scenario(nulls_equal=False, seed=20261204)

    def test_nulls_equal_scenario(self) -> None:
        self._run_scenario(nulls_equal=True, seed=987654321)

    def test_random_rollbacks_restore_reference_state(self) -> None:
        rng = random.Random(424242)
        n = 4
        engine = CandidateKeyEngine([f"c{i}" for i in range(n)], nulls_equal=False)
        shadow: dict[int, list] = {}
        next_row_id = 1

        def random_row() -> list:
            return [
                None if rng.randrange(8) == 0 else rng.randrange(3)
                for _ in range(n)
            ]

        for round_index in range(25):
            engine.begin(f"sp_{round_index}")
            shadow_before = {rid: list(v) for rid, v in shadow.items()}
            for _ in range(rng.randrange(1, 8)):
                action = rng.randrange(3)
                if action == 0 or not shadow:
                    rid = next_row_id
                    next_row_id += 1
                    values = random_row()
                    engine.insert(rid, values)
                    shadow[rid] = list(values)
                elif action == 1:
                    rid = rng.choice(list(shadow))
                    values = random_row()
                    engine.update(rid, values)
                    shadow[rid] = list(values)
                else:
                    rid = rng.choice(list(shadow))
                    engine.delete(rid)
                    del shadow[rid]
            assert_engine_matches_reference(self, engine, shadow)

            if round_index % 2 == 0:
                # 回滚到本轮保存点：影子表也恢复，引擎必须完全一致，
                # 尤其不能残留本轮删除行的冲突/键证据。
                engine.rollback(f"sp_{round_index}")
                shadow = shadow_before
                assert_engine_matches_reference(self, engine, shadow)
            else:
                engine.commit()

        engine.commit()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
