"""Deterministic randomized checks against an independent brute-force model."""

from __future__ import annotations

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refconstraints import RefConstraints  # noqa: E402


def brute_count(parents, child_key):
    """Independent reference implementation of the matching rule."""
    if all(value is None for value in child_key):
        return -1
    total = 0
    for parent in parents:
        if len(parent) != len(child_key):
            continue
        if all(
            child is None or parent[i] == child
            for i, child in enumerate(child_key)
        ):
            total += 1
    return total


def brute_unsupported(parents, children):
    result = []
    for child in children:
        if all(value is None for value in child):
            continue
        if brute_count(parents, child) == 0:
            result.append(child)
    return sorted(result, key=repr)


VALUES = (None, 1, 2, "a", "b")


class RandomizedMatchingTests(unittest.TestCase):
    def test_support_counts_match_brute_force(self):
        rng = random.Random(2026)
        for _ in range(40):
            store = RefConstraints()
            parents = []
            for _ in range(rng.randint(0, 6)):
                key = (rng.choice(VALUES), rng.choice(VALUES))
                parents.append(key)
                store.add_parent(key)
            for _ in range(10):
                probe = (rng.choice(VALUES), rng.choice(VALUES))
                self.assertEqual(
                    store.support_count(probe),
                    brute_count(parents, probe),
                    msg="probe=%r parents=%r" % (probe, parents),
                )

    def test_unsupported_set_matches_brute_force(self):
        rng = random.Random(7)
        for _ in range(30):
            store = RefConstraints()
            parents = []
            children = []
            for _ in range(rng.randint(0, 5)):
                key = (rng.choice(VALUES), rng.choice(VALUES))
                parents.append(key)
                store.add_parent(key)
            for _ in range(rng.randint(0, 5)):
                key = (rng.choice(VALUES), rng.choice(VALUES))
                children.append(key)
                store.seed_child(key)
            expected = brute_unsupported(parents, children)
            actual = sorted((u.key for u in store.unsupported_children()), key=repr)
            self.assertEqual(actual, expected)


class RandomizedTransactionTests(unittest.TestCase):
    """Model-check one transaction against a plain list model."""

    def test_commit_is_all_or_nothing(self):
        rng = random.Random(99)
        for round_no in range(40):
            store = RefConstraints()
            model_parents = []          # list of (id, key)
            model_children = []         # list of (id, key)
            for _ in range(rng.randint(1, 5)):
                pid = store.add_parent((rng.choice(VALUES), rng.choice(VALUES)))
                model_parents.append(
                    [pid, store.parent_rows()[-1].key]
                )
            for _ in range(rng.randint(1, 4)):
                cid = store.seed_child((rng.choice(VALUES), rng.choice(VALUES)))
                model_children.append(
                    [cid, store.child_rows()[-1].key]
                )
            before = store.snapshot()

            tx = store.transaction()
            for _ in range(rng.randint(1, 5)):
                kind = rng.choice(["del", "add", "repoint"])
                if kind == "del" and model_parents:
                    index = rng.randrange(len(model_parents))
                    pid = model_parents.pop(index)[0]
                    tx.delete_parent(pid)
                elif kind == "add":
                    key = (rng.choice(VALUES), rng.choice(VALUES))
                    pid = tx.add_parent(key)
                    model_parents.append([pid, key])
                elif kind == "repoint" and model_children:
                    index = rng.randrange(len(model_children))
                    cid = model_children[index][0]
                    key = (rng.choice(VALUES), rng.choice(VALUES))
                    tx.update_child(cid, key)
                    model_children[index][1] = key

            if rng.random() < 0.5:
                tx.rollback()
                self.assertEqual(store.snapshot(), before,
                                 msg="round %d" % round_no)
                continue

            parent_keys = [key for _, key in model_parents]
            child_keys = [key for _, key in model_children]
            expected_bad = brute_unsupported(parent_keys, child_keys)
            result = tx.commit()

            if expected_bad:
                self.assertFalse(result.committed, msg="round %d" % round_no)
                self.assertEqual(
                    sorted((u.key for u in result.unsupported), key=repr),
                    expected_bad,
                    msg="round %d" % round_no,
                )
                # All-or-nothing: identical full state including ids.
                self.assertEqual(store.snapshot(), before,
                                 msg="round %d" % round_no)
            else:
                self.assertTrue(result.committed, msg="round %d" % round_no)
                self.assertEqual(
                    [row.key for row in store.parent_rows()],
                    parent_keys,
                    msg="round %d" % round_no,
                )
                self.assertEqual(
                    [row.key for row in store.child_rows()],
                    child_keys,
                    msg="round %d" % round_no,
                )


if __name__ == "__main__":
    unittest.main()
