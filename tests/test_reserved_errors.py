"""Explicit, deterministic results for reserved / out-of-range inputs."""

import sys
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent
for _p in (str(_ROOT), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pseudonym_perm import (  # noqa: E402
    DEMO_KEY,
    DEMO_RESERVED,
    DEMO_VERSION,
    NumberOutOfRangeError,
    PseudonymError,
    PseudonymLibrary,
    ReservedNumberError,
)


class ReservedInputTests(unittest.TestCase):
    def setUp(self):
        self.lib = PseudonymLibrary()
        self.lib.add_version(
            DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY
        )

    def test_reserved_encode_raises_typed_error_with_context(self):
        for reserved in DEMO_RESERVED:
            with self.subTest(reserved=reserved):
                with self.assertRaises(ReservedNumberError) as ctx:
                    self.lib.encode(DEMO_VERSION, reserved)
                err = ctx.exception
                self.assertIsInstance(err, PseudonymError)
                self.assertEqual(err.number, reserved)
                self.assertEqual(err.version, DEMO_VERSION)
                self.assertIn(reserved, err.reserved)
                self.assertIn("保留号", str(err))

    def test_reserved_number_never_appears_as_pseudonym(self):
        produced = set()
        for number in range(100, 110):
            if number in DEMO_RESERVED:
                continue
            produced.add(self.lib.encode(DEMO_VERSION, number))
        self.assertTrue(produced.isdisjoint(DEMO_RESERVED))

    def test_decoding_a_reserved_pseudonym_is_rejected(self):
        # Reserved numbers are valid business-range integers but can never be
        # pseudonyms; the reverse lookup must give the same explicit result.
        for reserved in DEMO_RESERVED:
            with self.subTest(reserved=reserved):
                with self.assertRaises(ReservedNumberError) as ctx:
                    self.lib.decode(DEMO_VERSION, reserved)
                self.assertEqual(ctx.exception.number, reserved)

    def test_out_of_range_encode_and_decode(self):
        for bad in (99, 110, -5, 10**9):
            with self.subTest(bad=bad):
                with self.assertRaises(NumberOutOfRangeError) as ctx:
                    self.lib.encode(DEMO_VERSION, bad)
                self.assertEqual(ctx.exception.number, bad)
                self.assertEqual((ctx.exception.lo, ctx.exception.hi), (100, 109))
                with self.assertRaises(NumberOutOfRangeError):
                    self.lib.decode(DEMO_VERSION, bad)

    def test_non_integer_inputs(self):
        with self.assertRaises((NumberOutOfRangeError, PseudonymError, TypeError)):
            self.lib.encode(DEMO_VERSION, "101")  # type: ignore[arg-type]


class ReservedSemanticsAcrossVersions(unittest.TestCase):
    def test_reserved_set_is_version_scoped(self):
        lib = PseudonymLibrary()
        lib.add_version("v1", 0, 9, (0,), key=b"k1")
        lib.add_version("v2", 0, 9, (1,), key=b"k2")
        # 0 is reserved only in v1 ...
        with self.assertRaises(ReservedNumberError):
            lib.encode("v1", 0)
        # ... but is an ordinary assignable number in v2.
        self.assertIsInstance(lib.encode("v2", 0), int)
        # 1 is reserved only in v2.
        with self.assertRaises(ReservedNumberError):
            lib.encode("v2", 1)
        self.assertIsInstance(lib.encode("v1", 1), int)


if __name__ == "__main__":
    unittest.main(verbosity=2)
