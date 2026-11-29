"""时序对拍：接管窗口前后签发票据混合时，求解器与暴力枚举一致。

运行：python3 scripts/temporal_crosscheck.py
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


def brute_best(tickets, requirements, history):
    resolved = {t.ticket_id: history.resolve_ticket(t) for t in tickets}

    def ok(group):
        if len({g.person for g in group}) != len(group):
            return False
        for a, b in itertools.combinations(group, 2):
            da, _, doma = resolved[a.ticket_id]
            db, _, domb = resolved[b.ticket_id]
            if da == db or doma & domb:
                return False
        return True

    best = None
    needed = sum(requirements.values())
    # 题面只要求满足门槛，因此最优方案恰好含 needed 张票。
    for group in itertools.combinations(tickets, needed):
        role_counts = {}
        for t in group:
            role_counts[t.role] = role_counts.get(t.role, 0) + 1
        if any(role_counts.get(role, 0) < need
               for role, need in requirements.items()):
            continue
        if not ok(group):
            continue
        cost = sum(t.cost for t in group)
        key = tuple(sorted(t.ticket_id for t in group))
        if best is None or (cost, key) < best:
            best = (cost, key)
    return best


def main():
    rng = random.Random(77)
    history = RelationshipHistory()
    for p, d, a in [("p1", "D1", "RA1"), ("p2", "D2", "RA2"),
                    ("p3", "D3", "RA3"), ("p4", "D4", "RA4")]:
        history.add_person_device(p, d)
        history.add_device_admin(d, a)
    # RA9 在 [100,200) 接管 RA1；RA2 常态归 RA4 管。
    history.add_takeover("RA9", "RA1", start=100, end=200)
    history.add_control_edge("RA2", "RA4")
    history.add_device_admin("D9", "RA9")
    history.add_person_device("p5", "D9")

    solver = WitnessSolver(history)
    times = [50, 150, 250]
    people = ["p1", "p2", "p3", "p4", "p5"]
    for trial in range(300):
        tickets = [
            WitnessTicket(
                ticket_id=f"t{i}",
                person=rng.choice(people),
                role=rng.choice(["guard", "auditor"]),
                cost=rng.randint(1, 4),
                issued_at=rng.choice(times),
            )
            for i in range(rng.randint(2, 8))
        ]
        requirements = {"guard": 1, "auditor": 1}
        plan = solver.solve(tickets, requirements)
        expected = brute_best(tickets, requirements, history)
        if expected is None:
            assert not plan.feasible, trial
            assert plan.satisfied_roles != ("auditor", "guard"), trial
        else:
            assert plan.feasible, trial
            assert (plan.total_cost, plan.ticket_ids) == (
                expected[0],
                expected[1],
            ), (trial, (plan.total_cost, plan.ticket_ids), expected)
    print("OK: 300 temporal random trials match brute force")


if __name__ == "__main__":
    main()
