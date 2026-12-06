"""Boundary, compression and width-selection tests for the license domain."""

import sys
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent
for _p in (str(_ROOT), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pseudonym_perm import (  # noqa: E402
    DEMO_HI,
    DEMO_LO,
    DEMO_RESERVED,
    DomainConfigurationError,
    LicenseDomain,
    NumberOutOfRangeError,
    ReservedNumberError,
    smallest_even_width,
)


class WidthSelectionTests(unittest.TestCase):
    def test_width_is_smallest_positive_even_fitting_all_ranks(self):
        cases = {
            1: 2,   # degenerate zero-bit half avoided
            2: 2,
            3: 2,   # 2^2 = 4 >= 3
            4: 2,
            5: 4,
            7: 4,
            8: 4,   # odd width 3 would fit but width must be even
            9: 4,
            16: 4,
            17: 6,  # width jump at 2^4 + 1
            64: 6,
            65: 8,
            1000: 10,
            1024: 10,
            1025: 12,
        }
        for m, expected_w in cases.items():
            with self.subTest(m=m):
                self.assertEqual(smallest_even_width(m), expected_w)
                w = smallest_even_width(m)
                self.assertEqual(w % 2, 0)
                self.assertGreaterEqual(2**w, m)
                if w > 2:
                    self.assertLess(2 ** (w - 2), m)

    def test_invalid_counts(self):
        for bad in (0, -1, 1.5, "7", True, False):
            with self.subTest(bad=bad):
                with self.assertRaises(DomainConfigurationError):
                    smallest_even_width(bad)


class DemoDomainTests(unittest.TestCase):
    def setUp(self):
        self.domain = LicenseDomain(DEMO_LO, DEMO_HI, DEMO_RESERVED)

    def test_demo_compression_matches_spec(self):
        self.assertEqual(DEMO_LO, 100)
        self.assertEqual(DEMO_HI, 109)
        self.assertEqual(self.domain.reserved, (100, 104, 108))
        self.assertEqual(
            self.domain.usable, (101, 102, 103, 105, 106, 107, 109)
        )
        self.assertEqual(self.domain.m, 7)
        self.assertEqual((self.domain.width, self.domain.half, self.domain.block_len), (4, 2, 1))

    def test_rank_bidirectional_bijection(self):
        expected_rank = {101: 0, 102: 1, 103: 2, 105: 3, 106: 4, 107: 5, 109: 6}
        for number, rank in expected_rank.items():
            with self.subTest(number=number):
                self.assertEqual(self.domain.rank_of(number), rank)
                self.assertEqual(self.domain.number_of_rank(rank), number)
        for rank in range(self.domain.m):
            self.assertEqual(
                self.domain.rank_of(self.domain.number_of_rank(rank)), rank
            )

    def test_reserved_numbers_have_no_rank(self):
        for reserved in DEMO_RESERVED:
            with self.subTest(reserved=reserved):
                self.assertTrue(self.domain.is_reserved(reserved))
                with self.assertRaises(ReservedNumberError) as ctx:
                    self.domain.rank_of(reserved, version="demo-small-v1")
                self.assertEqual(ctx.exception.number, reserved)
                self.assertEqual(ctx.exception.version, "demo-small-v1")

    def test_out_of_range_numbers(self):
        for bad in (99, 110, -1, 0, 1000):
            with self.subTest(bad=bad):
                self.assertFalse(self.domain.in_business_range(bad))
                with self.assertRaises(NumberOutOfRangeError) as ctx:
                    self.domain.rank_of(bad)
                self.assertEqual((ctx.exception.lo, ctx.exception.hi), (100, 109))

    def test_rank_bounds(self):
        with self.assertRaises(DomainConfigurationError):
            self.domain.number_of_rank(-1)
        with self.assertRaises(DomainConfigurationError):
            self.domain.number_of_rank(7)


class BoundaryAndInterleavingDomainTests(unittest.TestCase):
    def test_endpoints_reserved_together_and_separately(self):
        d = LicenseDomain(1, 8, reserved=(1, 8))
        self.assertEqual(d.usable, (2, 3, 4, 5, 6, 7))
        self.assertEqual(d.m, 6)
        self.assertEqual(d.width, 4)
        self.assertTrue(d.is_reserved(1))
        self.assertTrue(d.is_reserved(8))
        with self.assertRaises(ReservedNumberError):
            d.rank_of(1)
        with self.assertRaises(ReservedNumberError):
            d.rank_of(8)

    def test_interleaved_reserved_pattern(self):
        # Alternating reserved/usable across the whole range.
        d = LicenseDomain(0, 9, reserved=tuple(range(0, 10, 2)))
        self.assertEqual(d.usable, (1, 3, 5, 7, 9))
        self.assertEqual(d.m, 5)
        self.assertEqual(d.width, 4)
        self.assertEqual(
            [d.rank_of(n) for n in d.usable], [0, 1, 2, 3, 4]
        )

    def test_contiguous_reserved_block_in_middle(self):
        d = LicenseDomain(10, 20, reserved=(14, 15, 16))
        self.assertEqual(d.usable, (10, 11, 12, 13, 17, 18, 19, 20))
        self.assertEqual(d.m, 8)
        self.assertEqual(d.width, 4)
        # Boundary usable numbers map to edge ranks.
        self.assertEqual(d.rank_of(10), 0)
        self.assertEqual(d.rank_of(20), 7)

    def test_single_assignable_number(self):
        d = LicenseDomain(5, 5)
        self.assertEqual(d.usable, (5,))
        self.assertEqual(d.m, 1)
        self.assertEqual(d.width, 2)
        self.assertEqual(d.half, 1)
        self.assertEqual(d.rank_of(5), 0)
        self.assertEqual(d.number_of_rank(0), 5)

    def test_only_one_survivor_after_mass_reservation(self):
        d = LicenseDomain(0, 7, reserved=(0, 1, 2, 3, 4, 5, 6))
        self.assertEqual(d.usable, (7,))
        self.assertEqual(d.m, 1)

    def test_empty_reserved_is_normal_contiguous_range(self):
        d = LicenseDomain(1000, 1009, reserved=[])
        self.assertEqual(d.usable, tuple(range(1000, 1010)))
        self.assertEqual(d.m, 10)
        self.assertEqual(d.width, 4)

    def test_invalid_domain_configurations(self):
        with self.assertRaises(DomainConfigurationError):
            LicenseDomain(10, 9)
        with self.assertRaises(DomainConfigurationError):
            LicenseDomain(1, 10, reserved=(11,))
        with self.assertRaises(DomainConfigurationError):
            LicenseDomain(1, 3, reserved=(1, 2, 3))  # all reserved
        with self.assertRaises(DomainConfigurationError):
            LicenseDomain("1", 3)  # type: ignore[arg-type]

    def test_reserved_duplicates_are_deduped(self):
        d = LicenseDomain(0, 5, reserved=[2, 2, 2, 4])
        self.assertEqual(d.reserved, (2, 4))
        self.assertEqual(d.usable, (0, 1, 3, 5))


if __name__ == "__main__":
    unittest.main(verbosity=2)
