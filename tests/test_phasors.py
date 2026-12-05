"""Tests for phasor parsing and the input-given rotation matrix machinery."""

import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from cabinet_capacity.phasors import (  # noqa: E402
    PhasorError,
    RotationTable,
    apply_matrix,
    parse_matrix,
    parse_phasor,
    rotation_matrix,
    rms_from_orders,
    standard_order_matrices,
)


class TestPhasorParsing(unittest.TestCase):
    def test_scalar_and_pair_shapes(self):
        self.assertEqual(parse_phasor(12.5), complex(12.5, 0.0))
        self.assertEqual(parse_phasor([1.0, -2.0]), complex(1.0, -2.0))
        self.assertEqual(parse_phasor((0.0, 3.0)), complex(0.0, 3.0))
        self.assertEqual(parse_phasor({"re": 2.0, "im": 4.0}), complex(2.0, 4.0))
        self.assertEqual(parse_phasor({"re": 2.0}), complex(2.0, 0.0))

    def test_magnitude_angle_shapes(self):
        z = parse_phasor({"mag": 10.0, "deg": 90.0})
        self.assertAlmostEqual(z.real, 0.0, places=12)
        self.assertAlmostEqual(z.imag, 10.0, places=12)
        z2 = parse_phasor({"magnitude": 1.0, "angle_rad": math.pi / 2})
        self.assertAlmostEqual(z2.imag, 1.0, places=12)
        z3 = parse_phasor({"amplitude": 5.0})
        self.assertEqual(z3, complex(5.0, 0.0))

    def test_reject_bad_shapes_and_values(self):
        with self.assertRaises(PhasorError):
            parse_phasor(["only-one"])
        with self.assertRaises(PhasorError):
            parse_phasor({"nope": 1})
        with self.assertRaises(PhasorError):
            parse_phasor(True)
        with self.assertRaises(PhasorError):
            parse_phasor({"mag": -1.0, "deg": 0})
        with self.assertRaises(PhasorError):
            parse_phasor("1+2j")


class TestRotationMatrices(unittest.TestCase):
    def test_rotation_quarter_turn(self):
        m = rotation_matrix(math.pi / 2)
        z = apply_matrix(m, complex(1.0, 0.0))
        self.assertAlmostEqual(z.real, 0.0, places=12)
        self.assertAlmostEqual(z.imag, 1.0, places=12)
        z2 = apply_matrix(m, complex(0.0, 1.0))
        self.assertAlmostEqual(z2.real, -1.0, places=12)
        self.assertAlmostEqual(z2.imag, 0.0, places=12)

    def test_standard_120_degree_matrix(self):
        m = rotation_matrix(math.radians(-120.0))
        z = apply_matrix(m, complex(1.0, 0.0))
        self.assertAlmostEqual(z.real, -0.5, places=12)
        self.assertAlmostEqual(z.imag, -math.sqrt(3) / 2, places=12)

    def test_parse_matrix_validation(self):
        self.assertEqual(parse_matrix([[1, 0], [0, 1]]), ((1.0, 0.0), (0.0, 1.0)))
        with self.assertRaises(PhasorError):
            parse_matrix([[1, 0], [0]])
        with self.assertRaises(PhasorError):
            parse_matrix([[1, 0], [0, "x"]])

    def test_rotation_table_flat_and_per_order(self):
        table = RotationTable({
            "A": [[1, 0], [0, 1]],
            "B": {"1": rotation_matrix(math.radians(-120)),
                  "3": [[1, 0], [0, 1]]},
        }, phases=["A", "B", "C"])
        self.assertEqual(table.matrix_for("A", 9), ((1.0, 0.0), (0.0, 1.0)))
        z_b1 = apply_matrix(table.matrix_for("B", 1), 1 + 0j)
        self.assertAlmostEqual(z_b1.imag, -math.sqrt(3) / 2, places=10)
        # Per-order entry wins over any flat entry (none for B here).
        self.assertEqual(table.matrix_for("B", 3), ((1.0, 0.0), (0.0, 1.0)))
        with self.assertRaises(PhasorError):
            table.matrix_for("C", 1)

    def test_standard_order_matrices_triplen_identity(self):
        tables = standard_order_matrices({"A": 0.0, "B": -120.0, "C": 120.0}, [1, 3, 5, 9])
        for phase in ("A", "B", "C"):
            for order in (3, 9):
                m = tables[phase][order]
                z = apply_matrix(m, complex(1.0, 0.0))
                self.assertAlmostEqual(abs(z - 1 + 0j), 0.0, places=10,
                                      msg=f"{phase} h{order} should be identity")
        # h=1 B is the -120 degree rotation.
        z = apply_matrix(tables["B"][1], 1 + 0j)
        self.assertAlmostEqual(z.real, -0.5, places=10)
        self.assertAlmostEqual(z.imag, -math.sqrt(3) / 2, places=10)

    def test_rms_from_orders_is_sqrt_sum_squares(self):
        self.assertAlmostEqual(rms_from_orders({1: 3 + 4j}), 5.0)
        self.assertAlmostEqual(rms_from_orders({1: 3 + 0j, 3: 0 + 4j}), 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
