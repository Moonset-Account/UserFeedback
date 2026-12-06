"""Cycle-walking correctness: full-domain bijections, traces, boundaries and
interleaved reserved patterns across many synthetic domains."""

import random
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
    PseudonymLibrary,
    feistel_inverse,
)
import reference_impl as ref  # noqa: E402


def make_library(specs):
    """specs: list of (version, lo, hi, reserved, key)."""
    lib = PseudonymLibrary()
    for version, lo, hi, reserved, key in specs:
        lib.add_version(version, lo=lo, hi=hi, reserved=reserved, key=key)
    return lib


class FullDomainBijectionTests(unittest.TestCase):
    def _assert_full_bijection(self, version, lo, hi, reserved, key):
        lib = make_library([(version, lo, hi, reserved, key)])
        cfg = lib.get_version(version)
        domain = cfg.domain
        usable_set = set(domain.usable)

        mappings = {}
        for number in domain.usable:
            pseudonym = lib.encode(version, number)
            # Output must stay inside the business range and never be reserved.
            self.assertIn(pseudonym, usable_set, f"{number} -> {pseudonym} 不在可分配集合")
            self.assertFalse(domain.is_reserved(pseudonym))
            # Reverse lookup in the same version recovers the exact number.
            self.assertEqual(lib.decode(version, pseudonym), number)
            mappings[number] = pseudonym

        # The induced mapping is a permutation of the assignable numbers.
        self.assertEqual(len(set(mappings.values())), domain.m)
        self.assertEqual(set(mappings.values()), usable_set)

        # And it must equal the independent reference walk, rank for rank.
        for rank, number in enumerate(domain.usable):
            expected_rank, expected_path = ref.ref_forward_walk(
                rank, domain.m, domain.width, key
            )
            self.assertEqual(
                lib.encode(version, number), domain.number_of_rank(expected_rank)
            )
            walk = lib.encode_walk(version, number)
            self.assertEqual(walk.path, expected_path)
            reverse = lib.decode_walk(version, mappings[number])
            pseudo_rank = domain.rank_of(mappings[number])
            rev_rank, rev_path = ref.ref_reverse_walk(
                pseudo_rank,
                domain.m,
                domain.width,
                key,
            )
            self.assertEqual(reverse.final, rev_rank)
            self.assertEqual(reverse.path, rev_path)

        return lib, cfg, mappings

    def test_demo_domain_with_interleaved_reserved(self):
        self._assert_full_bijection(
            DEMO_VERSION, 100, 109, DEMO_RESERVED, DEMO_KEY
        )

    def test_alternating_reserved_across_range(self):
        self._assert_full_bijection(
            "alt", 0, 9, tuple(range(0, 10, 2)), b"alt-key"
        )

    def test_both_endpoints_reserved(self):
        self._assert_full_bijection(
            "ends", 1, 8, (1, 8), b"ends-key"
        )

    def test_single_assignable_number(self):
        lib, cfg, mappings = self._assert_full_bijection(
            "one", 5, 5, (), b"one-key"
        )
        self.assertEqual(mappings, {5: 5})

    def test_single_survivor_among_many_reserved(self):
        self._assert_full_bijection(
            "survivor", 0, 7, tuple(range(0, 7)), b"surv-key"
        )

    def test_power_of_two_domain_m8_forced_even_width_w4(self):
        self._assert_full_bijection("m8", 0, 7, (), b"m8-key")

    def test_m16_width4(self):
        self._assert_full_bijection("m16", 0, 15, (), b"m16-key")

    def test_width_jump_m17_to_w6(self):
        self._assert_full_bijection("m17", 0, 16, (), b"m17-key")

    def test_m90_with_periodic_reserved(self):
        reserved = tuple(range(0, 100, 10))  # 0,10,...,90 -> M=90, W=8
        self._assert_full_bijection("m90", 0, 99, reserved, b"m90-key")

    def test_m1000_full_bijection(self):
        self._assert_full_bijection("m1000", 0, 999, (), b"m1000-key")


class WideBlockCycleWalkTests(unittest.TestCase):
    """h=9 -> 2-byte right-half blocks, width W=18; walk a sampled subset."""

    def test_sampled_ranks_match_reference_and_roundtrip(self):
        version, lo, hi, key = "wide", 0, 69999, b"wide-walk-key"
        lib = make_library([(version, lo, hi, (), key)])
        domain = lib.get_version(version).domain
        rng = random.Random(777)
        ranks = {0, 1, domain.m - 2, domain.m - 1, domain.m // 2}
        ranks.update(rng.randrange(domain.m) for _ in range(120))
        for rank in sorted(ranks):
            number = domain.number_of_rank(rank)
            pseudo = lib.encode(version, number)
            self.assertIn(pseudo, domain.usable)
            self.assertEqual(lib.decode(version, pseudo), number)
            exp_rank, exp_path = ref.ref_forward_walk(rank, domain.m, domain.width, key)
            self.assertEqual(lib.encode_walk(version, number).path, exp_path)
            self.assertEqual(pseudo, domain.number_of_rank(exp_rank))


class WalkTraceShapeTests(unittest.TestCase):
    def test_forward_trace_stops_at_first_domain_hit(self):
        lib = make_library([(DEMO_VERSION, 100, 109, DEMO_RESERVED, DEMO_KEY)])
        domain = lib.get_version(DEMO_VERSION).domain
        for number in domain.usable:
            result = lib.encode_walk(DEMO_VERSION, number)
            self.assertLess(result.final, domain.m)
            for word in result.path[:-1]:
                self.assertGreaterEqual(word, domain.m)
            # Every path word is a valid W-bit word.
            for word in result.path:
                self.assertLess(word, 1 << domain.width)

    def test_reverse_trace_is_exact_mirror(self):
        lib = make_library([(DEMO_VERSION, 100, 109, DEMO_RESERVED, DEMO_KEY)])
        domain = lib.get_version(DEMO_VERSION).domain
        golden = {101: 102, 102: 106, 103: 101, 105: 109,
                  106: 105, 107: 103, 109: 107}
        for original, expected_pseudo in golden.items():
            pseudo = lib.encode(DEMO_VERSION, original)
            self.assertEqual(pseudo, expected_pseudo)
            fwd = lib.encode_walk(DEMO_VERSION, original)
            rev = lib.decode_walk(DEMO_VERSION, pseudo)
            # Reverse path retraces the Feistel applications backwards.
            self.assertEqual(
                rev.path,
                tuple(
                    feistel_inverse(word, domain, DEMO_KEY)
                    for word in reversed(fwd.path)
                ),
            )
            self.assertEqual(rev.final, domain.rank_of(original))


class DeterminismAndKeySensitivityTests(unittest.TestCase):
    def test_same_config_is_deterministic(self):
        specs = [("v", 100, 109, DEMO_RESERVED, DEMO_KEY)]
        lib1 = make_library(specs)
        lib2 = make_library(specs)
        for n in (101, 102, 103, 105, 106, 107, 109):
            self.assertEqual(lib1.encode("v", n), lib2.encode("v", n))

    def test_different_key_changes_full_mapping(self):
        lib_a = make_library([("a", 0, 31, (), b"key-alpha")])
        lib_b = make_library([("b", 0, 31, (), b"key-beta")])
        map_a = {n: lib_a.encode("a", n) for n in range(32)}
        map_b = {n: lib_b.encode("b", n) for n in range(32)}
        self.assertNotEqual(map_a, map_b)
        # Both remain valid permutations of the same domain.
        self.assertEqual(set(map_a.values()), set(range(32)))
        self.assertEqual(set(map_b.values()), set(range(32)))

    def test_different_reserved_set_changes_rank_compression(self):
        lib_a = make_library([("a", 0, 9, (), b"same-key")])
        lib_b = make_library([("b", 0, 9, (0, 5), b"same-key")])
        # Number 1 exists in both domains but has rank 1 in A and rank 0 in B.
        self.assertNotEqual(lib_a.encode("a", 1), lib_b.encode("b", 1))
        self.assertEqual(set(lib_b.encode("b", n) for n in (1, 2, 3, 4, 6, 7, 8, 9)),
                         {1, 2, 3, 4, 6, 7, 8, 9})


if __name__ == "__main__":
    unittest.main(verbosity=2)
