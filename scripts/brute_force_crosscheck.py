"""对拍脚本：随机小实例上比较分支限界求解器与暴力枚举结果。

运行：python3 scripts/brute_force_crosscheck.py
"""

from __future__ import annotations

import itertools
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from witness_independence import (  # noqa: E402
    RelationshipHistory,
    WitnessSolver,
    WitnessTicket,
)


def brute_force(tickets, requirements, history):
    """枚举全部满足岗位席位的票组，按题面规则选最优；不可行给最大组合。"""
    resolved = {t.ticket_id: history.resolve_ticket(t) for t in tickets}

    def feasible_group(group):
        people = [g.person for g in group]
        if len(set(people)) != len(people):
            return False
        for a, b in itertools.combinations(group, 2):
            da, _, doma = resolved[a.ticket_id]
            db, _, domb = resolved[b.ticket_id]
            if da == db or doma & domb:
                return False
        return True

    roles = sorted(requirements)
    by_role = {r: [t for t in tickets if t.role == r] for r in roles}

    best = None  # (满足岗位数, -代价, 票号key 的反向比较)
    best_group = ()
    # 枚举岗位子集（大到小），每个子集枚举席位票的笛卡尔积。
    for size in range(len(roles), -1, -1):
        for combo in itertools.combinations(roles, size):
            pools = [by_role[r] for r in combo for _ in range(requirements[r])]
            if any(len(p) == 0 for p in pools):
                continue
            for picks in itertools.product(*pools):
                if len({t.ticket_id for t in picks}) != len(picks):
                    continue
                if not feasible_group(picks):
                    continue
                cost = sum(t.cost for t in picks)
                key = tuple(sorted(t.ticket_id for t in picks))
                candidate = (size, -cost, tuple(-x for x in key) if False else key)
                if best is None or (size, -cost) > (best[0], best[1]) or (
                    size == best[0] and cost == -best[1] and key < best[2]
                ):
                    best = (size, -cost, key)
                    best_group = picks
        if best is not None and best[0] == size:
            break
    return best_group


def main():
    rng = random.Random(20261130)
    history = RelationshipHistory()
    admins = [f"RA{i}" for i in range(5)]
    devices = [f"D{i}" for i in range(6)]
    people = [f"p{i}" for i in range(7)]
    for p, d in zip(people, devices + devices[:1]):
        history.add_person_device(p, d)
    for d, a in zip(devices, admins + admins[:1]):
        history.add_device_admin(d, a)
    # 随机分层边（保持无环：只能从小号指向大号）。
    for i in range(4):
        for j in range(i + 1, 5):
            if rng.random() < 0.35:
                history.add_control_edge(admins[i], admins[j])

    solver = WitnessSolver(history)
    roles = ["guard", "auditor"]
    trials = 400
    for trial in range(trials):
        n = rng.randint(1, 7)
        tickets = []
        for tid in range(n):
            tickets.append(
                WitnessTicket(
                    ticket_id=tid,
                    person=rng.choice(people),
                    role=rng.choice(roles),
                    cost=rng.randint(0, 5),
                    issued_at=100,
                )
            )
        requirements = {r: rng.randint(1, 2) for r in roles if rng.random() < 0.8}
        if not requirements:
            requirements = {"guard": 1}

        plan = solver.solve(tickets, requirements)
        expected = brute_force(tickets, requirements, history)
        expected_ids = tuple(sorted(t.ticket_id for t in expected))
        expected_cost = sum(t.cost for t in expected)
        expected_roles = tuple(
            sorted(
                r
                for r in requirements
                if sum(1 for t in expected if t.role == r) == requirements[r]
            )
        )
        assert plan.ticket_ids == expected_ids, (
            f"trial {trial}: ids {plan.ticket_ids} != {expected_ids}"
        )
        assert plan.total_cost == expected_cost, trial
        assert plan.satisfied_roles == expected_roles, (
            f"trial {trial}: roles {plan.satisfied_roles} != {expected_roles}"
        )
        assert plan.feasible == (len(expected_roles) == len(requirements)), trial
        if not plan.feasible:
            # 阻断域必须是已占用域的子集且非空（存在候选票时）。
            used_domains = set()
            for picked in plan.selected:
                used_domains.update(picked.control_domain)
            assert set(plan.blocking_domains) <= used_domains, trial

    print(f"OK: {trials} random trials match brute force")


if __name__ == "__main__":
    main()
