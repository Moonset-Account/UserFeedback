"""Demo: one bulk delete removes the last two supports of a partial-key child.

Setup
-----
Parent relation table -- two alternatives support the same key group::

    (1, "a")   -- alternative A
    (1, "b")   -- alternative B

Child table::

    (1, None)    -- partial key: matches any (1, *) parent -> supported by A and B
    (None, None) -- all-empty key: satisfied immediately, never needs support

Each alternative deleted **alone**, checked against the initial table, leaves
``(1, None)`` with one remaining support, so that single deletion commits.
The transaction then deletes **both** alternatives in one ``delete_parents``
bulk call.  At commit time ``(1, None)`` has no support left, so the commit
returns that child as unsupported and the whole transaction rolls back -- the
parent rows, the child rows and the derived support relation are all restored
together.

Run with::

    python3 examples/demo_last_two_supports.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from refconstraints import RefConstraints, UnsupportedChildren  # noqa: E402


def build_store():
    """Fresh store in its initial state; ids are always 0, 1 and 0."""
    store = RefConstraints(key_columns=("grp", "alt"))
    alt_a = store.add_parent((1, "a"), {"kind": "alternative", "n": 1})
    alt_b = store.add_parent((1, "b"), {"kind": "alternative", "n": 2})
    child = store.add_child((1, None), {"name": "partial child"})
    return store, alt_a, alt_b, child


def revision(store):
    """Everything that must survive a rollback, as one comparable value."""
    return store.snapshot(), store.support_count((1, None))


def main() -> int:
    store, alt_a, alt_b, _child = build_store()
    initial = revision(store)

    print("initial parent rows :", store.parent_rows())
    print("initial child rows  :", store.child_rows())
    print("child (1, None)     :", store.explain((1, None)))
    print()

    # Each deletion on its own, checked against the *initial* table, passes.
    for name, parent_id in (("A", alt_a), ("B", alt_b)):
        probe = build_store()[0]
        probe_tx = probe.transaction()
        probe_tx.delete_parent(parent_id)
        remaining = probe_tx.support_count((1, None))
        result = probe_tx.commit()
        print(
            "initial-table check, delete %s alone -> %d support(s) left, "
            "commit=%s  (would pass)"
            % (name, remaining, result.committed)
        )
    print()

    # The real transaction deletes both alternatives in a single bulk call.
    tx = store.transaction()
    removed = tx.delete_parents([alt_a, alt_b])
    print("bulk delete removed :", [row.key for row in removed])
    print("supports left       :", tx.support_count((1, None)))
    result = tx.commit()
    print("commit              :", result)
    print("unsupported children:", [u.key for u in result.unsupported])
    print("rolled back?        :", revision(store) == initial)
    print("final parent rows   :", [row.key for row in store.parent_rows()])

    try:
        tx2 = store.transaction()
        tx2.delete_parents([alt_a, alt_b])
        tx2.commit_or_raise()
    except UnsupportedChildren as exc:
        print("commit_or_raise     : rejected ->", exc)

    # The demonstration succeeds when the bulk delete is rejected.
    return 0 if not result.committed and revision(store) == initial else 1


if __name__ == "__main__":
    raise SystemExit(main())
