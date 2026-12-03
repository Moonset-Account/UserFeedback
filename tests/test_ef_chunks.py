"""ef_chunks 的单元测试：正常场景、边界与交错情况。

运行：python3 -m unittest discover -s tests -v
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ef_chunks import (  # noqa: E402
    ChunkedColumn,
    EncodedChunk,
    append_chunk,
    chunk_predecessor,
    encode_chunk,
    read_at_rank,
)


def brute_predecessor(keys, target):
    """朴素前驱：返回 (全局行号, 键) 或 None。"""
    best = None
    for i, k in enumerate(keys):
        if k <= target and (best is None or k >= best[1]):
            best = (i, k)
    return best


class EncodeAndRankTests(unittest.TestCase):
    def test_basic_split_and_rank_read(self):
        # l=3：高位 = k>>3，低位 = k&7
        keys = [0, 1, 2, 5, 7, 8, 15, 16, 17, 31]
        chunk = encode_chunk(keys, 3)
        for i, k in enumerate(keys):
            self.assertEqual(read_at_rank(chunk, i), k)

        # 高位向量第 i 个 1 必须在 high_i + i 处。
        for i, k in enumerate(keys):
            pos = (k >> 3) + i
            self.assertEqual(chunk.high_vector.get(pos), 1)
        # 向量长度 = n + max(high)
        self.assertEqual(
            chunk.high_vector.length,
            len(keys) + (max(keys) >> 3),
        )
        # 1 的总数恰为 n。
        self.assertEqual(chunk.high_vector.ones, len(keys))

    def test_large_integers(self):
        big = 1 << 200
        keys = [0, big - 1, big, big + 7, big * 3 + 5, (1 << 500)]
        chunk = encode_chunk(keys, 11)
        for i, k in enumerate(keys):
            self.assertEqual(chunk.read_at_rank(i), k)

    def test_rank_out_of_range(self):
        chunk = encode_chunk([1, 2, 3], 2)
        with self.assertRaises(IndexError):
            chunk.read_at_rank(3)
        with self.assertRaises(IndexError):
            chunk.read_at_rank(-1)

    def test_unsorted_rejected(self):
        with self.assertRaises(ValueError):
            encode_chunk([3, 2, 1], 2)

    def test_negative_and_bool_rejected(self):
        with self.assertRaises(ValueError):
            encode_chunk([-1], 2)
        with self.assertRaises(ValueError):
            encode_chunk([True], 2)  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            encode_chunk([1], -1)


class LowWidthZeroTests(unittest.TestCase):
    """低位宽为零时按原行号回答。"""

    def test_l0_packing_and_read(self):
        keys = [0, 0, 1, 1, 1, 3, 5]
        chunk = encode_chunk(keys, 0)
        self.assertEqual(chunk.low_bits.bits, 0)
        self.assertEqual(chunk.low_width, 0)
        for i, k in enumerate(keys):
            self.assertEqual(chunk.read_at_rank(i), k)
            # l=0 时高位就是键本身，第 i 个 1 在 k+i 处。
            self.assertEqual(chunk.high_vector.get(k + i), 1)

    def test_l0_predecessor_row_numbers(self):
        keys = [2, 2, 2, 4, 4, 7]
        chunk = encode_chunk(keys, 0)
        r = chunk_predecessor(chunk, 4)
        self.assertTrue(r.found)
        self.assertEqual(r.row, 4)  # 最后一个 <=4 的原行号
        self.assertEqual(r.value, 4)

        r = chunk_predecessor(chunk, 2)
        self.assertEqual(r.row, 2)
        self.assertEqual(r.value, 2)

        r = chunk_predecessor(chunk, 6)
        self.assertEqual(r.row, 4)

    def test_l0_bucket_bounds(self):
        keys = [0, 0, 1, 1, 1, 3]
        chunk = encode_chunk(keys, 0)
        self.assertEqual(chunk.bucket_bounds(0), (0, 2))
        self.assertEqual(chunk.bucket_bounds(1), (2, 5))
        self.assertEqual(chunk.bucket_bounds(2), (5, 5))  # 空桶
        self.assertEqual(chunk.bucket_bounds(3), (5, 6))


class EmptyChunkTests(unittest.TestCase):
    def test_empty_chunk(self):
        chunk = encode_chunk([], 4)
        self.assertEqual(chunk.keys_count, 0)
        self.assertEqual(chunk.high_vector.length, 0)
        r = chunk_predecessor(chunk, 10)
        self.assertFalse(r.found)
        self.assertIsNone(r.row)
        self.assertEqual(r.checked, [])

    def test_empty_chunk_in_column_keeps_row_numbers(self):
        col = ChunkedColumn()
        append_chunk(col, encode_chunk([1, 2, 3], 2))
        empty_pos = append_chunk(col, encode_chunk([], 2))
        append_chunk(col, encode_chunk([5, 6], 2))

        # 空块不占全局行号。
        self.assertEqual(col.total_rows, 5)
        self.assertEqual(col.row_at(0), 1)
        self.assertEqual(col.row_at(2), 3)
        self.assertEqual(col.row_at(3), 5)
        self.assertEqual(col.row_at(4), 6)
        self.assertEqual(col.chunks[empty_pos].keys_count, 0)

        r = col.predecessor(4)
        self.assertEqual((r.row, r.value), (2, 3))

    def test_column_of_only_empty_chunks(self):
        col = ChunkedColumn()
        append_chunk(col, encode_chunk([], 3))
        append_chunk(col, encode_chunk([], 1))
        r = col.predecessor(100)
        self.assertFalse(r.found)
        self.assertEqual(r.checked, [])


class BucketBoundsTests(unittest.TestCase):
    def test_bounds_match_brute_force(self):
        keys = [1, 2, 3, 3, 7, 8, 8, 15, 16]
        l = 2
        chunk = encode_chunk(keys, l)
        max_high = max(keys) >> l
        for h in range(max_high + 2):
            lo, hi = chunk.bucket_bounds(h)
            expected = [i for i, k in enumerate(keys) if (k >> l) == h]
            if expected:
                self.assertEqual((lo, hi), (expected[0], expected[-1] + 1))
            else:
                self.assertEqual(lo, hi)  # 空桶

    def test_select_consistency(self):
        # 直接用 select_one 逐秩还原 high_i，与桶边界推导交叉验证。
        keys = [0, 0, 0, 5, 5, 9, 33, 33, 64]
        l = 3
        chunk = encode_chunk(keys, l)
        hv = chunk.high_vector
        highs = [hv.select_one(i) - i for i in range(len(keys))]
        self.assertEqual(highs, [k >> l for k in keys])
        for h in range(max(highs) + 1):
            lo, hi = chunk.bucket_bounds(h)
            self.assertTrue(all(highs[i] == h for i in range(lo, hi)))
            if lo < hi:
                self.assertEqual(highs[lo], h)


class SingleChunkPredecessorTests(unittest.TestCase):
    def test_long_duplicate_run(self):
        keys = [5] * 100 + [6] * 50
        chunk = encode_chunk(keys, 2)
        r = chunk_predecessor(chunk, 5)
        self.assertTrue(r.found)
        self.assertEqual(r.row, 99)  # 最后一个 5 的原行号
        self.assertEqual(r.value, 5)

        r = chunk_predecessor(chunk, 6)
        self.assertEqual(r.row, 149)

        # 不存在前驱：target 小于首键。
        r = chunk_predecessor(chunk, 4)
        self.assertFalse(r.found)
        self.assertIsNone(r.row)

    def test_trace_only_decodes_candidate_buckets(self):
        keys = [0, 1, 2, 8, 9, 16, 17, 24]  # l=3，高位桶 0,1,2,3
        chunk = encode_chunk(keys, 3)

        r = chunk_predecessor(chunk, 18)  # high=2
        self.assertEqual(r.row, 6)
        self.assertEqual(r.value, 17)
        # 桶 2 命中，只检查了一个桶；桶尾秩 6 的低位即满足，只解码它。
        self.assertEqual(r.checked, [(0, 2)])
        self.assertEqual(r.decoded_ranks, [6])

        r = chunk_predecessor(chunk, 23)
        self.assertEqual(r.row, 6)

        r = chunk_predecessor(chunk, 7)  # high=0，桶0 内低位 0,1,2 均<=7
        self.assertEqual(r.row, 2)

    def test_bucket_fallback_checked_trace(self):
        # 构造桶 1 存在但 target_low 小于桶内部分低位的情形。
        # l=4：桶0 的键 [0..15]，桶1 的键 [16..31]。
        keys = [0, 15, 16, 31]
        chunk = encode_chunk(keys, 4)
        r = chunk_predecessor(chunk, 17)  # high=1, low=1；桶1 低位 [0,15]
        # 16 的低位 0 <= 1，命中 16。
        self.assertEqual(r.value, 16)
        self.assertEqual(r.row, 2)

        r = chunk_predecessor(chunk, 16)
        self.assertEqual(r.row, 2)

        # target=15 命中桶0 末尾。
        r = chunk_predecessor(chunk, 15)
        self.assertEqual(r.row, 1)
        self.assertEqual(r.checked, [(0, 0)])

    def test_all_equal_keys(self):
        keys = [42, 42, 42, 42]
        chunk = encode_chunk(keys, 4)
        r = chunk_predecessor(chunk, 41)
        self.assertFalse(r.found)
        r = chunk_predecessor(chunk, 42)
        self.assertEqual(r.row, 3)
        r = chunk_predecessor(chunk, 10_000)
        self.assertEqual(r.row, 3)

    def test_negative_target_rejected(self):
        chunk = encode_chunk([1, 2], 1)
        with self.assertRaises(ValueError):
            chunk_predecessor(chunk, -1)


class ChunkedColumnTests(unittest.TestCase):
    def test_append_with_overlapping_boundary(self):
        col = ChunkedColumn()
        p0 = append_chunk(col, encode_chunk([1, 3, 5, 5], 2))
        p1 = append_chunk(col, encode_chunk([5, 5, 7, 9], 2))  # 边界值 5 重叠
        self.assertEqual((p0, p1), (0, 1))

        all_keys = [1, 3, 5, 5, 5, 5, 7, 9]
        self.assertEqual(col.total_rows, len(all_keys))
        for i, k in enumerate(all_keys):
            self.assertEqual(col.row_at(i), k)

        # target=5：应回答最后一个 5 的全局行号。
        r = col.predecessor(5)
        self.assertEqual((r.row, r.value), (5, 5))
        # 两个块都含边界值 5：从最右候选块向左逐块核对，
        # checked 完整记录跨块检查轨迹，便于独立核对重复段。
        checked_chunks = [c for c, _ in r.checked]
        self.assertEqual(checked_chunks, [1, 0])
        # 每次桶检查至少解码一个候选秩。
        self.assertGreaterEqual(len(r.decoded_ranks), len(r.checked))
        # 所有解码秩都必须落在某个被检查桶的全局区间内。
        allowed = set()
        for cidx, h in r.checked:
            j = col._nonempty_index.index(cidx)
            lo, hi = col.chunks[cidx].bucket_bounds(h)
            allowed.update(range(col._row_bases[j] + lo, col._row_bases[j] + hi))
        self.assertTrue(set(r.decoded_ranks) <= allowed)

        r = col.predecessor(4)
        self.assertEqual((r.row, r.value), (1, 3))
        self.assertTrue(all(c[0] == 0 for c in r.checked))

        r = col.predecessor(10)
        self.assertEqual((r.row, r.value), (7, 9))

    def test_append_unsorted_chunk_rejected(self):
        col = ChunkedColumn()
        append_chunk(col, encode_chunk([10, 20], 2))
        with self.assertRaises(ValueError):
            append_chunk(col, encode_chunk([9, 30], 2))
        # 追加失败不改变列状态。
        self.assertEqual(len(col.chunks), 1)
        self.assertEqual(col.total_rows, 2)

    def test_append_empty_between_chunks(self):
        col = ChunkedColumn()
        append_chunk(col, encode_chunk([2, 4], 1))
        append_chunk(col, encode_chunk([], 1))
        append_chunk(col, encode_chunk([4, 8], 1))
        # 全局行号：行0=2 行1=4（块0），空块不占号，行2=4 行3=8（块2）。
        self.assertEqual(
            [col.row_at(i) for i in range(col.total_rows)], [2, 4, 4, 8]
        )
        r = col.predecessor(4)
        # 最后一个 4 在更靠右的块2，全局行号 2。
        self.assertEqual(r.row, 2)
        self.assertEqual(r.value, 4)
        # 跨块核对两个含 4 的块。
        self.assertEqual([c for c, _ in r.checked], [2, 0])

    def test_no_predecessor_trace(self):
        col = ChunkedColumn()
        append_chunk(col, encode_chunk([10, 20], 2))
        append_chunk(col, encode_chunk([20, 30], 2))
        r = col.predecessor(9)
        self.assertFalse(r.found)
        self.assertIsNone(r.row)
        # 仍在首块上留下了真实检查轨迹，可独立核对。
        self.assertTrue(r.checked)
        self.assertTrue(all(c[0] == 0 for c in r.checked))

    def test_duplicates_spanning_three_chunks(self):
        col = ChunkedColumn()
        append_chunk(col, encode_chunk([7, 7], 3))
        append_chunk(col, encode_chunk([7, 7, 8], 3))
        append_chunk(col, encode_chunk([8, 9], 3))
        r = col.predecessor(7)
        self.assertEqual(r.row, 3)  # 最后一个 7
        r = col.predecessor(8)
        self.assertEqual(r.row, 5)  # 最后一个 8
        r = col.predecessor(6)
        self.assertFalse(r.found)


class RandomizedComparisonTests(unittest.TestCase):
    def test_random_chunks_against_brute_force(self):
        rng = random.Random(20261204)
        for trial in range(40):
            col = ChunkedColumn()
            all_keys = []
            n_chunks = rng.randint(1, 5)
            # 已追加块覆盖到的最大键；新块从边界附近起步并继续向前推进，
            # 因此块的 min 不降、max 严格推进，重叠只发生在边界值。
            frontier = 0
            prev_min = 0
            for _ in range(n_chunks):
                if rng.random() < 0.15:
                    append_chunk(col, encode_chunk([], rng.randint(0, 8)))
                    continue
                size = rng.randint(1, 30)
                # 起点可回退到 frontier 之前的一小段制造边界重复，
                # 但不得低于前一块 min（实现要求块 min 不降）。
                v = max(prev_min, frontier - rng.randint(0, 3))
                keys = []
                for _ in range(size):
                    v += rng.randint(0, 3)
                    keys.append(v)
                frontier = keys[-1]
                prev_min = keys[0]
                append_chunk(col, encode_chunk(keys, rng.randint(0, 8)))
                all_keys.extend(keys)

            # 全局行号读取逐一核对。
            self.assertEqual(col.total_rows, len(all_keys))
            if not all_keys:
                # 极端情况下本 trial 全是空块：确认空列查询行为即可。
                empty_r = col.predecessor(0)
                self.assertFalse(empty_r.found)
                continue
            for i, k in enumerate(all_keys):
                self.assertEqual(col.row_at(i), k)

            # 前驱查询与朴素实现逐一核对。
            targets = [0, 1, max(all_keys), max(all_keys) + 10]
            targets += [rng.randint(0, max(all_keys) + 5) for _ in range(40)]
            for t in targets:
                r = col.predecessor(t)
                expected = brute_predecessor(all_keys, t)
                if expected is None:
                    self.assertFalse(r.found, f"trial={trial} target={t}")
                    self.assertIsNone(r.row)
                else:
                    self.assertTrue(r.found, f"trial={trial} target={t}")
                    self.assertEqual((r.row, r.value), expected)
                    # 轨迹中的每个桶都必须是真实存在的检查点。
                    for cidx, h in r.checked:
                        lo, hi = col.chunks[cidx].bucket_bounds(h)
                        self.assertLessEqual(lo, hi)
                    # 解码的秩必须是合法全局行号。
                    for grow in r.decoded_ranks:
                        self.assertIn(grow, range(len(all_keys)))

    def test_random_single_chunk_l0(self):
        rng = random.Random(42)
        keys = sorted(rng.randint(0, 6) for _ in range(100))
        chunk = encode_chunk(keys, 0)
        for i, k in enumerate(keys):
            self.assertEqual(chunk.read_at_rank(i), k)
        for t in range(8):
            r = chunk_predecessor(chunk, t)
            expected = brute_predecessor(keys, t)
            if expected is None:
                self.assertFalse(r.found)
            else:
                self.assertEqual((r.row, r.value), expected)


class InstrumentedLowBits:
    """包装 _LowBits，记录所有被解码低位的块内秩。"""

    def __init__(self, inner):
        self.inner = inner
        self.accessed = []

    @property
    def width(self):
        return self.inner.width

    def get(self, rank):
        self.accessed.append(rank)
        return self.inner.get(rank)


class DecodeScopeTests(unittest.TestCase):
    """强断言：查询只解码候选高位桶内的低位。"""

    def test_only_candidate_bucket_low_bits_decoded(self):
        keys = [0, 1, 2, 8, 9, 16, 17, 24, 25]
        l = 3
        chunk = encode_chunk(keys, l)
        probe = InstrumentedLowBits(chunk.low_bits)
        chunk.low_bits = probe

        r = chunk_predecessor(chunk, 18)
        self.assertTrue(r.found)
        # target 高位桶 = 2，桶边界秩区间：
        lo, hi = chunk.bucket_bounds(18 >> l)
        self.assertEqual((lo, hi), (5, 7))
        # 所有低位解码都必须落在该候选桶内。
        self.assertTrue(probe.accessed)
        self.assertTrue(all(lo <= rank < hi for rank in probe.accessed))
        self.assertEqual(set(probe.accessed), set(r.decoded_ranks))

    def test_fallback_only_decodes_visited_buckets(self):
        # 桶0、桶2 非空，桶1 为空；target 落在桶2 但低位全部偏大，
        # 应回退经空桶1 到桶0，且只解码桶2 与桶0 的低位。
        keys = [0, 1, 16, 17]  # l=3：高位 0,0,2,2
        l = 3
        chunk = encode_chunk(keys, l)
        self.assertEqual(chunk.bucket_bounds(1), (2, 2))  # 空桶
        probe = InstrumentedLowBits(chunk.low_bits)
        chunk.low_bits = probe

        r = chunk_predecessor(chunk, 16)  # high=2 low=0，命中 16
        self.assertEqual((r.row, r.value), (2, 16))
        # 桶2 桶尾秩3(17) 低位1>0 被解码，秩2(16) 低位0 命中。
        self.assertEqual(sorted(probe.accessed), [2, 3])

        probe.accessed.clear()
        r = chunk_predecessor(chunk, 8)  # high=1 空桶 -> 回退桶0 取桶尾
        self.assertEqual((r.row, r.value), (1, 1))
        self.assertEqual([c for _, c in r.checked], [1, 0])
        # 空桶不解码任何低位；桶0 只解码桶尾一个秩。
        self.assertEqual(probe.accessed, [1])
        allowed = set()
        for _, h in r.checked:
            lo, hi = chunk.bucket_bounds(h)
            allowed.update(range(lo, hi))
        self.assertTrue(set(probe.accessed) <= allowed)


class LargeScaleTests(unittest.TestCase):
    def test_large_column_end_to_end(self):
        rng = random.Random(7)
        col = ChunkedColumn()
        all_keys = []
        frontier = 0
        prev_min = 0
        # 多个大块，含大量重复键与随机位宽。
        for _ in range(8):
            if rng.random() < 0.2:
                append_chunk(col, encode_chunk([], rng.randint(0, 6)))
                continue
            size = rng.randint(200, 500)
            v = max(prev_min, frontier - rng.randint(0, 5))
            keys = []
            for _ in range(size):
                step = rng.choice([0, 0, 0, 1, 2])  # 偏多重复
                v += step
                keys.append(v)
            frontier = keys[-1]
            prev_min = keys[0]
            append_chunk(col, encode_chunk(keys, rng.randint(0, 10)))
            all_keys.extend(keys)

        self.assertEqual(col.total_rows, len(all_keys))
        # 抽样核对按秩读值。
        for i in rng.sample(range(len(all_keys)), 100):
            self.assertEqual(col.row_at(i), all_keys[i])

        # 稠密 target 全面核对前驱。
        for t in range(0, max(all_keys) + 2):
            r = col.predecessor(t)
            exp = brute_predecessor(all_keys, t)
            if exp is None:
                self.assertFalse(r.found, t)
            else:
                self.assertEqual((r.row, r.value), exp, t)

    def test_huge_key_sparse_buckets(self):
        # 高位值巨大且桶间稀疏：验证不依赖密集位向量、桶边界仍正确。
        base = 1 << 300
        keys = [base, base + 1, base + (1 << 60), base + (1 << 60) + 3]
        chunk = encode_chunk(keys, 4)
        for i, k in enumerate(keys):
            self.assertEqual(chunk.read_at_rank(i), k)
        r = chunk_predecessor(chunk, base + (1 << 60))
        self.assertEqual((r.row, r.value), (2, base + (1 << 60)))
        r = chunk_predecessor(chunk, base + 2)
        self.assertEqual((r.row, r.value), (1, base + 1))
        # 逻辑向量长度随高位值变大，但存储只与行数相关。
        self.assertGreater(chunk.high_vector.length, 1 << 60)
        self.assertEqual(len(chunk.high_vector.positions), len(keys))


if __name__ == "__main__":
    unittest.main()
