"""Tests for marker semantics, half-open boundaries and compilation."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_verify import (  # noqa: E402
    DistanceMarker,
    IntervalMarker,
    SpecError,
    TemplateProblem,
    marker_holds,
    problem_from_dict,
)
from privacy_verify.constraints import compile_marker  # noqa: E402
from privacy_verify.solver import find_witness  # noqa: E402


def projection_of(marker, bounds, sensitive=0):
    problem = TemplateProblem(
        n=len(bounds),
        bounds=tuple((lo, hi) for lo, hi in bounds),
        markers=(marker,),
        sensitive=sensitive,
    )
    rows = problem.all_rows()
    out = {}
    lo, hi = bounds[sensitive]
    for v in range(lo, hi + 1):
        w = find_witness(rows, problem.bounds, fixes={sensitive: v})
        if w is not None:
            out[v] = w
    return out


class IntervalBoundaryTests(unittest.TestCase):
    def test_half_open_left_inclusive_right_exclusive(self):
        m = IntervalMarker((1,), 0, 1)
        self.assertTrue(marker_holds(m, (0,)))
        self.assertFalse(marker_holds(m, (1,)))
        self.assertEqual(set(projection_of(m, [(0, 3)])), {0})

        m2 = IntervalMarker((1,), 0, 5)
        self.assertEqual(set(projection_of(m2, [(0, 9)])), {0, 1, 2, 3, 4})

    def test_negative_endpoints_and_weights(self):
        # -x in [0, 3)  <=>  -3 < x <= 0  <=>  x in {-2, -1, 0}
        m = IntervalMarker((-1,), 0, 3)
        self.assertEqual(set(projection_of(m, [(-10, 10)])), {-2, -1, 0})
        self.assertTrue(marker_holds(m, (-2,)))
        self.assertFalse(marker_holds(m, (1,)))
        self.assertFalse(marker_holds(m, (-3,)))

    def test_zero_weight_marker_is_constant_check(self):
        # weights all zero: the sum is always 0; interval containing 0 is tautology
        m = IntervalMarker((0, 0), -1, 1)
        proj = projection_of(m, [(0, 2), (0, 2)], sensitive=1)
        self.assertEqual(set(proj), {0, 1, 2})
        w = proj[2]
        self.assertEqual(w, (0, 2))

        # interval not containing the constant 0 is unsatisfiable
        bad = IntervalMarker((0, 0), 1, 2)
        self.assertEqual(projection_of(bad, [(0, 2), (0, 2)]), {})
        empty_interval = IntervalMarker((1,), 5, 3)  # reversed -> empty
        self.assertEqual(projection_of(empty_interval, [(0, 9)]), {})
        empty_same = IntervalMarker((1,), 2, 2)  # [2, 2) empty
        self.assertEqual(projection_of(empty_same, [(0, 9)]), {})

    def test_sparse_weight_mapping(self):
        m = IntervalMarker({1: 2, 3: -1}, 0, 4, n=4)
        self.assertEqual(m.weights, (0, 2, 0, -1))
        self.assertTrue(marker_holds(m, (9, 1, 9, 1)))  # 2 - 1 = 1
        self.assertFalse(marker_holds(m, (9, 3, 9, 0)))  # 6

    def test_compiled_rows_match_half_open_integer_meaning(self):
        m = IntervalMarker((2, -3), 1, 7, label="x")
        rows = compile_marker(m, 2, 0)
        self.assertEqual(len(rows), 2)
        # 1 <= 2x0 - 3x1 < 7  -> rows: (-2, 3) <= -1 and (2, -3) <= 6
        by_coeff = {tuple(r.coeffs): r.rhs for r in rows}
        self.assertEqual(by_coeff[(-2, 3)], -1)
        self.assertEqual(by_coeff[(2, -3)], 6)
        for x in [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1)]:
            expected = marker_holds(m, x)
            got = all(r.holds(x) for r in rows)
            self.assertEqual(got, expected, msg=f"x={x}")


class DistanceLinearizationTests(unittest.TestCase):
    def test_lt_equivalent_to_linear_bound(self):
        # A=(0,0), B=(10,10): dA < dB  <=>  20(x0+x1)-200 < 0 <=> sum <= 9
        d = DistanceMarker((0, 0), (10, 10), "lt")
        rows = compile_marker(d, 2, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].coeffs, (20, 20))
        self.assertEqual(rows[0].rhs, -1 - (-200))  # -1 - K, K=-200 -> 199
        self.assertTrue(rows[0].holds((9, 0)))
        self.assertFalse(rows[0].holds((10, 0)))
        proj = projection_of(d, [(0, 10), (0, 10)])
        self.assertEqual(set(proj), set(range(0, 10)))
        self.assertEqual(proj[9][1], 0)

    def test_equal_pins_midpoint_hyperplane(self):
        # A=(0,0), B=(4,0): equality <=> 8*x0 - 16 = 0 <=> x0 = 2
        d = DistanceMarker((0, 0), (4, 0), "eq")
        proj = projection_of(d, [(0, 9), (0, 9)], sensitive=0)
        self.assertEqual(set(proj), {2})
        self.assertEqual(proj[2][0], 2)
        # x1 is free
        self.assertIn(proj[2][1], range(0, 10))

    def test_le_and_strict_boundary_offsets(self):
        # A=(0,0), B=(4,0): dA <= dB <=> x0 <= 2 ; dA < dB <=> x0 <= 1
        le = DistanceMarker((0, 0), (4, 0), "le")
        lt = DistanceMarker((0, 0), (4, 0), "lt")
        self.assertEqual(set(projection_of(le, [(0, 9), (0, 9)])), {0, 1, 2})
        self.assertEqual(set(projection_of(lt, [(0, 9), (0, 9)])), {0, 1})

    def test_gt_ge_are_checked_against_raw_formula(self):
        rng_cases = [
            ((0, 0, 0), (3, 1, 2)),
            ((1, 2, 3), (5, 5, 5)),
            ((-2, 0), (2, 4)),
        ]
        for ca, cb in rng_cases:
            n = len(ca)
            for rel in ("lt", "le", "eq", "ge", "gt"):
                marker = DistanceMarker(ca, cb, rel)
                rows = compile_marker(marker, n, 0)
                for x in [tuple(i % 5 - 2 for i in range(n)), tuple(ca), tuple(cb),
                          tuple((ca[i] + cb[i]) // 2 for i in range(n))]:
                    raw = marker_holds(marker, x)
                    compiled = all(r.holds(x) for r in rows)
                    self.assertEqual(
                        raw, compiled,
                        msg=f"rel={rel} ca={ca} cb={cb} x={x} raw={raw} compiled={compiled}",
                    )

    def test_relation_aliases(self):
        for token in ("<", "smaller", "closer_a", "a_closer"):
            self.assertEqual(DistanceMarker((0,), (1,), token).relation, "lt")
        for token in ("=", "equal", "same"):
            self.assertEqual(DistanceMarker((0,), (1,), token).relation, "eq")
        with self.assertRaises(SpecError):
            DistanceMarker((0,), (1,), "between")

    def test_center_length_mismatch_rejected(self):
        with self.assertRaises(SpecError):
            DistanceMarker((0, 0), (1,), "lt")


class SpecParsingAndValidationTests(unittest.TestCase):
    def test_dict_roundtrip(self):
        spec = {
            "name": "json-scenario",
            "dimensions": 2,
            "bounds": [[0, 9], [-3, 3]],
            "sensitive": 1,
            "markers": [
                {"type": "interval", "weights": [1, -1], "lower": 0, "upper": 3, "label": "d"},
                {"type": "distance", "center_a": [0, 0], "center_b": [2, 2],
                 "relation": "eq", "label": "eqdist"},
            ],
        }
        p = problem_from_dict(spec)
        self.assertIsInstance(p, TemplateProblem)
        self.assertEqual(p.n, 2)
        self.assertEqual(p.sensitive, 1)
        self.assertEqual(p.markers[0].weights, (1, -1))
        self.assertEqual(p.markers[1].relation, "eq")
        self.assertEqual(p.marker_label(1), "eqdist")

    def test_unknown_marker_type(self):
        with self.assertRaises(SpecError):
            problem_from_dict({"dimensions": 1, "bounds": [[0, 1]], "sensitive": 0,
                               "markers": [{"type": "quantum", "x": 1}]})

    def test_dimension_limit_and_bad_index(self):
        base = {"bounds": [[0, 1]] * 11, "sensitive": 0, "markers": []}
        with self.assertRaises(SpecError):
            problem_from_dict({"dimensions": 11, **base})
        with self.assertRaises(SpecError):
            TemplateProblem(n=1, bounds=((0, 1),), markers=(), sensitive=1)
        with self.assertRaises(SpecError):
            TemplateProblem(n=2, bounds=((0, 1), (5, 4)), markers=(), sensitive=0)

    def test_marker_dimension_mismatch(self):
        with self.assertRaises(SpecError):
            TemplateProblem(
                n=2, bounds=((0, 9), (0, 9)),
                markers=(IntervalMarker((1,), 0, 1),), sensitive=0,
            )

    def test_empty_spec_requires_fields(self):
        with self.assertRaises(SpecError):
            problem_from_dict({})


if __name__ == "__main__":
    unittest.main(verbosity=2)
