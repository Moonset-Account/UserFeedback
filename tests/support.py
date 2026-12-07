"""测试共用工具：独立的暴力枚举 oracle 与合成数据生成器。

oracle 不使用 median_gate 的求解器，而是直接枚举所有人的域值组合，
按题面定义（排序后下标 (n-1)//2，偶数取较低中位数）逐条核对中位数，
用于对剪枝求解器做差分验证。
"""

from __future__ import annotations

import itertools
import os
import random
import sys
from typing import Any, Mapping, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
for _path in (ROOT, TESTS_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def lower_median(values: Sequence[Any]) -> Any:
    """题面定义：排序后 0-based 下标 (n-1)//2（偶数人数取较低中位数）。"""
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2]


def query_holds(
    world: Mapping[Any, Any],
    groups: Mapping[Any, Sequence[Any]],
    query: Any,
) -> bool:
    group = query[0] if isinstance(query, tuple) else query["group"]
    answer = query[1] if isinstance(query, tuple) else query["value"]
    members = groups[group]
    return lower_median([world[p] for p in members]) == answer


def brute_worlds(
    persons: Sequence[Any],
    domain: Sequence[Any],
    groups: Mapping[Any, Sequence[Any]],
    queries: Sequence[Any],
) -> list[dict[Any, Any]]:
    """枚举全部赋值并过滤出满足全部查询的可行赋值（规范 product 顺序）。"""
    worlds: list[dict[Any, Any]] = []
    for combo in itertools.product(domain, repeat=len(persons)):
        world = dict(zip(persons, combo))
        if all(query_holds(world, groups, q) for q in queries):
            worlds.append(world)
    return worlds


def possible_sets_from_worlds(
    worlds: Sequence[Mapping[Any, Any]],
    persons: Sequence[Any],
    domain: Sequence[Any],
) -> dict[Any, tuple[Any, ...]]:
    rank = {value: i for i, value in enumerate(domain)}
    result: dict[Any, tuple[Any, ...]] = {}
    for p in persons:
        values = sorted({w[p] for w in worlds}, key=lambda v: rank[v])
        result[p] = tuple(values)
    return result


def oracle_evaluate(
    persons: Sequence[Any],
    domain: Sequence[Any],
    groups: Mapping[Any, Sequence[Any]],
    history: Sequence[Any],
    candidate: Any,
    protected: Sequence[Any],
) -> dict[str, Any]:
    """按题面规则独立计算期望结论，返回可与 Decision 对照的普通字典。"""
    before_worlds = brute_worlds(persons, domain, groups, history)
    before_possible = possible_sets_from_worlds(before_worlds, persons, domain)

    after_worlds = brute_worlds(
        persons, domain, groups, list(history) + [candidate]
    )
    if not after_worlds:
        return {
            "status": "inconsistent",
            "before_worlds": before_worlds,
            "after_worlds": [],
            "before_possible": before_possible,
            "after_possible": None,
            "locked": [],
            "first_two_before": before_worlds[:2],
        }

    after_possible = possible_sets_from_worlds(after_worlds, persons, domain)
    locked = [
        p
        for p in protected
        if len(before_possible[p]) > 1 and len(after_possible[p]) == 1
    ]
    return {
        "status": "rejected_privacy" if locked else "accepted",
        "before_worlds": before_worlds,
        "after_worlds": after_worlds,
        "before_possible": before_possible,
        "after_possible": after_possible,
        "locked": locked,
        "first_two_before": before_worlds[:2],
    }


def make_random_instance(rng: random.Random) -> dict[str, Any]:
    """生成一个带“隐藏真实赋值”的合成实例，保证其历史答复必然自洽。"""
    domain_size = rng.choice([1, 2, 3, 4])
    domain = list(range(domain_size))
    n_persons = rng.randint(2, 5)
    persons = [f"p{i}" for i in range(n_persons)]

    groups: dict[str, tuple[str, ...]] = {}
    n_groups = rng.randint(1, 4)
    for gi in range(n_groups):
        size = rng.randint(1, n_persons)
        members = tuple(rng.sample(persons, size))
        groups[f"g{gi}"] = members

    true_values = [rng.randrange(domain_size) for _ in persons]
    true_world = dict(zip(persons, [domain[v] for v in true_values]))

    def answer_for(group_id: str) -> int:
        members = groups[group_id]
        return lower_median([true_world[p] for p in members])

    history: list[tuple[str, int]] = []
    n_history = rng.randint(0, 3)
    group_ids = list(groups)
    for _ in range(n_history):
        gid = rng.choice(group_ids)
        history.append((gid, answer_for(gid)))

    if rng.random() < 0.75:
        candidate_group = rng.choice(group_ids)
        candidate = (candidate_group, answer_for(candidate_group))
        candidate_consistent = True
    else:
        candidate_group = rng.choice(group_ids)
        candidate = (candidate_group, rng.choice(domain))
        candidate_consistent = None  # 由 oracle 判定

    k_protected = rng.randint(1, n_persons)
    protected = tuple(rng.sample(persons, k_protected))

    return {
        "domain": domain,
        "persons": persons,
        "groups": groups,
        "history": history,
        "candidate": candidate,
        "protected": protected,
        "true_world": true_world,
        "candidate_derived": candidate_consistent,
    }
