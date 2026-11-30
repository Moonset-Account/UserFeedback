"""End-to-end demonstration on synthetic data (not part of the test suite).

Run:  python3 demo.py
"""

from scopegroup import (
    CleanupDone,
    Created,
    ErrorTree,
    ExternalCancel,
    Raised,
    ScopeClosed,
    ScopeAggregator,
    aggregate_events,
    drain,
    reraise,
)


class NetworkError(Exception):
    pass


class ProtocolError(Exception):
    pass


def section(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def demo_interleaved():
    # Failure + cleanup failure + external cancel, events arriving out of
    # creation order; one error-free sibling is torn down internally.
    section("1. interleaved failure / cleanup failure / external cancel")
    net = NetworkError("connection reset")
    proto = ProtocolError("bad frame")
    cleanup_fail = RuntimeError("socket close failed")
    events = [
        Created("fetch", "root"),
        Created("parse", "root"),
        Created("watchdog", "root"),
        Created("idle", "root"),
        ExternalCancel("watchdog", cause="shutdown-42"),
        Raised("fetch", net),
        CleanupDone("fetch", error=cleanup_fail),
        Raised("parse", proto),
        CleanupDone("parse"),
        CleanupDone("watchdog"),
        CleanupDone("idle"),  # error free -> internally cancelled at close
    ]
    tree, agg = aggregate_events(events)
    print(tree)
    print("leaf order:", [type(e).__name__ for e in tree.leaves()])
    print("owner of cleanup error:", agg.owner_of(cleanup_fail))
    record = agg.internal_cancellation("idle")
    print("internal cancel of idle attributed to:",
          type(record.cause).__name__, record.cause)
    return tree


def demo_shared_cancel():
    # Same external cancel observed by scope and two children: one leaf only.
    section("2. one external cancellation root cause across scope + children")
    events = [
        Created("a", "root"),
        Created("b", "root"),
        ExternalCancel("root", cause="shutdown-42"),
        ExternalCancel("a", cause="shutdown-42"),
        ExternalCancel("b", cause="shutdown-42"),
        CleanupDone("a"),
        CleanupDone("b"),
    ]
    tree, _ = aggregate_events(events)
    print("tree:", repr(tree))
    leaf_count = 1 if not isinstance(tree, ErrorTree) else len(tree.leaves())
    print("leaf count:", leaf_count)


def demo_handler(tree):
    section("3. handler drains ProtocolError, remainder re-raised")
    remaining = drain(
        tree,
        lambda e: isinstance(e, ProtocolError),
        handler=lambda leaves: print("handled:", leaves),
    )
    print("remaining tree:")
    print(remaining)
    try:
        reraise(remaining)
    except ExceptionGroup as eg:
        print("raised ExceptionGroup with:",
              [type(e).__name__ for e in eg.exceptions])


def demo_incremental():
    section("4. incremental API, nested scope, empty wrapper pruned")
    aggregator = ScopeAggregator()
    aggregator.feed(Created("root", None, is_scope=True))
    aggregator.feed(Created("inner", "root", is_scope=True))
    aggregator.feed(Created("ok-task", "inner"))
    aggregator.feed(Created("lone", "root"))
    lone_err = ValueError("only one leaf overall")
    aggregator.feed(CleanupDone("ok-task"))
    aggregator.feed(ScopeClosed("inner"))   # inner subtree empty -> pruned
    aggregator.feed(Raised("lone", lone_err))
    aggregator.feed(CleanupDone("lone"))
    aggregator.feed(ScopeClosed("root"))
    result = aggregator.result()
    print("result is bare leaf:", result is lone_err)


def main():
    tree = demo_interleaved()
    demo_shared_cancel()
    demo_handler(tree)
    demo_incremental()


if __name__ == "__main__":
    main()
