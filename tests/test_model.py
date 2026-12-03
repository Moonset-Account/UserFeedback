"""Tests for the domain model: tables, carriers, bands, problem construction,
frequency ordering, mask/edge derivation, table replacement and JSON schema."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from line_configurator import (  # noqa: E402
    Band,
    Carrier,
    ConfigError,
    ConfigProblem,
    PowerTable,
)


class TestPowerTable(unittest.TestCase):
    def test_sequence_index_is_tier(self):
        t = PowerTable([0, 4, 9, 16])
        self.assertEqual(t.levels, (0, 1, 2, 3))
        self.assertEqual(t.power(2), 9)
        self.assertEqual(t.max_level, 3)
        self.assertEqual(t.next_level(1), 2)
        self.assertIsNone(t.next_level(3))
        self.assertEqual(t.previous_level(2), 1)

    def test_explicit_levels_sorted_and_mapping(self):
        t = PowerTable(mapping={3: 30, 0: 0, 1: 5, 2: 12})
        self.assertEqual(t.levels, (0, 1, 2, 3))
        self.assertEqual(t.powers, (0, 5, 12, 30))
        t2 = PowerTable(powers=[0, 5, 12, 30], levels=[0, 1, 2, 3])
        self.assertEqual(t, t2)

    def test_must_contain_zero_and_zero_power(self):
        with self.assertRaises(ConfigError):
            PowerTable(powers=[1, 2], levels=[1, 2])
        with self.assertRaises(ConfigError):
            PowerTable(powers=[1, 5])  # index 0 has nonzero power
        with self.assertRaises(ConfigError):
            PowerTable(powers=[0, -1])

    def test_length_mismatch_and_duplicate_levels(self):
        with self.assertRaises(ConfigError):
            PowerTable(powers=[0, 1], levels=[0])
        with self.assertRaises(ConfigError):
            PowerTable(powers=[0, 1, 2], levels=[0, 1, 1])

    def test_replace_tiers_and_segment(self):
        t = PowerTable(powers=[0, 2, 5, 9, 14])
        t2 = t.with_replaced_tiers({2: 6, 3: 10})
        self.assertEqual(t.power(2), 5)  # original immutable
        self.assertEqual(t2.power(2), 6)
        self.assertEqual(t2.power(3), 10)
        self.assertEqual(t2.power(1), 2)
        with self.assertRaises(ConfigError):
            t.with_replaced_tiers({9: 1})  # unknown tier

        t3 = t.with_replaced_segment(2, [7, 11, 18])
        self.assertEqual(t3.as_mapping(), {0: 0, 1: 2, 2: 7, 3: 11, 4: 18})
        with self.assertRaises(ConfigError):
            t.with_replaced_segment(2, [1, 2])  # wrong length

    def test_roundtrip_dict(self):
        t = PowerTable(mapping={0: 0, 2: 7, 5: 20})
        t4 = PowerTable.from_dict(t.to_dict())
        self.assertEqual(t4, t)


class TestBandResolution(unittest.TestCase):
    def setUp(self):
        self.carriers = [
            Carrier(frequency=f, table=PowerTable([0, 1]))
            for f in (100.0, 200.0, 300.0, 400.0)
        ]
        self.p = ConfigProblem(self.carriers, total_power=10, bands=[])

    def test_index_range_and_explicit_indices(self):
        b1 = Band("r", 5, start=1, end=3)
        self.assertEqual(b1.resolve_indices(self.p.frequencies, 4), (1, 2))
        b2 = Band("x", 5, indices=(3, 0, 0))
        self.assertEqual(b2.resolve_indices(self.p.frequencies, 4), (0, 3))
        with self.assertRaises(ConfigError):
            Band("bad", 5, indices=(9,)).resolve_indices(self.p.frequencies, 4)
        with self.assertRaises(ConfigError):
            Band("bad", 5, start=2, end=9).resolve_indices(self.p.frequencies, 4)

    def test_frequency_range_half_open(self):
        b = Band("f", 5, f_start=150, f_end=350)
        self.assertEqual(b.resolve_indices(self.p.frequencies, 4), (1, 2))
        b2 = Band("f2", 5, f_start=300)
        self.assertEqual(b2.resolve_indices(self.p.frequencies, 4), (2, 3))
        b3 = Band("f3", 5, f_end=200)
        self.assertEqual(b3.resolve_indices(self.p.frequencies, 4), (0,))

    def test_specification_mutual_exclusion_and_limit(self):
        with self.assertRaises(ConfigError):
            Band("both", 5, indices=(0,), start=0, end=1)
        with self.assertRaises(ConfigError):
            Band("neg", -1)
        with self.assertRaises(ConfigError):
            Band("order", 5, start=3, end=1)


class TestProblemConstruction(unittest.TestCase):
    def test_frequency_sorting_and_vector_order(self):
        # Input deliberately shuffled; vector order must be ascending frequency.
        carriers = [
            Carrier(frequency=300.0, table=PowerTable([0, 3])),
            Carrier(frequency=100.0, table=PowerTable([0, 1])),
            Carrier(frequency=200.0, table=PowerTable([0, 2])),
        ]
        p = ConfigProblem(carriers, total_power=10, max_level_diff=1)
        self.assertEqual(p.frequencies, (100.0, 200.0, 300.0))
        self.assertEqual(p.frequency_order, (1, 2, 0))  # original input positions
        self.assertEqual(p.carriers[0].table.power(1), 1)
        self.assertEqual(p.carriers[2].table.power(1), 3)

    def test_masked_positions_cut_edges(self):
        carriers = [Carrier(frequency=i, table=PowerTable([0, 1])) for i in range(4)]
        carriers[2] = Carrier(frequency=2, table=PowerTable([0, 1]), masked=True)
        p = ConfigProblem(carriers, total_power=10)
        self.assertEqual(p.masked_positions, (2,))
        # Edges (1,2) and (2,3) removed; edges (0,1) remains.
        self.assertEqual(p.active_edges, frozenset({(0, 1)}))
        self.assertEqual(p.neighbors[1], (0,))
        self.assertEqual(p.neighbors[3], ())

    def test_validation(self):
        t = PowerTable([0])
        with self.assertRaises(ConfigError):
            ConfigProblem([], total_power=1)
        with self.assertRaises(ConfigError):
            ConfigProblem([Carrier(1.0, t)], total_power=-1)
        with self.assertRaises(ConfigError):
            ConfigProblem([Carrier(1.0, t)], total_power=1, max_level_diff=-1)
        with self.assertRaises(ConfigError):
            ConfigProblem([Carrier(1.0, t)], total_power=1, max_level_diff=1.5)

    def test_with_table_replacement_immutability_and_recompute(self):
        p = ConfigProblem(
            [Carrier(frequency=i, table=PowerTable(powers=[0, 2, 5])) for i in range(3)],
            total_power=10,
        )
        p2 = p.with_table(1, PowerTable(powers=[0, 1, 1]))
        self.assertIsNot(p2, p)
        self.assertEqual(p.carriers[1].table.power(2), 5)  # old untouched
        self.assertEqual(p2.carriers[1].table.power(2), 1)
        p3 = p.with_table(0, [0, 9])  # plain sequence shorthand
        self.assertEqual(p3.carriers[0].table.levels, (0, 1))
        p4 = p.replace_table_segment(2, 1, [4, 8])
        self.assertEqual(p4.carriers[2].table.power(2), 8)
        with self.assertRaises(ConfigError):
            p.with_table(9, PowerTable([0]))

    def test_json_roundtrip(self):
        p = ConfigProblem(
            [
                Carrier(name="a", frequency=1.0, table=PowerTable(mapping={0: 0, 1: 2})),
                Carrier(name="b", frequency=2.0, table=PowerTable([0, 3, 7]), masked=True),
            ],
            total_power=12,
            max_level_diff=2,
            bands=[Band("low", 5, start=0, end=1), Band("high", 7, f_start=1.5)],
            name="roundtrip",
        )
        data = json.loads(json.dumps(p.to_dict()))
        p2 = ConfigProblem.from_dict(data)
        self.assertEqual(p2.name, "roundtrip")
        self.assertEqual(p2.n, 2)
        self.assertEqual(p2.max_level_diff, 2)
        self.assertEqual(p2.bands[0].resolve_indices(p2.frequencies, 2), (0,))
        self.assertEqual(p2.bands[1].resolve_indices(p2.frequencies, 2), (1,))
        self.assertEqual(p2.carriers[1].masked, True)
        self.assertEqual(p2.carriers[0].table, p.carriers[0].table)

    def test_json_file_via_load_helper(self):
        from line_configurator import load_problem

        p = ConfigProblem(
            [Carrier(frequency=0.0, table=PowerTable([0, 1]))], total_power=1
        )
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(p.to_dict(), fh)
            loaded = load_problem(path)
            self.assertEqual(loaded.total_power, 1)
            self.assertEqual(loaded.n, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
