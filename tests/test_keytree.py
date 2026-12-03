"""keytree 的单元测试：全部使用本地合成数据。"""

import unittest

from keytree import (
    Export,
    KeyArchive,
    Node,
    child_seed,
    cover_interval,
    derive_seed,
    merge_exports,
    record_key_from_leaf,
)


def assert_cover_clean(testcase, export, forgotten_intervals):
    """导出物中任一节点都不得覆盖已遗忘的叶。"""
    for node in export.nodes:
        lo, hi = node.range(export.width)
        for flo, fhi in forgotten_intervals:
            testcase.assertTrue(
                hi < flo or lo > fhi,
                f"node (depth={node.depth}, prefix={node.prefix}) "
                f"covers forgotten leaf in [{flo}, {fhi}]",
            )


def assert_keys_match(testcase, archive, export, rids):
    for rid in rids:
        testcase.assertTrue(export.readable(rid))
        testcase.assertEqual(archive.record_key(rid), export.record_key(rid))


def assert_forgotten(testcase, export, rids):
    for rid in rids:
        testcase.assertFalse(export.readable(rid))
        with testcase.assertRaises(KeyError):
            export.record_key(rid)


class DerivationTest(unittest.TestCase):
    def test_child_labels_differ_and_deterministic(self):
        seed = b"\x42" * 32
        left = child_seed(seed, 0)
        right = child_seed(seed, 1)
        self.assertNotEqual(left, right)
        self.assertEqual(left, child_seed(seed, 0))
        self.assertEqual(right, child_seed(seed, 1))
        self.assertEqual(32, len(left))
        with self.assertRaises(ValueError):
            child_seed(seed, 2)

    def test_record_key_label_separated(self):
        leaf = b"\x07" * 32
        self.assertNotEqual(record_key_from_leaf(leaf), leaf)
        self.assertNotEqual(record_key_from_leaf(leaf), child_seed(leaf, 0))

    def test_derive_seed_matches_bit_by_bit(self):
        root = b"\x99" * 32
        # prefix 0b101, depth 3 == 右、左、右
        expect = child_seed(child_seed(child_seed(root, 1), 0), 1)
        self.assertEqual(expect, derive_seed(root, 0b101, 3))
        self.assertEqual(root, derive_seed(root, 0, 0))


class CoverTest(unittest.TestCase):
    def test_cover_whole_space_is_root_only(self):
        self.assertEqual([(0, 0)], cover_interval(0, 15, 4))

    def test_cover_single_leaf(self):
        self.assertEqual([(4, 7)], cover_interval(7, 7, 4))

    def test_cover_decomposition_exact_and_disjoint(self):
        # 枚举小宽度下所有闭区间，验证分解恰好不重不漏地覆盖原区间
        width = 5
        for lo in range(1 << width):
            for hi in range(lo, 1 << width):
                covered = []
                for depth, prefix in cover_interval(lo, hi, width):
                    span = 1 << (width - depth)
                    covered.extend(
                        range(prefix * span, (prefix + 1) * span)
                    )
                self.assertEqual(list(range(lo, hi + 1)), covered)


class ForgetTest(unittest.TestCase):
    def setUp(self):
        self.width = 4
        self.archive = KeyArchive(self.width, root_seed=b"\x11" * 32)
        self.all_ids = list(range(1 << self.width))
        # 遗忘前记录全部旧密钥，用于逐叶核对
        self.old_keys = {i: self.archive.record_key(i) for i in self.all_ids}

    def check_export(self, export, forgotten_ids):
        forgotten_ids = set(forgotten_ids)
        readable = [i for i in self.all_ids if i not in forgotten_ids]
        for i in readable:
            self.assertEqual(self.old_keys[i], export.record_key(i))
        assert_forgotten(self, export, sorted(forgotten_ids))
        assert_cover_clean(self, export, self.archive.forgotten)

    def test_no_forget_single_root_node(self):
        export = self.archive.export()
        self.assertEqual(1, len(export))
        self.assertEqual((0, 0), (export.nodes[0].depth, export.nodes[0].prefix))
        self.check_export(export, [])

    def test_forget_single_id(self):
        self.archive.forget(7)
        self.assertEqual(((7, 7),), self.archive.forgotten)
        self.check_export(self.archive.export(), [7])

    def test_forget_closed_interval(self):
        self.archive.forget(3, 10)
        self.check_export(self.archive.export(), list(range(3, 11)))

    def test_forget_overlapping_batch(self):
        # 同批多次请求允许交叠
        self.archive.forget(2, 6)
        self.archive.forget(4, 9)
        self.archive.forget(8, 12)
        self.archive.forget(5, 5)
        self.assertEqual(((2, 12),), self.archive.forgotten)
        self.check_export(self.archive.export(), list(range(2, 13)))

    def test_forget_adjacent_intervals_merge(self):
        self.archive.forget(2, 4)
        self.archive.forget(5, 7)
        self.assertEqual(((2, 7),), self.archive.forgotten)
        self.check_export(self.archive.export(), list(range(2, 8)))

    def test_forget_boundaries(self):
        self.archive.forget(0, 0)          # 最小编号
        self.archive.forget(15, 15)        # 最大编号
        self.check_export(self.archive.export(), [0, 15])

    def test_forget_everything_gives_empty_export(self):
        self.archive.forget(0, 15)
        export = self.archive.export()
        self.assertEqual(0, len(export))
        assert_forgotten(self, export, self.all_ids)

    def test_forget_out_of_range_rejected(self):
        for args in [(-1, 3), (0, 16), (16, 16), (9, 4)]:
            with self.assertRaises(ValueError):
                self.archive.forget(*args)
        with self.assertRaises(ValueError):
            KeyArchive(0)

    def test_export_serialization_roundtrip(self):
        self.archive.forget(3, 10)
        export = self.archive.export()
        clone = Export.from_dict(export.to_dict())
        self.assertEqual(export.to_dict(), clone.to_dict())
        self.check_export(clone, list(range(3, 11)))


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.width = 5
        self.root = b"\x5a" * 32
        self.all_ids = list(range(1 << self.width))
        self.reference = KeyArchive(self.width, root_seed=self.root)

    def make_export(self, forgets):
        archive = KeyArchive(self.width, root_seed=self.root)
        for lo, hi in forgets:
            archive.forget(lo, hi)
        return archive.export(), archive.forgotten

    def check_merge(self, forgets_a, forgets_b):
        exp_a, forgotten_a = self.make_export(forgets_a)
        exp_b, forgotten_b = self.make_export(forgets_b)
        merged = merge_exports(exp_a, exp_b)

        forgotten_ids = set()
        for lo, hi in list(forgotten_a) + list(forgotten_b):
            forgotten_ids.update(range(lo, hi + 1))
        readable = [i for i in self.all_ids if i not in forgotten_ids]

        # 只保留两边都可读的编号，且密钥与原始归档一致
        for i in readable:
            self.assertTrue(merged.readable(i), i)
            self.assertEqual(self.reference.record_key(i), merged.record_key(i))
        assert_forgotten(self, merged, sorted(forgotten_ids))

        # 不得恢复已丢弃的祖先：任一节点都不覆盖任一方已遗忘的叶
        assert_cover_clean(self, merged, list(forgotten_a) + list(forgotten_b))
        return merged

    def test_merge_disjoint_forgets(self):
        merged = self.check_merge([(3, 5)], [(9, 9), (20, 23)])
        # 根节点在两边都已被丢弃，合并结果不得恢复它
        self.assertFalse(any(n.depth == 0 for n in merged.nodes))

    def test_merge_overlapping_forgets(self):
        self.check_merge([(4, 10), (28, 28)], [(7, 15)])

    def test_merge_one_side_clean(self):
        self.check_merge([], [(0, 31)])

    def test_merge_both_forgot_everything(self):
        merged = self.check_merge([(0, 31)], [(0, 31)])
        self.assertEqual(0, len(merged))

    def test_merge_is_symmetric_in_coverage(self):
        exp_a, _ = self.make_export([(1, 4)])
        exp_b, _ = self.make_export([(6, 7), (30, 31)])
        ab = merge_exports(exp_a, exp_b)
        ba = merge_exports(exp_b, exp_a)
        self.assertEqual(ab.covered_intervals(), ba.covered_intervals())
        for i in self.all_ids:
            if ab.readable(i):
                self.assertEqual(ab.record_key(i), ba.record_key(i))

    def test_merge_width_mismatch_rejected(self):
        exp_a, _ = self.make_export([(1, 2)])
        other = KeyArchive(6, root_seed=self.root).export()
        with self.assertRaises(ValueError):
            merge_exports(exp_a, other)


class StorageScalingTest(unittest.TestCase):
    """40 位编号 + 短区间：验证存储量取决于边界数而非遗忘的叶数。"""

    WIDTH = 40
    SPACE = 1 << WIDTH

    def export_len(self, forgets):
        archive = KeyArchive(self.WIDTH, root_seed=b"\x77" * 32)
        for lo, hi in forgets:
            archive.forget(lo, hi)
        return archive.export()

    def test_single_interval_storage_bounded_by_width(self):
        # 一个短区间（101 个叶）
        tiny = self.export_len([(1_000_000, 1_000_100)])
        # 一个巨大区间（2**39 + 1 个叶，约 5 亿）
        huge = self.export_len([(0, (1 << 39))])
        # 单个闭区间只有两个边界，分解均不超过 2*width 个节点
        self.assertLessEqual(len(tiny), 2 * self.WIDTH)
        self.assertLessEqual(len(huge), 2 * self.WIDTH)
        # 遗忘 5 亿个叶与遗忘 101 个叶的存储量同量级（仅差边界对齐的常数）
        self.assertLessEqual(abs(len(huge) - len(tiny)), 2)

    def test_storage_grows_with_boundary_count_not_leaf_count(self):
        # 8 个分散的单叶遗忘：只丢 8 个叶，但产生 16 个边界
        singles = [(2 ** 36 + 2 ** 33 * k + 1,) * 2 for k in range(8)]
        scattered = self.export_len(singles)
        huge = self.export_len([(0, (1 << 39))])  # 遗忘 5 亿叶，仅 2 个边界
        self.assertGreater(len(scattered), len(huge))
        # k 个不交区间 => 不超过 2*width*k 个节点
        self.assertLessEqual(len(scattered), 2 * self.WIDTH * 8)

    def test_more_boundaries_more_nodes(self):
        def spaced(k):
            return [(2 ** 36 + 2 ** 34 * i + 1,) * 2 for i in range(k)]

        n2 = len(self.export_len(spaced(2)))
        n4 = len(self.export_len(spaced(4)))
        n8 = len(self.export_len(spaced(8)))
        self.assertLess(n2, n4)
        self.assertLess(n4, n8)

    def test_40bit_keys_consistent_after_forgets(self):
        archive = KeyArchive(self.WIDTH, root_seed=b"\x33" * 32)
        archive.forget(1_000_000, 1_000_100)
        archive.forget(2 ** 39, 2 ** 39 + 9)
        export = archive.export()
        samples = [0, 1, 999_999, 1_000_101, 2 ** 39 - 1, 2 ** 39 + 10,
                   self.SPACE - 1, 123_456_789]
        assert_keys_match(self, archive, export, samples)
        assert_forgotten(self, export, [1_000_000, 1_000_050, 1_000_100,
                                        2 ** 39, 2 ** 39 + 9])
        assert_cover_clean(self, export, archive.forgotten)


if __name__ == "__main__":
    unittest.main()
