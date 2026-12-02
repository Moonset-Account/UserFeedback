"""测试专用的独立暴力预言机。

这里不导入 cardjoin.engine 的枚举/签名/联接实现，只使用 cardjoin.model
中的规格数据类；重数向量用 stars-and-bars 的另一种写法生成，频数通过展开
成逐行列表后独立计数，联接通过显式的逐列 NULL 规则求值。
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations
from typing import Any

from cardjoin.model import JoinRequest, TableStats

_DROP = object()


def compositions(n: int, k: int):
    """生成和为 n 的 k 元非负整数向量（stars-and-bars，组合切点写法）。"""
    if k == 0:
        if n == 0:
            yield ()
        return
    for cuts in combinations(range(n + k - 1), k - 1):
        vec: list[int] = []
        prev = -1
        for cut in cuts:
            vec.append(cut - prev - 1)
            prev = cut
        vec.append((n + k - 2) - prev)
        yield tuple(vec)


def expand(stats: TableStats, vec: tuple[int, ...]) -> list[dict[str, Any]]:
    names = stats.column_names
    rows: list[dict[str, Any]] = []
    for pattern, mult in zip(stats.allowed_rows, vec):
        for _ in range(mult):
            rows.append(dict(zip(names, pattern)))
    return rows


def satisfies(stats: TableStats, vec: tuple[int, ...]) -> bool:
    """把向量展开成逐行表后，独立核对全部频数等式。"""
    rows = expand(stats, vec)
    for marg in stats.marginals:
        observed = 0
        for row in rows:
            if all(row[col] == key for col, key in zip(marg.columns, marg.key)):
                observed += 1
        if observed != marg.count:
            return False
    return True


def feasible_vectors(stats: TableStats) -> list[tuple[int, ...]]:
    return [
        vec
        for vec in compositions(stats.total_rows, len(stats.allowed_rows))
        if satisfies(stats, vec)
    ]


def pass_filters(row: dict[str, Any], predicates) -> bool:
    for pred in predicates:
        value = row[pred.column]
        op = pred.op
        if op == "eq":
            ok = value == pred.value
        elif op == "ne":
            ok = value != pred.value
        elif op == "is_null":
            ok = value is None
        elif op == "is_not_null":
            ok = value is not None
        elif op == "in":
            ok = value in pred.value
        elif op == "not_in":
            ok = value not in pred.value
        elif op in ("lt", "le", "gt", "ge"):
            if value is None or pred.value is None:
                ok = False
            else:
                try:
                    if op == "lt":
                        ok = value < pred.value
                    elif op == "le":
                        ok = value <= pred.value
                    elif op == "gt":
                        ok = value > pred.value
                    else:
                        ok = value >= pred.value
                except TypeError:
                    ok = False
        else:  # pragma: no cover
            raise AssertionError(f"oracle 不认识算子 {op}")
        if not ok:
            return False
    return True


def join_key_oracle(row: dict[str, Any], cols, null_equal):
    key: list[Any] = []
    for col, null_ok in zip(cols, null_equal):
        value = row[col]
        if value is None and not null_ok:
            return _DROP
        key.append(value)
    return tuple(key)


def signature_oracle(stats: TableStats, vec, cols, null_equal, predicates) -> Counter:
    counter: Counter = Counter()
    for row in expand(stats, vec):
        if not pass_filters(row, predicates):
            continue
        key = join_key_oracle(row, cols, null_equal)
        if key is _DROP:
            continue
        counter[key] += 1
    return counter


def join_count_from_counters(left: Counter, right: Counter) -> int:
    return sum(count * right.get(key, 0) for key, count in left.items())


def nested_loop_join_count(
    left_rows: list[dict[str, Any]],
    right_rows: list[dict[str, Any]],
    left_cols,
    right_cols,
    null_equal,
) -> int:
    """最朴素的逐行双层循环联接，作为最终语义基准。"""
    total = 0
    for left_row in left_rows:
        for right_row in right_rows:
            matched = True
            for lc, rc, null_ok in zip(left_cols, right_cols, null_equal):
                lv = left_row[lc]
                rv = right_row[rc]
                if lv is None or rv is None:
                    if not (null_ok and lv is None and rv is None):
                        matched = False
                        break
                elif lv != rv:
                    matched = False
                    break
            total += int(matched)
    return total


def oracle_analyze(request: JoinRequest) -> dict[str, Any]:
    """对请求做完整的暴力枚举 + 两两配对，返回可行性与严格极值。"""
    left_vecs = feasible_vectors(request.left)
    right_vecs = feasible_vectors(request.right)
    result: dict[str, Any] = {
        "left_feasible": bool(left_vecs),
        "right_feasible": bool(right_vecs),
        "left_vector_count": len(left_vecs),
        "right_vector_count": len(right_vecs),
    }
    if not left_vecs or not right_vecs:
        return result

    left_sigs = [
        (vec, signature_oracle(
            request.left, vec,
            request.join.left_columns, request.join.null_equal,
            request.left_filters,
        ))
        for vec in left_vecs
    ]
    right_sigs = [
        (vec, signature_oracle(
            request.right, vec,
            request.join.right_columns, request.join.null_equal,
            request.right_filters,
        ))
        for vec in right_vecs
    ]

    min_count: int | None = None
    max_count = -1
    min_pair = None
    max_pair = None
    for lv, ls in left_sigs:
        for rv, rs in right_sigs:
            count = join_count_from_counters(ls, rs)
            if min_count is None or count < min_count:
                min_count = count
                min_pair = (lv, rv, count)
            if count > max_count:
                max_count = count
                max_pair = (lv, rv, count)

    result.update(
        min=min_count,
        max=max_count,
        min_left_vec=min_pair[0],
        min_right_vec=min_pair[1],
        max_left_vec=max_pair[0],
        max_right_vec=max_pair[1],
    )
    return result


def sample_table_satisfies(stats: TableStats, sample) -> tuple[bool, Any, int]:
    """用独立展开计数验证库生成的样表确实满足全部频数。"""
    rows = sample.row_dicts()
    if len(rows) != sample.total_rows or len(rows) != stats.total_rows:
        return False, "total_rows", len(rows)
    for marg in stats.marginals:
        observed = sum(
            1
            for row in rows
            if all(row[col] == key for col, key in zip(marg.columns, marg.key))
        )
        if observed != marg.count:
            return False, marg, observed
    return True, None, 0


def endpoint_nested_join_count(request: JoinRequest, endpoint) -> int:
    """把端点的完整样表先过双侧过滤，再用朴素双层循环求联接行数。"""
    left_rows = [
        row for row in endpoint.left_sample.row_dicts()
        if pass_filters(row, request.left_filters)
    ]
    right_rows = [
        row for row in endpoint.right_sample.row_dicts()
        if pass_filters(row, request.right_filters)
    ]
    return nested_loop_join_count(
        left_rows,
        right_rows,
        request.join.left_columns,
        request.join.right_columns,
        request.join.null_equal,
    )
