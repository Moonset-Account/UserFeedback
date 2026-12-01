"""大端单元编解码与 DeviceTree.from_dict 原始单元解码测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from address_translation import (  # noqa: E402
    DeviceTree,
    Node,
    Window,
    cells_to_int,
    decode_cells,
    encode_cells,
    int_to_cells,
    translate_raw,
)


class TestCellCodec(unittest.TestCase):
    def test_concatenates_big_endian_u32_cells(self):
        self.assertEqual(cells_to_int([0x00000001]), 1)
        self.assertEqual(cells_to_int([0x00000000, 0x00001000]), 0x1000)
        self.assertEqual(
            cells_to_int([0x00000001, 0x00000000, 0x12345678]),
            (1 << 64) | 0x12345678,
        )

    def test_decode_bytes_respects_declared_cell_count(self):
        value = 0x123456789ABCDEF0
        cells = int_to_cells(value, 2)
        self.assertEqual(cells, [0x12345678, 0x9ABCDEF0])
        raw = encode_cells(value, 2)
        self.assertEqual(len(raw), 8)
        self.assertEqual(decode_cells(raw, 2), value)
        self.assertEqual(decode_cells(b"\x00\x00\x00\x00\x00\x00\x10\x00", 2), 0x1000)
        # 两个非零单元按大端顺序拼接：cell0=1, cell1=0x1000。
        self.assertEqual(
            decode_cells(b"\x00\x00\x00\x01\x00\x00\x10\x00", 2),
            (1 << 32) | 0x1000,
        )

    def test_roundtrip_arbitrary_width(self):
        for n in (1, 2, 3, 4):
            value = (1 << (32 * n)) - 1
            self.assertEqual(decode_cells(encode_cells(value, n), n), value)
            with self.assertRaises(OverflowError):
                int_to_cells(1 << (32 * n), n)

    def test_invalid_cells_rejected(self):
        with self.assertRaises(ValueError):
            cells_to_int([0x100000000])  # 超过 u32
        with self.assertRaises(ValueError):
            cells_to_int([-1])
        with self.assertRaises(TypeError):
            cells_to_int([1.5])
        with self.assertRaises(ValueError):
            decode_cells(b"\x00" * 3, 1)  # 长度与声明单元数不符
        with self.assertRaises(ValueError):
            int_to_cells(-1, 2)


class TestFromDictDecoding(unittest.TestCase):
    def test_multi_cell_child_length_and_different_parent_width(self):
        # soc 用 2 个地址单元 / 1 个长度单元；根（父）用 2 个地址单元。
        spec = {
            "root": {"address_cells": 2, "size_cells": 2},
            "soc": {
                "parent": "root",
                "address_cells": 2,
                "size_cells": 1,
                "ranges": [
                    {
                        "child": [0x00000000, 0x00001000],
                        "parent": encode_cells(0x1000_0000, 2),  # bytes 坐标
                        "length": [0x00100000],
                    }
                ],
            },
        }
        tree = DeviceTree.from_dict(spec)
        soc = tree.nodes["soc"]
        self.assertIsInstance(soc.ranges, list)
        w = soc.ranges[0]
        self.assertEqual((w.child, w.parent, w.length), (0x1000, 0x1000_0000, 0x100000))
        self.assertEqual(w.offset, 0x0FFF_F000)

        # 原始查询单元：地址按 soc.address_cells=2，长度按 soc.size_cells=1。
        segs = translate_raw(tree, "soc", [0x0, 0x1000], [0x1000])
        self.assertEqual(len(segs), 1)
        seg = segs[0]
        self.assertEqual(seg.status.value, "determined")
        self.assertEqual((seg.start, seg.end), (0x1000, 0x2000))
        self.assertEqual((seg.root_start, seg.root_end), (0x1000_0000, 0x1000_1000))

    def test_table_states_distinguished(self):
        spec = {
            "root": {"address_cells": 1, "size_cells": 1},
            "missing": {"parent": "root"},  # 没有 ranges 键 => 缺失 => None
            "empty": {"parent": "root", "ranges": []},  # 空表 => 恒等 []
            "null": {"parent": "root", "ranges": None},  # 显式 null 也按缺失
            "plain": {
                "parent": "root",
                "ranges": [[0x1000, 0x2000, 0x1000]],  # 纯 int 三元组
            },
        }
        tree = DeviceTree.from_dict(spec)
        self.assertIsNone(tree.nodes["missing"].ranges)
        self.assertEqual(tree.nodes["empty"].ranges, [])
        self.assertIsNone(tree.nodes["null"].ranges)
        w = tree.nodes["plain"].ranges[0]
        self.assertEqual((w.child, w.parent, w.length, w.index), (0x1000, 0x2000, 0x1000, 0))

    def test_cell_count_mismatch_raises(self):
        spec = {
            "root": {"address_cells": 1, "size_cells": 1},
            "soc": {
                "parent": "root",
                "address_cells": 2,  # 声明 2 个地址单元
                "size_cells": 1,
                "ranges": [[[0x1], [0x2], [0x10]]],  # child 只给 1 个单元
            },
        }
        with self.assertRaises(ValueError):
            DeviceTree.from_dict(spec)

    def test_unknown_node_and_bad_start(self):
        tree = DeviceTree({"root": Node("root")}, "root")
        with self.assertRaises(KeyError):
            tree.get("nope")
        with self.assertRaises(TypeError):
            tree.get(123)


if __name__ == "__main__":
    unittest.main(verbosity=2)
