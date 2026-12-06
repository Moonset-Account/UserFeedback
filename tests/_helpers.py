"""测试公共辅助：发布结果不变量校验。"""

from __future__ import annotations

from typing import Sequence, Tuple


def assert_publish_invariants(testcase, result, table, forbidden=()):
    """校验一次发布结果满足题面全部硬性规则。"""
    r = len(table)
    c = len(table[0])
    forbidden_set = set(forbidden)

    # 形状
    testcase.assertEqual(len(result.table), r)
    testcase.assertTrue(all(len(row) == c for row in result.table))
    testcase.assertEqual(len(result.row_marginals), r)
    testcase.assertEqual(len(result.column_marginals), c)

    # 所有公开值都是五的非负倍数
    for i in range(r):
        for j in range(c):
            v = result.table[i][j]
            testcase.assertIsInstance(v, int)
            testcase.assertGreaterEqual(v, 0)
            testcase.assertEqual(v % 5, 0)
    for v in result.row_marginals:
        testcase.assertEqual(v % 5, 0)
    for v in result.column_marginals:
        testcase.assertEqual(v % 5, 0)
    testcase.assertEqual(result.total % 5, 0)

    # 每个格子只能取原数向上或向下最近的五的倍数（本身为五倍数时唯一）
    for i in range(r):
        for j in range(c):
            x = table[i][j]
            base = 5 * (x // 5)
            allowed = {base}
            if x % 5 != 0:
                allowed.add(base + 5)
            if (i, j) in forbidden_set:
                allowed = {0}
            testcase.assertIn(result.table[i][j], allowed)

    # 禁止格必须为零
    for i, j in forbidden_set:
        testcase.assertEqual(result.table[i][j], 0)

    # 行/列边际与总计等于实际公开单元格相加
    for i in range(r):
        testcase.assertEqual(sum(result.table[i]), result.row_marginals[i])
    for j in range(c):
        testcase.assertEqual(
            sum(result.table[i][j] for i in range(r)),
            result.column_marginals[j],
        )
    testcase.assertEqual(sum(result.row_marginals), result.total)
    testcase.assertEqual(sum(result.column_marginals), result.total)
    testcase.assertEqual(
        sum(v for row in result.table for v in row), result.total
    )

    # 边际只能取原边际向上/向下最近的五的倍数
    for i in range(r):
        original = sum(table[i])
        base = 5 * (original // 5)
        allowed = {base}
        if original % 5 != 0:
            allowed.add(base + 5)
        testcase.assertIn(result.row_marginals[i], allowed)
    for j in range(c):
        original = sum(table[i][j] for i in range(r))
        base = 5 * (original // 5)
        allowed = {base}
        if original % 5 != 0:
            allowed.add(base + 5)
        testcase.assertIn(result.column_marginals[j], allowed)
    grand = sum(sum(row) for row in table)
    base = 5 * (grand // 5)
    allowed = {base}
    if grand % 5 != 0:
        allowed.add(base + 5)
    testcase.assertIn(result.total, allowed)


def objective_of(table: Sequence[Sequence[int]],
                 published: Sequence[Sequence[int]],
                 weights: Sequence[Sequence[float]]) -> float:
    total = 0.0
    for i in range(len(table)):
        for j in range(len(table[0])):
            total += float(weights[i][j]) * abs(published[i][j] - table[i][j])
    return total
