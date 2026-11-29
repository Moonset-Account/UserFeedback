"""Example: two regions each look covered against a shared depot, jointly short.

Run with ``python3 examples/dual_count_demo.py`` from the repository root.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from spareparts_duty import (  # noqa: E402
    BorrowLink,
    Part,
    Qualification,
    Scenario,
    ServiceArea,
    ServiceWindow,
    Site,
    format_report,
    independent_coverage,
    ledger_claims_at,
    parts_on_hand_at,
    verify,
)


def build_scenario() -> Scenario:
    return Scenario(
        sites=(
            Site("depot", "central", x=0.0, y=0.0, is_depot=True),
            Site("north", "north", x=0.0, y=1.0),
            Site("south", "south", x=0.0, y=-1.0),
        ),
        parts=(
            Part(
                part_id="SP-1",
                home_site="depot",
                commissioned_at=0,
                lifetime_hours=500,
            ),
        ),
        receipts=(),
        borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
        areas=(
            ServiceArea("area-north", "north", required_parts=1, support_radius=2.0),
            ServiceArea("area-south", "south", required_parts=1, support_radius=2.0),
        ),
        windows=(
            ServiceWindow("night", start=1, end=9, area_ids=("area-north", "area-south")),
        ),
        qualifications=(Qualification("depot", "default"),),
    )


def main() -> int:
    scenario = build_scenario()
    report = verify(scenario)
    window = scenario.windows[0]

    print("== joint verification ==")
    print(format_report(report))
    print()
    print("== the trap: each area on its own ==")
    for area_id in window.area_ids:
        print(
            f"  {area_id} alone counts "
            f"{independent_coverage(scenario, window, area_id)}/"
            f"{scenario.area_map()[area_id].required_parts} usable parts"
        )
    print()
    print("== actual availability at t=1 ==")
    print("  on hand:", parts_on_hand_at(scenario, 1))
    print("  ledger :", ledger_claims_at(scenario, 1))
    print()
    print(
        "result: window is short, as intended by this demo "
        f"(fully_covered={report.fully_covered})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
