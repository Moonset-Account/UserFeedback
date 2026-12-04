"""Ownership/borrow analysis tests: accepted programs and rule violations."""

import unittest

from plugin_guard import (
    Acceptance,
    Rejection,
    analyze,
    analyze_source,
    parse_program,
)


def program(entry, slot_count, instructions):
    return {
        "entry": entry,
        "slot_count": slot_count,
        "instructions": instructions,
    }


def straight(*instructions):
    """Chain instructions whose next is the following id."""
    out = []
    for index, spec in enumerate(instructions):
        item = {"id": index}
        item.update(spec)
        if item["op"] != "exit":
            item["next"] = [index + 1]
        out.append(item)
    return program(0, len(out), out)


class AcceptTests(unittest.TestCase):
    def verdict(self, doc):
        return analyze_source(doc)

    def assert_accepted(self, doc):
        result = self.verdict(doc)
        self.assertIsInstance(result, Acceptance, msg=result.describe())
        return result

    def test_acquire_borrow_end_destroy_exit(self):
        doc = straight(
            {"op": "acquire", "handle": 7, "slot": 0},
            {"op": "borrow", "handle": 7, "slot": 1},
            {"op": "end_borrow", "handle": 7, "slot": 1},
            {"op": "destroy", "handle": 7},
            {"op": "exit"},
        )
        self.assert_accepted(doc)

    def test_move_without_borrow(self):
        doc = straight(
            {"op": "acquire", "handle": 7, "slot": 0},
            {"op": "move", "handle": 7, "to": 1},
            {"op": "move", "handle": 7, "to": 0},
            {"op": "destroy", "handle": 7},
            {"op": "exit"},
        )
        self.assert_accepted(doc)

    def test_move_slot_allows_later_acquire(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
            {"id": 1, "op": "move", "handle": 1, "to": 1, "next": [2]},
            {"id": 2, "op": "acquire", "handle": 2, "slot": 0, "next": [3]},
            {"id": 3, "op": "destroy", "handle": 2, "next": [4]},
            {"id": 4, "op": "destroy", "handle": 1, "next": [5]},
            {"id": 5, "op": "exit"},
        ])
        self.assert_accepted(doc)

    def test_branch_both_paths_clean(self):
        doc = program(0, 2, [
            {"id": 0, "op": "branch", "guard": True, "next": [1, 3]},
            {"id": 1, "op": "acquire", "handle": 5, "slot": 0, "next": [2]},
            {"id": 2, "op": "destroy", "handle": 5, "next": [6]},
            {"id": 3, "op": "acquire", "handle": 5, "slot": 0, "next": [4]},
            {"id": 4, "op": "move", "handle": 5, "to": 1, "next": [5]},
            {"id": 5, "op": "destroy", "handle": 5, "next": [6]},
            {"id": 6, "op": "exit"},
        ])
        self.assert_accepted(doc)

    def test_guard_value_is_irrelevant(self):
        # Same graph, opposite guard literal: identical (accepting) verdict.
        for guard in (True, False):
            doc = program(0, 2, [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "branch", "guard": guard, "next": [2, 3]},
                {"id": 2, "op": "destroy", "handle": 1, "next": [4]},
                {"id": 3, "op": "borrow", "handle": 1, "slot": 1, "next": [5]},
                {"id": 4, "op": "exit"},
                {"id": 5, "op": "end_borrow", "handle": 1, "slot": 1, "next": [6]},
                {"id": 6, "op": "destroy", "handle": 1, "next": [4]},
            ])
            self.assert_accepted(doc)

    def test_exception_edge_with_independent_cleanup(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 9, "slot": 0, "next": [1]},
            {"id": 1, "op": "branch", "guard": True, "next": [2, 5]},
            # normal path
            {"id": 2, "op": "borrow", "handle": 9, "slot": 1, "next": [3]},
            {"id": 3, "op": "end_borrow", "handle": 9, "slot": 1, "next": [4]},
            {"id": 4, "op": "destroy", "handle": 9, "next": [6]},
            # exception edge: independent cleanup entry
            {"id": 5, "op": "destroy", "handle": 9, "next": [6]},
            {"id": 6, "op": "exit"},
        ])
        self.assert_accepted(doc)

    def test_throw_into_cleanup_entry(self):
        doc = program(0, 1, [
            {"id": 0, "op": "acquire", "handle": 3, "slot": 0, "next": [1]},
            {"id": 1, "op": "throw", "next": [2]},
            {"id": 2, "op": "destroy", "handle": 3, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        self.assert_accepted(doc)

    def test_repeated_normal_acquire_release_loop_converges(self):
        doc = program(0, 1, [
            {"id": 0, "op": "jump", "next": [1]},
            {"id": 1, "op": "branch", "guard": True, "next": [2, 4]},
            {"id": 2, "op": "acquire", "handle": 2, "slot": 0, "next": [3]},
            {"id": 3, "op": "destroy", "handle": 2, "next": [1]},
            {"id": 4, "op": "exit"},
        ])
        result = self.assert_accepted(doc)
        self.assertEqual(result.reachable_instructions, frozenset({0, 1, 2, 3, 4}))

    def test_nested_loop_borrow_release_converges(self):
        doc = program(0, 3, [
            {"id": 0, "op": "jump", "next": [1]},
            {"id": 1, "op": "branch", "guard": True, "next": [2, 6]},
            {"id": 2, "op": "acquire", "handle": 4, "slot": 0, "next": [3]},
            {"id": 3, "op": "borrow", "handle": 4, "slot": 1, "next": [4]},
            {"id": 4, "op": "end_borrow", "handle": 4, "slot": 1, "next": [5]},
            {"id": 5, "op": "destroy", "handle": 4, "next": [1]},
            {"id": 6, "op": "exit"},
        ])
        self.assert_accepted(doc)

    def test_distinct_handles_in_distinct_slots(self):
        doc = straight(
            {"op": "acquire", "handle": 10, "slot": 0},
            {"op": "acquire", "handle": 11, "slot": 1},
            {"op": "destroy", "handle": 10},
            {"op": "destroy", "handle": 11},
            {"op": "exit"},
        )
        self.assert_accepted(doc)

    def test_reaching_one_of_several_exits_after_cleanup(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 21, "slot": 0, "next": [1]},
            {"id": 1, "op": "branch", "guard": True, "next": [2, 3]},
            {"id": 2, "op": "exit"},
            {"id": 3, "op": "destroy", "handle": 21, "next": [4]},
            {"id": 4, "op": "exit"},
        ])
        # Exit at 2 is reached with a live handle -> must be rejected.
        result = self.verdict(doc)
        self.assertIsInstance(result, Rejection)


class RejectRuleTests(unittest.TestCase):
    def reject(self, doc):
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection, msg=result.describe())
        return result

    def test_borrow_unowned(self):
        doc = straight(
            {"op": "borrow", "handle": 7, "slot": 0},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "borrow-requires-owned-handle")
        self.assertEqual(result.path, (0,))

    def test_destroy_unowned(self):
        doc = straight(
            {"op": "destroy", "handle": 7},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "destroy-requires-owned-handle")
        self.assertEqual(result.path, (0,))

    def test_move_unowned(self):
        doc = straight(
            {"op": "move", "handle": 7, "to": 1},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "move-source-handle-not-owned")
        self.assertEqual(result.path, (0,))

    def test_double_acquire(self):
        doc = straight(
            {"op": "acquire", "handle": 7, "slot": 0},
            {"op": "acquire", "handle": 7, "slot": 1},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "acquire-handle-already-owned")
        self.assertEqual(result.path, (0, 1))

    def test_acquire_into_occupied_slot(self):
        doc = straight(
            {"op": "acquire", "handle": 7, "slot": 0},
            {"op": "acquire", "handle": 8, "slot": 0},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "acquire-target-slot-occupied")
        self.assertEqual(result.path, (0, 1))

    def test_end_borrow_without_live_borrow(self):
        doc = straight(
            {"op": "end_borrow", "handle": 7, "slot": 0},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "end-borrow-requires-live-borrow")

    def test_end_borrow_wrong_slot(self):
        doc = program(0, 3, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "borrow", "handle": 7, "slot": 1, "next": [2]},
            {"id": 2, "op": "end_borrow", "handle": 7, "slot": 2, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        result = self.reject(doc)
        self.assertEqual(result.rule, "end-borrow-requires-live-borrow")
        self.assertEqual(result.path, (0, 1, 2))

    def test_move_while_borrowed(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "borrow", "handle": 7, "slot": 1, "next": [2]},
            {"id": 2, "op": "move", "handle": 7, "to": 0, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        result = self.reject(doc)
        self.assertEqual(result.rule, "move-forbidden-while-borrowed")
        self.assertEqual(result.path, (0, 1, 2))

    def test_destroy_while_borrowed(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "borrow", "handle": 7, "slot": 1, "next": [2]},
            {"id": 2, "op": "destroy", "handle": 7, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        result = self.reject(doc)
        self.assertEqual(result.rule, "destroy-forbidden-while-borrowed")
        self.assertEqual(result.path, (0, 1, 2))

    def test_exit_with_owned_handle(self):
        doc = straight(
            {"op": "acquire", "handle": 7, "slot": 0},
            {"op": "exit"},
        )
        result = self.reject(doc)
        self.assertEqual(result.rule, "exit-requires-all-borrows-and-ownership-settled")
        self.assertEqual(result.path, (0, 1))

    def test_exit_with_live_borrow(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "borrow", "handle": 7, "slot": 1, "next": [2]},
            {"id": 2, "op": "exit"},
        ])
        result = self.reject(doc)
        self.assertEqual(result.rule, "exit-requires-all-borrows-and-ownership-settled")
        self.assertEqual(result.path, (0, 1, 2))

    def test_borrow_into_occupied_slot(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "acquire", "handle": 8, "slot": 1, "next": [2]},
            {"id": 2, "op": "borrow", "handle": 7, "slot": 1, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        result = self.reject(doc)
        self.assertEqual(result.rule, "borrow-target-slot-occupied")

    def test_move_into_occupied_slot(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "acquire", "handle": 8, "slot": 1, "next": [2]},
            {"id": 2, "op": "move", "handle": 7, "to": 1, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        result = self.reject(doc)
        self.assertEqual(result.rule, "move-target-slot-occupied")

    def test_acquire_after_move_into_same_slot_is_fine(self):
        # Move vacates slot 0, so re-acquiring there is legal (not a violation).
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
            {"id": 1, "op": "move", "handle": 1, "to": 1, "next": [2]},
            {"id": 2, "op": "acquire", "handle": 2, "slot": 0, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        result = analyze_source(doc)
        self.assertEqual(result.rule, "exit-requires-all-borrows-and-ownership-settled")

    def test_borrow_alias_is_released_before_owner_destroyed(self):
        # Handler-style: borrow in slot 1, end_borrow there, then destroy owner.
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
            {"id": 1, "op": "borrow", "handle": 7, "slot": 1, "next": [2]},
            {"id": 2, "op": "destroy", "handle": 7, "next": [3]},
            {"id": 3, "op": "exit"},
        ])
        # destroy-while-borrowed fires before exit; the borrow is still live.
        result = self.reject(doc)
        self.assertEqual(result.rule, "destroy-forbidden-while-borrowed")


class ShortestPathTests(unittest.TestCase):
    def test_shortest_failing_path_wins(self):
        # A long path violates late; a short branch violates at instruction 3.
        doc = program(0, 4, [
            {"id": 0, "op": "branch", "guard": True, "next": [1, 5]},
            # long, legal path then bad exit
            {"id": 1, "op": "acquire", "handle": 1, "slot": 0, "next": [2]},
            {"id": 2, "op": "jump", "next": [9]},
            {"id": 9, "op": "jump", "next": [10]},
            {"id": 10, "op": "exit"},
            # short illegal path
            {"id": 5, "op": "borrow", "handle": 2, "slot": 1, "next": [6]},
            {"id": 6, "op": "exit"},
        ])
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        self.assertEqual(result.path, (0, 5))
        self.assertEqual(result.rule, "borrow-requires-owned-handle")

    def test_equal_length_paths_tie_break_lexicographically(self):
        # Two 2-step failing paths: 0->5 and 0->4; 4 sorts first.
        doc = program(0, 3, [
            {"id": 0, "op": "branch", "guard": True, "next": [4, 5]},
            {"id": 4, "op": "borrow", "handle": 1, "slot": 0, "next": [7]},
            {"id": 5, "op": "borrow", "handle": 2, "slot": 1, "next": [7]},
            {"id": 7, "op": "exit"},
        ])
        result = analyze_source(doc)
        self.assertEqual(result.path, (0, 4))

    def test_violation_reached_through_back_edge_is_reported(self):
        # The leak only exists after traversing the back edge 3 -> 1 and
        # re-acquiring; BFS finds that shortest failing path.
        doc = program(0, 2, [
            {"id": 0, "op": "jump", "next": [1]},
            {"id": 1, "op": "branch", "guard": True, "next": [2, 4]},
            {"id": 2, "op": "acquire", "handle": 8, "slot": 0, "next": [3]},
            {"id": 3, "op": "jump", "next": [1]},
            {"id": 4, "op": "exit"},
        ])
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        # Same-length failing paths exist (exit while owned at
        # 0->1->2->3->1->4); ties break on the smaller id sequence.
        self.assertEqual(result.path, (0, 1, 2, 3, 1, 2))
        self.assertEqual(result.rule, "acquire-handle-already-owned")

    def test_loop_with_leak_also_caught_at_exit(self):
        doc = program(0, 2, [
            {"id": 0, "op": "jump", "next": [1]},
            {"id": 1, "op": "branch", "guard": True, "next": [2, 9]},
            {"id": 2, "op": "acquire", "handle": 8, "slot": 0, "next": [3]},
            {"id": 3, "op": "jump", "next": [1]},
            {"id": 9, "op": "exit"},
        ])
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        # Path 0->1->9 exits with a free state, so it is clean; the failing
        # exit path must be longer and go through the back edge.
        self.assertNotEqual(result.path, (0, 1, 9))

    def test_error_edge_only_reachable_via_branch(self):
        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 3, "slot": 0, "next": [1]},
            {"id": 1, "op": "branch", "guard": False, "next": [2, 3]},
            {"id": 2, "op": "destroy", "handle": 3, "next": [4]},
            {"id": 3, "op": "move", "handle": 3, "to": 1, "next": [4]},
            {"id": 4, "op": "exit"},
        ])
        result = analyze_source(doc)
        self.assertIsInstance(result, Rejection)
        self.assertEqual(result.path, (0, 1, 3, 4))
        self.assertEqual(result.rule, "exit-requires-all-borrows-and-ownership-settled")


class AnalysisLimitTests(unittest.TestCase):
    def test_limit_fails_closed(self):
        from plugin_guard import AnalysisLimitError

        doc = program(0, 2, [
            {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
            {"id": 1, "op": "jump", "next": [2]},
            {"id": 2, "op": "exit"},
        ])
        with self.assertRaises(AnalysisLimitError):
            analyze(parse_program(doc), max_states=2)

    def test_invalid_max_states(self):
        with self.assertRaises(ValueError):
            analyze(parse_program(straight({"op": "exit"})), max_states=0)


if __name__ == "__main__":
    unittest.main()
