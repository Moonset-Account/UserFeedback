"""Interleaved / multi-handle / multi-borrow scenarios, and biased fuzzing.

These tests exercise what the problem statement calls ``交错`` (interleaving):
several handles live at once, several borrows outstanding at once, a borrow
of a handle rooted from a slot that was later moved, exception edges that
interleave with normal flow, and conditionals whose branches are explored
both ways.
"""

import random
import unittest

from plugin_guard import Acceptance, Rejection, analyze_source


class MultiHandleInterleavingTests(unittest.TestCase):
    def test_two_handles_borrowed_interleaved(self):
        doc = {
            "entry": 0,
            "slot_count": 4,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "acquire", "handle": 2, "slot": 1, "next": [2]},
                {"id": 2, "op": "borrow", "handle": 1, "slot": 2, "next": [3]},
                {"id": 3, "op": "borrow", "handle": 2, "slot": 3, "next": [4]},
                {"id": 4, "op": "end_borrow", "handle": 2, "slot": 3, "next": [5]},
                {"id": 5, "op": "end_borrow", "handle": 1, "slot": 2, "next": [6]},
                {"id": 6, "op": "destroy", "handle": 1, "next": [7]},
                {"id": 7, "op": "destroy", "handle": 2, "next": [8]},
                {"id": 8, "op": "exit"},
            ],
        }
        self.assertIsInstance(analyze_source(doc), Acceptance)

    def test_two_borrows_of_same_handle_at_once(self):
        # Two aliases of one handle can coexist; ending one keeps the other.
        doc = {
            "entry": 0,
            "slot_count": 3,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "borrow", "handle": 1, "slot": 1, "next": [2]},
                {"id": 2, "op": "borrow", "handle": 1, "slot": 2, "next": [3]},
                {"id": 3, "op": "end_borrow", "handle": 1, "slot": 1, "next": [4]},
                {"id": 4, "op": "destroy", "handle": 1, "next": [5]},
                {"id": 5, "op": "exit"},
            ],
        }
        # One alias still live at instruction 4 -> destroy forbidden.
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        self.assertEqual(result.rule, "destroy-forbidden-while-borrowed")
        self.assertEqual(result.path, (0, 1, 2, 3, 4))

    def test_move_then_borrow_at_new_slot(self):
        doc = {
            "entry": 0,
            "slot_count": 3,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "move", "handle": 1, "to": 1, "next": [2]},
                {"id": 2, "op": "borrow", "handle": 1, "slot": 2, "next": [3]},
                {"id": 3, "op": "end_borrow", "handle": 1, "slot": 2, "next": [4]},
                {"id": 4, "op": "destroy", "handle": 1, "next": [5]},
                {"id": 5, "op": "exit"},
            ],
        }
        self.assertIsInstance(analyze_source(doc), Acceptance)

    def test_branch_merges_states_with_different_ownership(self):
        # One branch acquires handle 1 into slot 0; the other leaves it free.
        # After the merge, borrowing handle 1 must be refused on one path.
        doc = {
            "entry": 0,
            "slot_count": 2,
            "instructions": [
                {"id": 0, "op": "branch", "guard": True, "next": [1, 2]},
                {"id": 1, "op": "acquire", "handle": 1, "slot": 0, "next": [2]},
                {"id": 2, "op": "destroy", "handle": 1, "next": [3]},
                {"id": 3, "op": "exit"},
            ],
        }
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        self.assertEqual(result.rule, "destroy-requires-owned-handle")
        self.assertEqual(result.path, (0, 2))

    def test_exception_edge_interleaved_with_normal_borrow(self):
        # Normal path borrows and is still borrowed when the exception edge
        # is taken from the *same* instruction; the cleanup entry must not
        # assume the borrow was released.
        doc = {
            "entry": 0,
            "slot_count": 2,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "borrow", "handle": 1, "slot": 1, "next": [2]},
                {"id": 2, "op": "throw", "next": [3]},
                {"id": 3, "op": "destroy", "handle": 1, "next": [4]},
                {"id": 4, "op": "exit"},
            ],
        }
        # throw carries the live borrow into cleanup -> destroy forbidden.
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        self.assertEqual(result.rule, "destroy-forbidden-while-borrowed")
        self.assertEqual(result.path, (0, 1, 2, 3))

    def test_cleanup_entry_reachable_from_two_callers(self):
        # Two branches both reach a shared cleanup entry with identical state.
        doc = {
            "entry": 0,
            "slot_count": 2,
            "instructions": [
                {"id": 0, "op": "branch", "guard": True, "next": [1, 2]},
                {"id": 1, "op": "acquire", "handle": 1, "slot": 0, "next": [3]},
                {"id": 2, "op": "acquire", "handle": 1, "slot": 0, "next": [3]},
                {"id": 3, "op": "destroy", "handle": 1, "next": [4]},
                {"id": 4, "op": "exit"},
            ],
        }
        self.assertIsInstance(analyze_source(doc), Acceptance)

    def test_slot_count_bound_exactly(self):
        # All slots occupied by distinct handles, then fully released.
        doc = {
            "entry": 0,
            "slot_count": 3,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "acquire", "handle": 2, "slot": 1, "next": [2]},
                {"id": 2, "op": "acquire", "handle": 3, "slot": 2, "next": [3]},
                {"id": 3, "op": "destroy", "handle": 2, "next": [4]},
                {"id": 4, "op": "destroy", "handle": 1, "next": [5]},
                {"id": 5, "op": "destroy", "handle": 3, "next": [6]},
                {"id": 6, "op": "exit"},
            ],
        }
        self.assertIsInstance(analyze_source(doc), Acceptance)

    def test_acquire_when_no_free_slot(self):
        doc = {
            "entry": 0,
            "slot_count": 1,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "acquire", "handle": 2, "slot": 0, "next": [2]},
                {"id": 2, "op": "exit"},
            ],
        }
        result = analyze_source(doc)
        self.assertEqual(result.rule, "acquire-target-slot-occupied")
        self.assertEqual(result.path, (0, 1))

    def test_borrow_when_no_free_slot(self):
        doc = {
            "entry": 0,
            "slot_count": 1,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "borrow", "handle": 1, "slot": 0, "next": [2]},
                {"id": 2, "op": "exit"},
            ],
        }
        result = analyze_source(doc)
        self.assertEqual(result.rule, "borrow-target-slot-occupied")

    def test_interleaved_loop_over_two_handles_converges(self):
        doc = {
            "entry": 2,
            "slot_count": 4,
            "instructions": [
                {"id": 2, "op": "acquire", "handle": 1, "slot": 0, "next": [3]},
                {"id": 3, "op": "acquire", "handle": 2, "slot": 1, "next": [4]},
                {"id": 4, "op": "borrow", "handle": 1, "slot": 2, "next": [5]},
                {"id": 5, "op": "borrow", "handle": 2, "slot": 3, "next": [6]},
                {"id": 6, "op": "end_borrow", "handle": 2, "slot": 3, "next": [7]},
                {"id": 7, "op": "end_borrow", "handle": 1, "slot": 2, "next": [8]},
                {"id": 8, "op": "destroy", "handle": 1, "next": [9]},
                {"id": 9, "op": "branch", "guard": False, "next": [10, 12]},
                {"id": 10, "op": "destroy", "handle": 2, "next": [11]},
                {"id": 11, "op": "jump", "next": [2]},
                {"id": 12, "op": "exit"},
            ],
        }
        # handle 2 is still owned when instruction 12 is reached -> reject.
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        self.assertEqual(result.rule, "exit-requires-all-borrows-and-ownership-settled")
        self.assertEqual(result.path, (2, 3, 4, 5, 6, 7, 8, 9, 12))


class BiasedFuzzTests(unittest.TestCase):
    """Fuzz with mostly well-typed sequences so accepted cases are common."""

    def test_fuzz_accepted_and_rejected_both_seen(self):
        from tests.test_oracle import oracle

        rng = random.Random(7)
        seen_accepted = 0
        seen_rejected = 0
        for _ in range(80):
            doc = make_biased_program(rng)
            try:
                has_v, _, _ = oracle(doc, max_depth=8, max_paths=50_000)
            except RuntimeError:
                continue
            verdict = analyze_source(doc)
            if has_v:
                self.assertIsInstance(verdict, Rejection)
                seen_rejected += 1
            else:
                self.assertIsInstance(
                    verdict, Acceptance, msg=f"unexpected reject: {verdict.describe()} {doc}"
                )
                seen_accepted += 1
        self.assertGreater(seen_accepted, 0)
        self.assertGreater(seen_rejected, 0)


def make_biased_program(rng):
    """Mostly-linear random program biased toward legal-looking sequences."""

    slot_count = 2
    handle = rng.choice([1, 2])
    n = rng.randint(2, 8)
    instructions = []
    for iid in range(n):
        choices = ["acquire", "borrow", "end_borrow", "destroy", "jump", "exit"]
        if rng.random() < 0.5:
            op = rng.choice(choices)
        else:
            op = "branch" if iid < n - 1 else "exit"
        item = {"id": iid, "op": op}
        if op == "acquire":
            item["handle"] = handle
            item["slot"] = rng.randrange(slot_count)
            item["next"] = [(iid + 1) % n]
        elif op == "borrow":
            item["handle"] = handle
            item["slot"] = rng.randrange(slot_count)
            item["next"] = [(iid + 1) % n]
        elif op == "end_borrow":
            item["handle"] = handle
            item["slot"] = rng.randrange(slot_count)
            item["next"] = [(iid + 1) % n]
        elif op == "destroy":
            item["handle"] = handle
            item["next"] = [(iid + 1) % n]
        elif op == "branch":
            a = (iid + 1) % n
            b = rng.randrange(n)
            item["next"] = [a, b] if a != b else [a, (a + 1) % n]
            item["guard"] = rng.choice([True, False])
        elif op == "jump":
            item["next"] = [rng.randrange(n)]
        elif op == "exit":
            pass
        instructions.append(item)
    if not any(i["op"] == "exit" for i in instructions):
        instructions[-1] = {"id": n - 1, "op": "exit"}
    return {"entry": 0, "slot_count": slot_count, "instructions": instructions}


if __name__ == "__main__":
    unittest.main()
