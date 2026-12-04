"""Model validation and construction tests."""

import unittest

import handwriting_order as hw


class StrokeTests(unittest.TestCase):
    def test_minimal(self):
        s = hw.Stroke("A", "w1")
        self.assertEqual(s.crossings, ())

    def test_crossings_coerced_to_tuple(self):
        s = hw.Stroke("A", "w1", ["X", "Y"])
        self.assertEqual(s.crossings, ("X", "Y"))

    def test_empty_id_rejected(self):
        with self.assertRaises(ValueError):
            hw.Stroke("", "w1")

    def test_empty_writer_rejected(self):
        with self.assertRaises(ValueError):
            hw.Stroke("A", "")

    def test_duplicate_crossing_on_stroke_rejected(self):
        with self.assertRaises(ValueError):
            hw.Stroke("A", "w1", ("X", "X"))


class CrossingTests(unittest.TestCase):
    def test_valid(self):
        c = hw.Crossing("X", "A", "B", "A")
        self.assertEqual(c.defer_cost, 0)

    def test_same_stroke_rejected(self):
        with self.assertRaises(ValueError):
            hw.Crossing("X", "A", "A", "A")

    def test_upper_must_be_one_of_pair(self):
        with self.assertRaises(ValueError):
            hw.Crossing("X", "A", "B", "C")

    def test_negative_cost_rejected(self):
        with self.assertRaises(ValueError):
            hw.Crossing("X", "A", "B", "A", -1)

    def test_bool_cost_rejected(self):
        with self.assertRaises(ValueError):
            hw.Crossing("X", "A", "B", "A", True)


class EventOrderTests(unittest.TestCase):
    def test_valid(self):
        o = hw.EventOrder("A", "up", "B", "down")
        self.assertEqual(o.before_event, "up")

    def test_bad_kind_rejected(self):
        with self.assertRaises(ValueError):
            hw.EventOrder("A", "down", "B", "pass")

    def test_pass_kind_rejected(self):
        with self.assertRaises(ValueError):
            hw.EventOrder("A", "pass", "B", "down")


class MarkTests(unittest.TestCase):
    def test_factories(self):
        self.assertEqual(hw.Mark.down("A").kind, "down")
        self.assertEqual(hw.Mark.up("A").kind, "up")
        self.assertEqual(hw.Mark.passage("A", "X").crossing, "X")

    def test_pass_requires_crossing(self):
        with self.assertRaises(ValueError):
            hw.Mark("pass", "A")

    def test_non_pass_forbids_crossing(self):
        with self.assertRaises(ValueError):
            hw.Mark("down", "A", "X")

    def test_event_mapping(self):
        self.assertEqual(hw.Mark.down("A").event(), ("down", "A"))
        self.assertEqual(hw.Mark.up("A").event(), ("up", "A"))
        self.assertEqual(hw.Mark.passage("A", "X").event(), ("pass", "A", "X"))


class ProblemValidationTests(unittest.TestCase):
    def _two_stroke_problem(self, **overrides):
        a = overrides.get("a", hw.Stroke("A", "w1", ("X",)))
        b = overrides.get("b", hw.Stroke("B", "w2", ("X",)))
        x = overrides.get(
            "x", hw.Crossing("X", "A", "B", "A")
        )
        return hw.Problem([a, b], [x], overrides.get("orders", ()))

    def test_valid_problem_passes(self):
        self._two_stroke_problem().validate()

    def test_no_strokes_rejected(self):
        with self.assertRaises(ValueError):
            hw.Problem([], []).validate()

    def test_duplicate_stroke_id(self):
        p = hw.Problem(
            [hw.Stroke("A", "w1"), hw.Stroke("A", "w2")], []
        )
        with self.assertRaises(ValueError):
            p.validate()

    def test_duplicate_crossing_id(self):
        x1 = hw.Crossing("X", "A", "B", "A")
        p = hw.Problem(
            [hw.Stroke("A", "w1", ("X",)), hw.Stroke("B", "w2", ("X",))],
            [x1, hw.Crossing("X", "A", "B", "B")],
        )
        with self.assertRaises(ValueError):
            p.validate()

    def test_crossing_missing_a_listing(self):
        a = hw.Stroke("A", "w1", ("X",))
        b = hw.Stroke("B", "w2", ())  # does not list X
        p = hw.Problem([a, b], [hw.Crossing("X", "A", "B", "A")])
        with self.assertRaises(ValueError):
            p.validate()

    def test_crossing_double_listed(self):
        # A and B each list a crossing "X" that is recorded twice.
        a = hw.Stroke("A", "w1", ("X",))
        b = hw.Stroke("B", "w2", ("X",))
        p = hw.Problem(
            [a, b],
            [hw.Crossing("X", "A", "B", "A"),
             hw.Crossing("X", "A", "B", "B")],
        )
        with self.assertRaises(ValueError):
            p.validate()

    def test_unknown_crossing_listed_by_stroke(self):
        a = hw.Stroke("A", "w1", ("X",))
        b = hw.Stroke("B", "w2", ("X",))
        p = hw.Problem([a, b], [])
        with self.assertRaises(ValueError):
            p.validate()

    def test_known_order_unknown_stroke(self):
        a = hw.Stroke("A", "w1")
        p = hw.Problem([a], [], [hw.EventOrder("A", "up", "Z", "down")])
        with self.assertRaises(ValueError):
            p.validate()


if __name__ == "__main__":
    unittest.main()
