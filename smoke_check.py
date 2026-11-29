"""Ad-hoc end-to-end smoke check (not part of the unittest suite)."""

from event_audit import EventGraph, audit


def main() -> None:
    # Two mutually exclusive branches: "ack" is safe, "none" is not.
    g = EventGraph()
    g.create("c", "r")
    g.register("reg", "r")
    g.cancel_request("req", "reg")
    g.cancel_ack("ack", "reg")
    g.destroy("d", "r")
    g.add_edge("c", "reg")
    g.add_edge("reg", "ack", condition="mode", branch="ack")
    g.add_edge("reg", "d", condition="mode", branch="none")
    g.add_edge("ack", "d")

    report = audit(g)
    print("overall safe:", report.safe)
    print("scenarios:", report.scenarios)
    for missing in report.violations:
        print(
            "missing:",
            missing.kind,
            "source:",
            missing.sources,
            "scenario:",
            missing.scenarios,
            "pending:",
            missing.pending_requests,
        )

    # Safe parent/child graph for contrast.
    g2 = EventGraph()
    g2.create("cp", "parent")
    g2.create("cc", "child", parent="parent")
    g2.barrier("bc", "child")
    g2.barrier("bp", "parent")
    g2.destroy("dc", "child")
    g2.destroy("dp", "parent")
    g2.link("cp", "cc", "bc", "dc", "bp", "dp")
    print("parent/child safe:", audit(g2).safe)


if __name__ == "__main__":
    main()
