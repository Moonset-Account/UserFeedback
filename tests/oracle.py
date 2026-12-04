"""测试用朴素参考实现：直接按定义从当前行表重算全部列组冲突集。

与被测引擎的增量维护路径完全独立，用于交叉验证。
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Iterable


def _canonical(merge_tables: list[dict[Any, Any]], col: int, value: Any) -> Any:
    if value is None:
        return None
    return merge_tables[col].get(value, value)


def values_equal(
    merge_tables: list[dict[Any, Any]],
    nulls_equal: bool,
    col: int,
    a: Any,
    b: Any,
) -> bool:
    """单列上两个原始值是否按本列规则相等。"""
    if a is None or b is None:
        return bool(nulls_equal and a is None and b is None)
    return _canonical(merge_tables, col, a) == _canonical(merge_tables, col, b)


def reference_conflicts(
    rows: dict[int, list[Any]],
    n: int,
    merge_tables: list[dict[Any, Any]],
    nulls_equal: bool,
) -> dict[int, set[tuple[int, int]]]:
    """枚举全部行对与全部列组，返回 {掩码: 冲突行对集合}。"""
    conflicts: dict[int, set[tuple[int, int]]] = {
        mask: set() for mask in range(1 << n)
    }
    ids = sorted(rows)
    for row_a, row_b in combinations(ids, 2):
        left, right = rows[row_a], rows[row_b]
        agree = 0
        for col in range(n):
            if values_equal(merge_tables, nulls_equal, col, left[col], right[col]):
                agree |= 1 << col
        sub = agree
        while True:
            conflicts[sub].add((row_a, row_b))
            if sub == 0:
                break
            sub = (sub - 1) & agree
    return conflicts


def reference_minimal_masks(
    rows: dict[int, list[Any]],
    n: int,
    merge_tables: list[dict[Any, Any]],
    nulls_equal: bool,
) -> list[int]:
    conflicts = reference_conflicts(rows, n, merge_tables, nulls_equal)
    minimal: list[int] = []
    for mask in range(1 << n):
        if conflicts[mask]:
            continue
        is_minimal = True
        for col in range(n):
            bit = 1 << col
            if mask & bit and not conflicts[mask ^ bit]:
                is_minimal = False
                break
        if is_minimal:
            minimal.append(mask)
    return minimal


def mask_to_cols(mask: int) -> tuple[int, ...]:
    return tuple(col for col in range(16) if mask & (1 << col))


def assert_engine_matches_reference(
    testcase: Any,
    engine: Any,
    rows: dict[int, list[Any]],
) -> None:
    """引擎的全部冲突集、最小键与参考实现逐位掩码比对。"""
    merge = engine._merge  # noqa: SLF001 - 测试需要内部状态做白盒核对
    n = engine.n
    expected = reference_conflicts(rows, n, merge, engine.nulls_equal)
    for mask in range(1 << n):
        testcase.assertEqual(
            engine._conflicts[mask],  # noqa: SLF001
            expected[mask],
            msg=f"掩码 {mask:#x} 的冲突集不一致",
        )
    expected_minimal = reference_minimal_masks(
        rows, n, merge, engine.nulls_equal
    )
    testcase.assertEqual(engine.minimal_key_masks(), expected_minimal)
    testcase.assertEqual(
        engine.minimal_keys(), [mask_to_cols(mask) for mask in expected_minimal]
    )
    testcase.assertEqual(engine.row_count(), len(rows))
