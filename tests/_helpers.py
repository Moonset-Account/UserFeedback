"""测试辅助：独立的暴力枚举器与结果校验，仅用于合成小数据交叉验证。"""

from itertools import product

from pseudonym_allocator import allocate


class _DSU:
    def __init__(self, nodes):
        self.p = {n: n for n in nodes}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def brute_force_optimum(paragraphs, forbidden_pairs=(), known_links=(), change_cost=1):
    """枚举每个出现的全部化名选择，独立求最小成本。

    仅用于测试：每出现可在“任意已存在化名 / 一个全新化名”中选择，
    然后用独立并查集检查同段异名与禁止对约束。返回 (最小成本, 最优方案数)，
    不可行返回 (None, 0)。
    """
    n = len(paragraphs)
    if isinstance(change_cost, int):
        boundary = [0] + [change_cost] * (n - 1)
    else:
        boundary = [0] + list(change_cost)

    rows = [list(p) for p in paragraphs]
    nodes = [(p, a) for p, row in enumerate(rows) for a in row]
    forbidden = {tuple(x) for pair in forbidden_pairs for x in (pair[0], pair[1])}
    pair_set = {tuple(sorted((tuple(u), tuple(v)))) for u, v in forbidden_pairs}

    best = None
    best_count = 0

    def choices_for(k, used):
        # 新化名固定取 -1 占位；已存在的化名逐个尝试
        return list(used) + [f"__new_{k}__"]

    def rec(k, assignment, used):
        nonlocal best, best_count
        if k == len(nodes):
            dsu = _DSU(nodes)
            for u, v in known_links:
                dsu.union(tuple(u), tuple(v))
            by_name = {}
            for node, name in assignment.items():
                by_name.setdefault(name, []).append(node)
            for group in by_name.values():
                for other in group[1:]:
                    dsu.union(group[0], other)
            # 同段异人必须异名
            for p, row in enumerate(rows):
                names = [assignment[(p, a)] for a in row]
                if len(set(names)) != len(names):
                    return
            # 禁止对不得同分量
            for u, v in pair_set:
                if dsu.find(u) == dsu.find(v):
                    return
            cost = 0
            for p in range(1, n):
                for a in rows[p]:
                    if a in rows[p - 1] and assignment[(p - 1, a)] != assignment[(p, a)]:
                        cost += boundary[p]
            if best is None or cost < best:
                best, best_count = cost, 1
            elif cost == best:
                best_count += 1
            return

        node = nodes[k]
        for name in choices_for(k, used):
            new_used = set(used)
            if name not in used:
                name = f"__new_{k}__"
                new_used.add(name)
            assignment[node] = name
            rec(k + 1, assignment, new_used)
            del assignment[node]

    rec(0, {}, set())
    return best, best_count


def validate_solution(sol, paragraphs, forbidden_pairs=(), known_links=(), change_cost=1):
    """对 allocate 的可行结果做独立复核，不依赖其内部实现。"""
    assert sol.feasible
    rows = [list(p) for p in paragraphs]
    n = len(rows)
    nodes = [(p, a) for p, row in enumerate(rows) for a in row]
    assert set(sol.assignment) == set(nodes)
    assert all(isinstance(v, str) for v in sol.assignment.values())

    if isinstance(change_cost, int):
        boundary = [0] + [change_cost] * (n - 1)
    else:
        boundary = [0] + list(change_cost)

    # 同段同人同名（天然由 dict 保证）、异人异名
    for p, row in enumerate(rows):
        names = [sol.assignment[(p, a)] for a in row]
        assert len(set(names)) == len(names), f"段落 {p} 出现同化名"

    dsu = _DSU(nodes)
    for u, v in known_links:
        dsu.union(tuple(u), tuple(v))
    by_name = {}
    for node, name in sol.assignment.items():
        by_name.setdefault(name, []).append(node)
    for group in by_name.values():
        for other in group[1:]:
            dsu.union(group[0], other)
    for u, v in forbidden_pairs:
        assert dsu.find(tuple(u)) != dsu.find(tuple(v)), f"禁止对被关联: {u}, {v}"

    # 成本独立重算
    cost = 0
    for p in range(1, n):
        for a in rows[p]:
            if (
                a in rows[p - 1]
                and sol.assignment[(p - 1, a)] != sol.assignment[(p, a)]
            ):
                cost += boundary[p]
    assert cost == sol.total_cost
    assert sum(c.cost for c in sol.changes) == cost
    # changes 与实际变化一一对应
    changed = {
        (c.paragraph, c.author)
        for p in range(1, n)
        for a in rows[p]
        if a in rows[p - 1] and sol.assignment[(p - 1, a)] != sol.assignment[(p, a)]
        for c in [type("C", (), {"paragraph": p, "author": a})()]
    }
    assert {(c.paragraph, c.author) for c in sol.changes} == changed
    # 化名渲染一致
    assert sol.names_by_paragraph == [
        [sol.assignment[(p, a)] for a in row] for p, row in enumerate(rows)
    ]
    return cost


def assert_optimal(paragraphs, forbidden_pairs=(), known_links=(), change_cost=1):
    """allocate 结果与暴力最优一致，并完整复核约束。"""
    sol = allocate(paragraphs, forbidden_pairs, known_links, change_cost)
    validate_solution(sol, paragraphs, forbidden_pairs, known_links, change_cost)
    best, _ = brute_force_optimum(
        paragraphs, forbidden_pairs, known_links, change_cost
    )
    assert best is not None
    assert sol.total_cost == best, (
        f"allocate 成本 {sol.total_cost}，暴力最优 {best}"
    )
    return sol
