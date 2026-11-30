"""领域模型输入校验测试。"""

import unittest

from destruction_audit.model import (
    Block,
    Copy,
    DispositionType,
    ObjectVersion,
    Receipt,
    Replication,
    SliceEntry,
)


def make_entry(obj_start=0, obj_end=4, block="b1", b_start=0, b_end=4):
    return SliceEntry(obj_start, obj_end, block, b_start, b_end)


class TestModelValidation(unittest.TestCase):
    def test_block_requires_positive_length(self):
        with self.assertRaises(ValueError):
            Block("b", 0)

    def test_slice_entry_length_must_match(self):
        with self.assertRaises(ValueError):
            SliceEntry(0, 4, "b1", 0, 3)

    def test_version_slices_must_tile_full_size(self):
        good = ObjectVersion(
            "o1", 1, 8,
            (SliceEntry(0, 4, "b1", 0, 4),
             SliceEntry(4, 8, "b2", 0, 4)),
            created_at=1, native_copy_id="c1",
        )
        self.assertEqual(good.size, 8)
        with self.assertRaises(ValueError):  # 中间有缺口
            ObjectVersion(
                "o1", 1, 8,
                (SliceEntry(0, 4, "b1", 0, 4),
                 SliceEntry(5, 8, "b2", 0, 3)),
                created_at=1, native_copy_id="c1",
            )
        with self.assertRaises(ValueError):  # 未铺满
            ObjectVersion(
                "o1", 1, 8,
                (SliceEntry(0, 4, "b1", 0, 4),),
                created_at=1, native_copy_id="c1",
            )

    def test_receipt_type_field_rules(self):
        with self.assertRaises(ValueError):
            Receipt("r1", DispositionType.PHYSICAL_ERASE, 10, 0, 4,
                    copy_id="c1")  # 缺 block_id
        with self.assertRaises(ValueError):
            Receipt("r2", DispositionType.PHYSICAL_ERASE, 10, 0, 4,
                    copy_id="c1", block_id="b1", object_id="o1")  # 多 object_id
        with self.assertRaises(ValueError):
            Receipt("r3", DispositionType.DISCONNECT_REFERENCE, 10, 0, 4)
        with self.assertRaises(ValueError):
            Receipt("r4", DispositionType.DISCONNECT_REFERENCE, 10, 0, 4,
                    object_id="o1", copy_id="c1")  # 不应带 copy_id

    def test_replication_requires_ranges(self):
        with self.assertRaises(ValueError):
            Replication("rp1", "c1", "o1", 1, "c2", "o1", (), 5)

    def test_copy_requires_id(self):
        with self.assertRaises(ValueError):
            Copy("")


if __name__ == "__main__":
    unittest.main()
