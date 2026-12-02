"""题面指定的两组合成数据集：含环、仅差一个键就能完全剥离。"""

import unittest

from staticdir import MissingKeyError, build_directory
from staticdir.graph import peel_hypergraph, peel_with_pivots

from tests._helpers import dataset_rule, load_dataset


class CyclicTwoComponentsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ds = load_dataset("cyclic_two_components.json")

    def test_every_vertex_has_degree_two(self):
        from collections import Counter

        degrees = Counter(v for triple in self.ds.triples for v in triple)
        self.assertEqual(len(degrees), 12)  # 两个 Pasch 各 6 个顶点
        self.assertTrue(all(deg == 2 for deg in degrees.values()))

    def test_full_graph_is_all_core(self):
        order, core = peel_hypergraph(self.ds.triples, self.ds.vertex_count)
        self.assertEqual(order, [])
        self.assertEqual(len(core), 8)

    def test_one_key_removal_still_leaves_one_cycle(self):
        # 两个互不相交的环：删一个键只摧毁一个 Pasch，另一个完整保留。
        for drop in range(8):
            sub = tuple(
                triple for i, triple in enumerate(self.ds.triples) if i != drop
            )
            _order, core = peel_hypergraph(sub, self.ds.vertex_count)
            self.assertEqual(len(core), 4)

    def test_build_uses_side_table_and_lookup_works(self):
        rule = dataset_rule(self.ds)
        result = build_directory(
            self.ds.entries, self.ds.vertex_count, [0], rule, side_capacity=8
        )
        directory = result.directory
        self.assertEqual(result.core_size, 8)
        self.assertEqual(len(directory), 8)
        for entry in self.ds.entries:
            self.assertEqual(directory.offset_of(entry.key), entry.offset)
        # 环核键全部走旁表命中。
        side_keys = {key for key, _ in directory.side_entries}
        self.assertEqual(side_keys, set(self.ds.keys))
        with self.assertRaises(MissingKeyError):
            directory.slot_of(b"not-in-archive")


class OneKeyFromPeelableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ds = load_dataset("one_key_from_peelable.json")

    def test_core_is_exactly_the_pasch(self):
        order, core = peel_hypergraph(self.ds.triples, self.ds.vertex_count)
        self.assertEqual(sorted(core), [0, 1, 2, 3])
        self.assertEqual(sorted(order), [4, 5])

    def test_removing_any_cycle_key_makes_graph_fully_peelable(self):
        for cycle_idx in range(4):
            sub = tuple(
                triple for i, triple in enumerate(self.ds.triples) if i != cycle_idx
            )
            order, pivots, _zero, core = peel_with_pivots(sub, self.ds.vertex_count)
            self.assertEqual(core, [], f"删除环键 {cycle_idx} 后应完全剥离")
            self.assertEqual(len(order), 5)

    def test_removing_leaf_key_does_not_remove_cycle(self):
        for leaf_idx in (4, 5):
            sub = tuple(
                triple for i, triple in enumerate(self.ds.triples) if i != leaf_idx
            )
            _order, core = peel_hypergraph(sub, self.ds.vertex_count)
            self.assertEqual(len(core), 4)

    def test_build_partitions_main_and_side_slots(self):
        rule = dataset_rule(self.ds)
        result = build_directory(
            self.ds.entries, self.ds.vertex_count, [0], rule, side_capacity=4
        )
        directory = result.directory
        self.assertEqual(result.core_size, 4)
        # 主表 2 槽 + 旁表 4 槽，恰好 6 个槽。
        self.assertEqual(len(directory.slots), 6)
        side_slots = {slot for _, slot in directory.side_entries}
        self.assertEqual(side_slots, {2, 3, 4, 5})
        main_slots = set(range(6)) - side_slots
        self.assertEqual(main_slots, {0, 1})
        for entry in self.ds.entries:
            self.assertEqual(directory.offset_of(entry.key), entry.offset)

    def test_capacity_one_below_core_fails(self):
        rule = dataset_rule(self.ds)
        with self.assertRaises(Exception):
            build_directory(
                self.ds.entries, self.ds.vertex_count, [0], rule, side_capacity=3
            )


if __name__ == "__main__":
    unittest.main()
