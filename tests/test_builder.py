"""构建器测试：种子选择、旁表容量、槽位守恒、无解保留语义与参数校验。"""

import unittest

from staticdir.builder import (
    BuildResult,
    DirectoryEntry,
    NoFeasibleSeedError,
    build_directory,
)
from staticdir.persist import Directory, MissingKeyError

from tests._helpers import dataset_rule, load_dataset


def _entries(n: int, prefix: str = "k") -> list[DirectoryEntry]:
    return [
        DirectoryEntry(key=f"{prefix}-{i:03d}".encode(), offset=1000 + i * 17)
        for i in range(n)
    ]


class DatasetBuildTest(unittest.TestCase):
    """题面要求的两组数据：含环、仅差一个键即可完全剥离。"""

    def test_cyclic_two_components_has_full_core(self):
        ds = load_dataset("cyclic_two_components.json")
        rule = dataset_rule(ds)
        result = build_directory(
            ds.entries, ds.vertex_count, [42], rule, side_capacity=8
        )
        self.assertEqual(result.core_size, 8)
        self.assertEqual(len(result.directory.side_entries), 8)
        # 8 个对象恰好占 8 个槽，全部在旁表区。
        self.assertEqual(len(result.directory.slots), 8)
        self.assertEqual(
            {slot for _, slot in result.directory.side_entries},
            set(range(8)),
        )

    def test_cyclic_dataset_rejected_when_capacity_too_small(self):
        ds = load_dataset("cyclic_two_components.json")
        rule = dataset_rule(ds)
        with self.assertRaises(NoFeasibleSeedError):
            build_directory(ds.entries, ds.vertex_count, [42], rule, side_capacity=7)

    def test_one_key_from_peelable_dataset(self):
        ds = load_dataset("one_key_from_peelable.json")
        rule = dataset_rule(ds)
        result = build_directory(
            ds.entries, ds.vertex_count, [7], rule, side_capacity=4
        )
        self.assertEqual(result.core_size, 4)
        directory = result.directory
        # 6 个对象：2 个主表槽 + 4 个旁表槽，合计恰好 6。
        self.assertEqual(len(directory.slots), 6)
        self.assertEqual(len(directory.side_entries), 4)
        side_slots = {slot for _, slot in directory.side_entries}
        self.assertEqual(side_slots, {2, 3, 4, 5})
        # 全部收录键可查且偏移正确。
        for entry in ds.entries:
            self.assertEqual(directory.offset_of(entry.key), entry.offset)

    def test_removing_cycle_key_allows_full_peel_build(self):
        ds = load_dataset("one_key_from_peelable.json")
        # 删除环上任意一个键后，剩余 5 条边可完全剥离（旁表为 0）。
        from staticdir.graph import peel_with_pivots

        for cycle_idx in range(4):
            kept = tuple(
                triple for i, triple in enumerate(ds.triples) if i != cycle_idx
            )
            order, _pivots, _zero, core = peel_with_pivots(kept, ds.vertex_count)
            self.assertEqual(core, [])
            self.assertEqual(len(order), 5)

    def test_removing_leaf_key_keeps_core(self):
        ds = load_dataset("one_key_from_peelable.json")
        from staticdir.graph import peel_hypergraph

        for leaf_idx in (4, 5):
            kept = tuple(
                triple for i, triple in enumerate(ds.triples) if i != leaf_idx
            )
            _order, core = peel_hypergraph(kept, ds.vertex_count)
            self.assertEqual(len(core), 4)


class SeedSelectionTest(unittest.TestCase):
    def test_smallest_core_seed_wins(self):
        # 用两个固定规则模拟不同种子产生不同环核大小。
        entries = _entries(4)

        def small_core_rule(key, seed):
            # Pasch 构型，核为 4，但只对 seed=1 生效；其他种子给可剥离结构。
            if seed == 1:
                mapping = {
                    b"k-000": (0, 1, 2),
                    b"k-001": (0, 3, 4),
                    b"k-002": (1, 3, 5),
                    b"k-003": (2, 4, 5),
                }
                return mapping[key]
            peelable = (
                (0, 1, 2),
                (2, 3, 4),
                (4, 5, 6),
                (6, 7, 8),
            )
            return peelable[int(key[-3:])]

        # seed 顺序 1（核 4）再 2（核 0），最终应选 seed 2。
        result = build_directory(entries, 9, [1, 2], small_core_rule, side_capacity=8)
        self.assertEqual(result.seed, 2)
        self.assertEqual(result.core_size, 0)
        self.assertEqual(len(result.directory.side_entries), 0)

    def test_tie_keeps_earlier_seed(self):
        entries = _entries(2)

        def rule(key, seed):
            # 两个种子都产生可完全剥离的结构（核 0），应保留先出现的种子。
            return ((0, 1, 2), (2, 3, 4))[int(key[-3:])]

        result = build_directory(entries, 5, [11, 22], rule, side_capacity=0)
        self.assertEqual(result.seed, 11)

    def test_no_feasible_seed_preserves_old_directory_file(self, ):
        import os
        import tempfile

        from staticdir import load_directory, make_tripartite_rule, save_directory

        entries = _entries(12)
        rule = make_tripartite_rule(40)
        first = build_directory(entries, 40, list(range(8)), rule, side_capacity=12)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "catalog.bin")
            save_directory(path, first.directory)
            with open(path, "rb") as fh:
                before = fh.read()

            # 构造一组对所有种子都不可行的输入：固定规则生成 Pasch 核（核 4），
            # 而旁表容量只给 3，构建必须抛错且旧文件原样保留。
            ds_entries = _entries(4)

            def always_core_rule(key, seed):
                mapping = {
                    b"k-000": (0, 1, 2),
                    b"k-001": (0, 3, 4),
                    b"k-002": (1, 3, 5),
                    b"k-003": (2, 4, 5),
                }
                return mapping[key]

            with self.assertRaises(NoFeasibleSeedError):
                build_directory(
                    ds_entries, 6, list(range(8)), always_core_rule, side_capacity=3
                )
            with open(path, "rb") as fh:
                after = fh.read()
            self.assertEqual(before, after)
            reloaded = load_directory(path)
            self.assertEqual(reloaded.seed, first.seed)


class SlotConservationTest(unittest.TestCase):
    def test_total_slots_equal_key_count_for_builtin_rule(self):
        from staticdir import make_tripartite_rule

        entries = _entries(30)
        rule = make_tripartite_rule(70)
        result = build_directory(entries, 70, list(range(12)), rule, side_capacity=30)
        directory = result.directory
        self.assertIsInstance(result, BuildResult)
        self.assertIsInstance(directory, Directory)
        # 主表槽与旁表槽互斥且合计 n。
        side_slots = {slot for _, slot in directory.side_entries}
        self.assertEqual(len(directory.slots), len(entries))
        self.assertEqual(len(side_slots), result.core_size)
        self.assertTrue(side_slots.issubset(set(range(len(entries)))))
        stored_keys = [slot.key for slot in directory.slots]
        self.assertEqual(sorted(stored_keys), sorted(e.key for e in entries))
        # 每个键都能定位。
        for entry in entries:
            self.assertEqual(directory.offset_of(entry.key), entry.offset)


class LookupGuardTest(unittest.TestCase):
    def test_unknown_key_missing_even_if_slot_exists(self):
        from staticdir import make_tripartite_rule
        from staticdir.graph import UNASSIGNED

        entries = _entries(20)
        rule = make_tripartite_rule(50)
        directory = build_directory(
            entries, 50, list(range(6)), rule, side_capacity=20
        ).directory
        # 任意未收录键，即使 g 和算出某个合法槽，也必须因原键不符而缺失。
        for ghost in (b"ghost-1", b"ghost-2", b"k-020", b"\x00\x01"):
            with self.assertRaises(MissingKeyError):
                directory.slot_of(ghost)
            self.assertNotIn(ghost, directory)
        # 大规模探针：只挑三顶点都已赋值（必然算中某个槽）的未收录键，
        # 它们同样必须全部被槽中原键核对拒绝。
        rejected = 0
        probed = 0
        for i in range(5000):
            ghost = f"probe/{i}".encode()
            v0, v1, v2 = rule(ghost, directory.seed)
            gv = (directory.g_values[v0], directory.g_values[v1], directory.g_values[v2])
            if UNASSIGNED in gv:
                continue
            probed += 1
            slot_idx = sum(gv) % directory.n
            self.assertTrue(0 <= slot_idx < directory.n)
            with self.assertRaises(MissingKeyError):
                directory.slot_of(ghost)
            rejected += 1
        self.assertGreater(probed, 100)
        self.assertEqual(rejected, probed)
        # 收录键正常。
        self.assertIn(entries[0].key, directory)

    def test_empty_directory_lookup(self):
        from staticdir import make_tripartite_rule

        rule = make_tripartite_rule(6)
        result = build_directory([], 6, [1], rule, side_capacity=0)
        self.assertEqual(len(result.directory), 0)
        with self.assertRaises(MissingKeyError):
            result.directory.slot_of(b"anything")


class ValidationTest(unittest.TestCase):
    def test_duplicate_keys_rejected(self):
        entries = [
            DirectoryEntry(b"same", 0),
            DirectoryEntry(b"same", 1),
        ]
        from staticdir import make_tripartite_rule

        with self.assertRaises(ValueError):
            build_directory(entries, 9, [1], make_tripartite_rule(9), 0)

    def test_empty_seed_list_rejected(self):
        from staticdir import make_tripartite_rule

        with self.assertRaises(ValueError):
            build_directory(_entries(2), 6, [], make_tripartite_rule(6), 2)

    def test_bad_offset_rejected(self):
        from staticdir import make_tripartite_rule

        with self.assertRaises(ValueError):
            build_directory(
                [DirectoryEntry(b"k", 2**64)],
                6,
                [1],
                make_tripartite_rule(6),
                1,
            )

    def test_negative_capacity_rejected(self):
        from staticdir import make_tripartite_rule

        with self.assertRaises(ValueError):
            build_directory(
                _entries(2), 6, [1], make_tripartite_rule(6), -1
            )


if __name__ == "__main__":
    unittest.main()
