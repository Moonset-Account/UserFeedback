"""锁定条件与最小冲突集（IIS）测试。"""

from __future__ import annotations



import unittest

from privacy_publish import (
    Lock,
    LockConflictError,
    solve_publish,
)
from privacy_publish.core import (
    _build_and_solve,
    _locks_to_fixings,
    _prepare,
)

from tests._helpers import assert_publish_invariants


def feasible(table, locks, forbidden=()):
    """直接走网络可行性，用于 IIS 最小性验证。"""
    prep = _prepare(table, list(forbidden), None)
    normalized = []
    for pos, lock in enumerate(locks):
        if lock.lock_id is None:
            lock = Lock(lock.kind, lock.target, lock.value, f"lock#{pos}")
        normalized.append(lock)
    fz, fu, fv, fw = _locks_to_fixings(prep, normalized)
    cost, _ = _build_and_solve(prep, fz, fu, fv, fw.get("w"))
    return cost is not None


class TestLocksHonored(unittest.TestCase):
    def test_cell_lock_round_up(self):
        table = [[3, 2]]
        # 默认最优是 [0,0]（总误差 5），锁定第一格为 5 后必须向上。
        result = solve_publish(table, locks=[Lock.cell(0, 0, 5, lock_id="L1")])
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table[0][0], 5)

    def test_row_marginal_lock(self):
        table = [[1, 2], [3, 4]]
        # 第 0 行原边际 3，可发布 0 或 5，锁定为 5。
        result = solve_publish(table, locks=[Lock.row(0, 5, lock_id="R")])
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.row_marginals[0], 5)
        self.assertEqual(sum(result.table[0]), 5)

    def test_column_marginal_lock(self):
        table = [[1, 2], [3, 4]]
        result = solve_publish(
            table, locks=[Lock.column(1, 10, lock_id="C")]
        )
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.column_marginals[1], 10)

    def test_total_lock(self):
        table = [[1, 2], [3, 4]]
        # 总计原值 10，本身是五的倍数，只能发布 10。
        result = solve_publish(table, locks=[Lock.total(10, lock_id="T")])
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.total, 10)

    def test_locks_shorthand_tuple_and_dict(self):
        table = [[3, 2]]
        r1 = solve_publish(table, locks=[("cell", 0, 0, 5)])
        r2 = solve_publish(
            table,
            locks=[{"kind": "cell", "target": (0, 0), "value": 5}],
        )
        self.assertEqual(r1.table, r2.table)
        self.assertEqual(r1.table[0][0], 5)

    def test_consistent_locks_together_feasible(self):
        table = [[1, 1], [1, 1]]
        locks = [
            Lock.cell(0, 0, 0, lock_id="a"),
            Lock.row(1, 5, lock_id="r1"),
            Lock.total(5, lock_id="t"),
        ]
        result = solve_publish(table, locks=locks)
        assert_publish_invariants(self, result, table)
        self.assertEqual(result.table[0][0], 0)
        self.assertEqual(result.row_marginals[1], 5)
        self.assertEqual(result.total, 5)

    def test_redundant_locks_do_not_trigger_conflict(self):
        table = [[1, 2], [3, 4]]
        # 与无锁定最优解一致的锁定不应引发冲突。
        locks = [
            Lock.cell(0, 0, 0, lock_id="a"),
            Lock.cell(0, 1, 0, lock_id="b"),
            Lock.cell(1, 0, 5, lock_id="c"),
            Lock.cell(1, 1, 5, lock_id="d"),
            Lock.total(10, lock_id="t"),
        ]
        result = solve_publish(table, locks=locks)
        self.assertEqual(result.table, [[0, 0], [5, 5]])


class TestLockConflicts(unittest.TestCase):
    def test_cell_vs_total_conflict(self):
        table = [[1, 1]]
        locks = [
            Lock.cell(0, 0, 5, lock_id="a"),
            Lock.cell(0, 1, 5, lock_id="b"),
            Lock.total(0, lock_id="e"),
        ]
        with self.assertRaises(LockConflictError) as ctx:
            solve_publish(table, locks=locks)
        conflict = ctx.exception.conflicting_locks
        self.assertTrue(conflict)
        # 整体不可行
        self.assertFalse(feasible(table, conflict))
        # 删去任意单项后可行（包含意义最小）
        for lock in conflict:
            remaining = [x for x in conflict if x.lock_id != lock.lock_id]
            self.assertTrue(feasible(table, remaining), lock.lock_id)

    def test_row_lock_vs_cell_locks_conflict(self):
        table = [[1, 1, 1]]
        locks = [
            Lock.cell(0, 0, 5, lock_id="a"),
            Lock.cell(0, 1, 5, lock_id="b"),
            Lock.row(0, 0, lock_id="r"),
        ]
        with self.assertRaises(LockConflictError) as ctx:
            solve_publish(table, locks=locks)
        conflict = ctx.exception.conflicting_locks
        self.assertFalse(feasible(table, conflict))
        for lock in conflict:
            remaining = [x for x in conflict if x.lock_id != lock.lock_id]
            self.assertTrue(feasible(table, remaining))

    def test_row_and_column_marginal_conflict(self):
        # 1x2 表 [3, 3]，行边际可选 5/10，两列边际各自可选 0/5。
        # 单独看每个锁定都合法，但「行=5 且 两列都=0」要求同时
        # 行内恰好一个格子向上、两个格子都向下，组合矛盾。
        table = [[3, 3]]
        locks = [
            Lock.row(0, 5, lock_id="r0"),
            Lock.column(0, 0, lock_id="c0"),
            Lock.column(1, 0, lock_id="c1"),
        ]
        with self.assertRaises(LockConflictError) as ctx:
            solve_publish(table, locks=locks)
        conflict = ctx.exception.conflicting_locks
        self.assertFalse(feasible(table, conflict))
        for lock in conflict:
            remaining = [x for x in conflict if x.lock_id != lock.lock_id]
            self.assertTrue(feasible(table, remaining))

    def test_irrelevant_locks_excluded_from_iis(self):
        table = [[1, 1, 1]]
        # 冲突核心是 a 与 r；b 与冲突无关，不应出现在最小冲突集中。
        locks = [
            Lock.cell(0, 0, 5, lock_id="a"),
            Lock.cell(0, 1, 0, lock_id="b"),
            Lock.row(0, 0, lock_id="r"),
        ]
        with self.assertRaises(LockConflictError) as ctx:
            solve_publish(table, locks=locks)
        conflict_ids = {lock.lock_id for lock in ctx.exception.conflicting_locks}
        self.assertNotIn("b", conflict_ids)
        self.assertIn("r", conflict_ids)

    def test_invalid_lock_value_raises_value_error(self):
        table = [[3]]
        with self.assertRaises(ValueError):
            solve_publish(table, locks=[Lock.cell(0, 0, 7)])  # 非五倍数
        with self.assertRaises(ValueError):
            solve_publish(table, locks=[Lock.cell(0, 0, 10)])  # 不在舍入选项
        with self.assertRaises(ValueError):
            solve_publish(table, locks=[Lock.row(0, 15)])
        with self.assertRaises(ValueError):
            solve_publish([[3]], locks=[Lock.total(-5)])

    def test_lock_on_forbidden_cell_must_be_zero(self):
        table = [[3, 2]]
        # 禁止格只能锁 0；锁 5 属于非法值。
        result = solve_publish(
            table,
            forbidden=[(0, 0)],
            locks=[Lock.cell(0, 0, 0, lock_id="f")],
        )
        self.assertEqual(result.table[0][0], 0)
        with self.assertRaises(ValueError):
            solve_publish(
                table,
                forbidden=[(0, 0)],
                locks=[Lock.cell(0, 0, 5)],
            )


if __name__ == "__main__":
    unittest.main()
