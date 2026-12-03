"""Shared synthetic fixtures for the grouped-cursor tests."""

from __future__ import annotations

from group_cursor import Filters, GroupA, GroupB, MasterRow, Predicate, TableStore


def score_at_least(minimum: int) -> Predicate:
    return Predicate(f"a.score>={minimum}", lambda row: row.score >= minimum)


def rank_at_least(minimum: int) -> Predicate:
    return Predicate(f"b.rank>={minimum}", lambda row: row.rank >= minimum)


def build_store(delay: float = 0.0) -> TableStore:
    """Master table with duplicate keys, empty children and mixed visibility.

    masters (physical pk -> business key):
        1 -> "shared"   2 -> "shared"   3 -> "only-a"
        4 -> "only-b"   5 -> "empty"    6 -> "mixed"
    """
    store = TableStore(delay=delay)
    store.insert_master(MasterRow(pk=1, key="shared", a=1, b=1))
    store.insert_master(MasterRow(pk=2, key="shared", a=1, b=1))
    store.insert_master(MasterRow(pk=3, key="only-a", a=1, b=None))
    store.insert_master(MasterRow(pk=4, key="only-b", a=None, b=1))
    store.insert_master(MasterRow(pk=5, key="empty", a=None, b=None))
    store.insert_master(MasterRow(pk=6, key="mixed", a=1, b=1))

    # A: master 1 visible, master 2 invisible (low score), master 3 visible,
    #    master 6 visible rows on both sides of the threshold.
    store.insert_group_a(GroupA(1, 101, "alice", 5))
    store.insert_group_a(GroupA(1, 102, "bob", 2))
    store.insert_group_a(GroupA(2, 103, "carol", 1))
    store.insert_group_a(GroupA(2, 104, "dave", 0))
    store.insert_group_a(GroupA(3, 105, "erin", 7))
    store.insert_group_a(GroupA(6, 106, "frank", 6))
    store.insert_group_a(GroupA(6, 107, "gina", 1))

    # B: master 1 visible, master 4 visible, master 6 one visible.
    store.insert_group_b(GroupB(1, 201, "red", 4))
    store.insert_group_b(GroupB(1, 202, "blue", 1))
    store.insert_group_b(GroupB(4, 203, "green", 9))
    store.insert_group_b(GroupB(6, 204, "black", 2))
    store.insert_group_b(GroupB(6, 205, "white", 0))
    store.insert_group_b(GroupB(6, 206, "grey", 3))
    return store


def both_filters(store_unused=None) -> Filters:
    """A requires score>=2, B requires rank>=2; both tables mandatory."""

    return Filters(a=score_at_least(2), b=rank_at_least(2))


def a_only() -> Filters:
    return Filters(a=score_at_least(2), b=None)


def b_only() -> Filters:
    """Table A optional, table B mandatory (rank>=2)."""

    return Filters(a=None, b=rank_at_least(2))
