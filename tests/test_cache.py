"""Tests for slice/set arithmetic and per-page footprints (synthetic data)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cache_placement.cache import CacheTopology, Footprint, SliceFormula, WitnessLine


def make_topology(line_size=8, sets_per_slice=16):
    """Two slices, 16 sets each, XOR masks over bits 1..3 of the line word.

    slice 0 set = line_word bits {1,2} (values 2,4);
    slice 1 set = bits {1,3} (values 2,8).
    Because line_word = addr >> line_bits, with line_size=8 these are
    physical address bits 4..6.
    """
    return CacheTopology(
        line_size=line_size,
        sets_per_slice=sets_per_slice,
        slices=(SliceFormula(0, (0b010, 0b100)),
                SliceFormula(1, (0b010, 0b1000))),
    )


class SetIndexTests(unittest.TestCase):
    def setUp(self):
        self.topo = make_topology()

    def test_xor_index_manual_values(self):
        # line_word = addr >> 3.
        # addr=0  -> word 0 -> both sets 0
        self.assertEqual(self.topo.set_index(0, 0), 0)
        self.assertEqual(self.topo.set_index(0, 1), 0)
        # addr=16 -> word 2: s0 = 2, s1 = 2
        self.assertEqual(self.topo.set_index(16, 0), 2)
        self.assertEqual(self.topo.set_index(16, 1), 2)
        # addr=24 -> word 3 (0b011): (3&2)^(3&4) = 2^0 = 2 on s0;
        #             s1 = (3&2)^(3&8) = 2^0 = 2
        self.assertEqual(self.topo.set_index(24, 0), 2)
        self.assertEqual(self.topo.set_index(24, 1), 2)
        # addr=32 -> word 4: s0 = 4, s1 = 0
        self.assertEqual(self.topo.set_index(32, 0), 4)
        self.assertEqual(self.topo.set_index(32, 1), 0)
        # addr=56 -> word 7 (0b111): s0 = (7&2)^(7&4) = 2^4 = 6;
        #             s1 = (7&2)^(7&8) = 2^0 = 2
        self.assertEqual(self.topo.set_index(56, 0), 6)
        self.assertEqual(self.topo.set_index(56, 1), 2)

    def test_unknown_slice(self):
        with self.assertRaises(KeyError):
            self.topo.set_index(0, 9)

    def test_negative_address_rejected(self):
        with self.assertRaises(ValueError):
            self.topo.set_index(-8, 0)

    def test_head_sets_cover_every_slice(self):
        heads = self.topo.head_sets(24)  # word 3
        self.assertEqual(heads, {0: 2, 1: 2})


class FootprintTests(unittest.TestCase):
    def setUp(self):
        self.topo = make_topology()

    def test_single_line_footprint(self):
        fp = self.topo.footprint(24, 8)  # word 3
        self.assertIsInstance(fp, Footprint)
        self.assertEqual(fp.by_slice[0], (2,))
        self.assertEqual(fp.by_slice[1], (2,))
        self.assertEqual(fp.pairs(), frozenset({(0, 2), (1, 2)}))

    def test_full_sweep_same_head_colour_footprints_can_diverge(self):
        # Bases 8 and 16 have different head sets, but the point of this test
        # is full-sweep arithmetic on multi-line pages.  Frames at 0 and 8
        # share the SAME head sets {0,0 on both slices} yet a 16 B frame at 0
        # stays on set 0 while one at 8 reaches set 2 on both slices.
        fp0 = self.topo.footprint(0, 16)   # words 0,1
        fp8 = self.topo.footprint(8, 16)   # words 1,2
        self.assertEqual(self.topo.head_sets(0), self.topo.head_sets(8))
        self.assertEqual(fp0.by_slice[0], (0,))
        self.assertEqual(fp8.by_slice[0], (0, 2))
        self.assertEqual(fp0.by_slice[1], (0,))
        self.assertEqual(fp8.by_slice[1], (0, 2))

    def test_disjoint_footprints(self):
        # base 16 word2 -> {(0,2),(1,2)}; base 32 word4 -> {(0,4),(1,0)}
        fp16 = self.topo.footprint(16, 8)
        fp32 = self.topo.footprint(32, 8)
        self.assertEqual(fp16.pairs() & fp32.pairs(), frozenset())

    def test_four_line_footprint(self):
        # base 0, size 32: words 0,1,2,3 -> s0 even sets 0,2; s1 sets 0,2
        fp = self.topo.footprint(0, 32)
        self.assertEqual(fp.by_slice[0], (0, 2))
        self.assertEqual(fp.by_slice[1], (0, 2))

    def test_sixteen_line_footprint_reaches_high_bit(self):
        # base 0, size 128: words 0..15.  Slice 1 uses bit3 (mask 8), so its
        # sets 8 and 10 (8 XOR the bit1 contribution) only appear at word >= 8.
        fp = self.topo.footprint(0, 128)
        self.assertEqual(fp.by_slice[0], (0, 2, 4, 6))
        self.assertEqual(fp.by_slice[1], (0, 2, 8, 10))

    def test_alignment_validation(self):
        with self.assertRaises(ValueError):
            self.topo.footprint(7, 8)
        with self.assertRaises(ValueError):
            self.topo.footprint(8, 7)


class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.topo = make_topology()

    def test_witness_lines_are_recheckable(self):
        # word2 (base16) {(0,2),(1,2)} vs word4 (base32) {(0,4),(1,0)}:
        # disjoint -> no witnesses.
        self.assertEqual(self.topo.witness_lines(16, 8, 32, 8), ())
        # word0 and word1 (base 0 and 8) both map to {0,0} on both slices:
        # two witnesses, one per slice.
        witnesses = self.topo.witness_lines(0, 8, 8, 8)
        self.assertEqual(len(witnesses), 2)
        for w in witnesses:
            self.assertIsInstance(w, WitnessLine)
            self.assertEqual(
                self.topo.set_index(w.address_a, w.slice_id), w.set_id)
            self.assertEqual(
                self.topo.set_index(w.address_b, w.slice_id), w.set_id)
        pairs = {(w.slice_id, w.set_id) for w in witnesses}
        self.assertEqual(pairs, {(0, 0), (1, 0)})
        addrs = {(w.address_a, w.address_b) for w in witnesses}
        self.assertEqual(addrs, {(0, 8)})


class TopologyValidationTests(unittest.TestCase):
    def test_power_of_two_required(self):
        with self.assertRaises(ValueError):
            CacheTopology(line_size=12, sets_per_slice=8,
                          slices=(SliceFormula(0, (1,)),))
        with self.assertRaises(ValueError):
            CacheTopology(line_size=8, sets_per_slice=6,
                          slices=(SliceFormula(0, (1,)),))

    def test_mask_out_of_range(self):
        # 8 sets -> index mask 7; mask value 8 exceeds it.
        with self.assertRaises(ValueError):
            CacheTopology(line_size=8, sets_per_slice=8,
                          slices=(SliceFormula(0, (8,)),))
        # 16 sets -> index mask 15; mask value 16 exceeds it.
        with self.assertRaises(ValueError):
            CacheTopology(line_size=8, sets_per_slice=16,
                          slices=(SliceFormula(0, (16,)),))

    def test_empty_masks_and_slices(self):
        with self.assertRaises(ValueError):
            SliceFormula(0, ())
        with self.assertRaises(ValueError):
            CacheTopology(line_size=8, sets_per_slice=8, slices=())

    def test_duplicate_slice_ids(self):
        with self.assertRaises(ValueError):
            CacheTopology(
                line_size=8, sets_per_slice=8,
                slices=(SliceFormula(0, (1,)), SliceFormula(0, (2,))))

    def test_negative_slice_id_and_zero_mask(self):
        with self.assertRaises(ValueError):
            SliceFormula(-1, (1,))
        with self.assertRaises(ValueError):
            SliceFormula(0, (0,))


if __name__ == "__main__":
    unittest.main()
