"""端到端冒烟演示：接管场景下求解见证集合并核验旧证据。

运行：python3 scripts/smoke_demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from witness_independence import (  # noqa: E402
    RelationshipHistory,
    WitnessSolver,
    WitnessTicket,
    evaluate_evidence,
)


def main() -> None:
    h = RelationshipHistory()
    h.add_person_device("alice", "D1")
    h.add_person_device("bob", "D2")
    h.add_person_device("carol", "D3")
    h.add_device_admin("D1", "RA1")
    h.add_device_admin("D2", "RA2")
    h.add_device_admin("D3", "RA9")
    h.add_control_edge("RA2", "RA1")
    h.add_takeover("RA9", "RA1", start=100, end=200)

    tickets = [
        WitnessTicket("T1", "alice", "guard", 5, issued_at=50),
        WitnessTicket("T2", "bob", "guard", 1, issued_at=50),
        WitnessTicket("T3", "carol", "auditor", 2, issued_at=50),
        WitnessTicket("T4", "alice", "auditor", 2, issued_at=150),
    ]
    plan = WitnessSolver(h).solve(tickets, {"guard": 1, "auditor": 1})
    print("feasible:", plan.feasible)
    print("selected:", plan.ticket_ids, "cost:", plan.total_cost)
    print("roles:", plan.satisfied_roles)
    for picked in plan.selected:
        print(
            "  ",
            picked.ticket.ticket_id,
            picked.ticket.person,
            picked.device,
            sorted(picked.control_domain),
        )

    # T4 在接管期间签发（域含 RA9），接管结束后核验其与 T3 的历史含义。
    ev = evaluate_evidence(
        h, tickets[3], as_of=250, reference_tickets=[tickets[2]]
    )
    print("independent:", ev.independent, "stale:", ev.stale)
    for note in ev.notes:
        print("  -", note)


if __name__ == "__main__":
    main()
