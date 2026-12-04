"""Run a built-in synthetic demonstration: ``python3 -m routepublish``.

Prints the published catalogue, the automatic per-ticket recheck result, the
privacy scan result and a sample safe route description.  This is a local
offline smoke/demo only; it performs no network access.
"""

from __future__ import annotations

import json

from . import synthetic
from .publisher import publish_network


def main() -> int:
    net = synthetic.build_campus_network()
    publication = publish_network(net)

    print("== Published connections (opaque ids, public stops/lines only) ==")
    for conn in publication.connections:
        print(
            f"  {conn.id}  {net.stop_name(conn.from_stop)} -> "
            f"{net.stop_name(conn.to_stop)}  lines={conn.first_line}/"
            f"{conn.last_line}  {conn.minutes:g} min  tickets="
            f"{','.join(sorted(conn.ticket_classes))}"
        )

    print("\n== Automatic per-ticket recheck (original vs public) ==")
    report = publication.report
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))

    print("\n== Privacy scan ==")
    print(json.dumps(publication.privacy.to_dict(), ensure_ascii=False, indent=2))

    print("== Sample safe plans ==")
    for ticket, src, dst in [
        ("STD", "P_GATE", "P_LIB"),
        ("VIP", "P_GATE", "P_STAD"),
        ("VIP", "P_MALL", "P_STAD"),
    ]:
        plan = publication.plan(ticket, src, dst)
        if plan is None:
            print(f"  [{ticket}] {src} -> {dst}: unreachable")
        else:
            print(f"  [{ticket}] {plan.description}")

    print(
        "\nRESULT:",
        "ALL CHECKS PASSED"
        if report.all_passed and publication.privacy.ok
        else "FAILURES PRESENT",
    )
    return 0 if report.all_passed and publication.privacy.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
