"""dense_merge 的单元测试。

运行：python3 -m unittest discover -s tests -v

全部使用本地合成数据，覆盖：
* 多分片归并顺序与稠密秩（并列同秩、不跳号）；
* 正负零同分；
* 缺失值（None / NaN）的 first / last 放置；
* 相等分数跨页、且并列在其他分片延续时的边界补读；
* 一个分片“中断”后凭游标恢复，结果与一次性归并一致；
* 统计总行数相同但快照标识不同的输入：旧游标明确失效；
* 游标序列化往返、非法输入与未排序分片的防御性校验。
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dense_merge import (  # noqa: E402
    Cursor,
    InvalidCursor,
    Merger,
    Page,
    Shard,
    SnapshotInvalidated,
    UnsortedShardError,
    is_missing,
    score_key,
)


def make_shards():
    """合成两个分片，得分 2.0 的并列组跨分片延续。"""
    shard_a = Shard(
        shard_id="A",
        snapshot_id="snap-A-1",
        rows=[(1.0, "a1"), (2.0, "a2"), (2.0, "a3"), (5.0, "a4")],
    )
    shard_b = Shard(
        shard_id="B",
        snapshot_id="snap-B-1",
        rows=[(2.0, "b1"), (3.0, "b2"), (5.0, "b3")],
    )
    return [shard_a, shard_b]


class TestScoreKey(unittest.TestCase):
    def test_positive_and_negative_zero_share_one_key(self):
        self.assertEqual(score_key(0.0), score_key(-0.0))
        self.assertEqual(score_key(-0.0), (1, 0.0))

    def test_missing_placements(self):
        self.assertLess(score_key(None, "first"), score_key(-1e9, "first"))
        self.assertGreater(score_key(None, "last"), score_key(1e9, "last"))
        self.assertEqual(score_key(float("nan"), "last"), score_key(None, "last"))

    def test_is_missing(self):
        self.assertTrue(is_missing(None))
        self.assertTrue(is_missing(float("nan")))
        self.assertFalse(is_missing(0.0))

    def test_unknown_missing_placement_rejected(self):
        with self.assertRaises(ValueError):
            score_key(1.0, "middle")
        with self.assertRaises(ValueError):
            Merger(make_shards(), missing="middle")


class TestMergeAndDenseRank(unittest.TestCase):
    def test_full_order_and_dense_ranks(self):
        merger = Merger(make_shards())
        rows = merger.drain(limit=3)
        self.assertEqual(
            [(r.score, r.row_id, r.rank) for r in rows],
            [
                (1.0, "a1", 1),
                (2.0, "a2", 2),  # 并列组跨分片：先分片 A …
                (2.0, "a3", 2),
                (2.0, "b1", 2),  # … 再分片 B，同秩不跳号
                (3.0, "b2", 3),
                (5.0, "a4", 4),
                (5.0, "b3", 4),
            ],
        )
        self.assertEqual(merger.total_rows, 7)

    def test_zero_signs_share_rank_and_are_adjacent(self):
        shards = [
            Shard("A", "sa", [(-0.0, "a1"), (1.0, "a2")]),
            Shard("B", "sb", [(0.0, "b1")]),
        ]
        rows = Merger(shards).drain(limit=10)
        self.assertEqual([r.rank for r in rows], [1, 1, 2])
        self.assertEqual([r.row_id for r in rows], ["a1", "b1", "a2"])
        self.assertTrue(all(r.score == 0.0 for r in rows[:2]))
        # 输出中的 -0.0 已规范化为 +0.0
        self.assertEqual([math.copysign(1.0, r.score) for r in rows[:2]], [1.0, 1.0])

    def test_missing_last_and_first(self):
        # missing="last"：缺失值排在分片末尾
        last_shards = [
            Shard("A", "sa", [(1.0, "a2"), (None, "a1")]),
            Shard("B", "sb", [(2.0, "b2"), (float("nan"), "b1")]),
        ]
        last = Merger(last_shards, missing="last").drain(limit=10)
        self.assertEqual([r.row_id for r in last], ["a2", "b2", "a1", "b1"])
        self.assertEqual([r.rank for r in last], [1, 2, 3, 3])
        self.assertIsNone(last[2].score)

        # missing="first"：缺失值排在分片开头
        first_shards = [
            Shard("A", "sa", [(None, "a1"), (1.0, "a2")]),
            Shard("B", "sb", [(float("nan"), "b1"), (2.0, "b2")]),
        ]
        first = Merger(first_shards, missing="first").drain(limit=10)
        self.assertEqual([r.row_id for r in first], ["a1", "b1", "a2", "b2"])
        self.assertEqual([r.rank for r in first], [1, 1, 2, 3])


class TestPaginationAcrossTies(unittest.TestCase):
    def test_equal_scores_spanning_page_boundary(self):
        """页边界切开 2.0 并列组，且 b1 在其他分片延续，须正确补读。"""
        merger = Merger(make_shards())
        page1 = merger.page(limit=3)
        self.assertEqual([r.row_id for r in page1.rows], ["a1", "a2", "a3"])
        self.assertEqual([r.rank for r in page1.rows], [1, 2, 2])
        self.assertFalse(page1.done)

        page2 = merger.page(page1.next_cursor, limit=3)
        # 并列组在其他分片的延续 b1 被纳入，秩仍为 2
        self.assertEqual([r.row_id for r in page2.rows], ["b1", "b2", "a4"])
        self.assertEqual([r.rank for r in page2.rows], [2, 3, 4])

        page3 = merger.page(page2.next_cursor, limit=3)
        self.assertEqual([r.row_id for r in page3.rows], ["b3"])
        self.assertTrue(page3.done)
        self.assertEqual(page3.total, 7)

        # 分页拼接与一次性 drain 完全一致：不丢不重
        stitched = list(page1.rows) + list(page2.rows) + list(page3.rows)
        self.assertEqual(stitched, list(merger.drain(limit=7)))

    def test_page_size_one_walks_entire_stream(self):
        merger = Merger(make_shards())
        seen, cursor = [], None
        for _ in range(merger.total_rows):
            result = merger.page(cursor, limit=1)
            seen.extend(result.rows)
            cursor = result.next_cursor
        self.assertEqual(seen, list(merger.drain(limit=100)))
        self.assertTrue(merger.page(cursor, limit=1).done)

    def test_cursor_offsets_track_per_shard_progress(self):
        merger = Merger(make_shards())
        page1 = merger.page(limit=3)  # 消费 A 分片 3 行
        self.assertEqual(page1.next_cursor.offsets, (3, 0))
        page2 = merger.page(page1.next_cursor, limit=3)  # B 2 行 + A 1 行
        self.assertEqual(page2.next_cursor.offsets, (4, 2))


class TestInterruptAndResume(unittest.TestCase):
    def test_resume_after_shard_interruption(self):
        """模拟分片读取中断：用旧游标在重建的 Merger 上续读。"""
        shards = make_shards()
        merger = Merger(shards)
        page1 = merger.page(limit=2)
        page2 = merger.page(page1.next_cursor, limit=2)

        # “中断”后重连：同样的分片与快照重建 Merger，凭游标恢复
        reconnected = Merger(make_shards())
        resumed = [page1, page2]
        cursor = page2.next_cursor
        while True:
            result = reconnected.page(cursor, limit=2)
            resumed.append(result)
            if result.done:
                break
            cursor = result.next_cursor

        stitched = [r for p in resumed for r in p.rows]
        self.assertEqual(stitched, list(Merger(make_shards()).drain(limit=100)))

    def test_cursor_serialization_round_trip(self):
        merger = Merger(make_shards())
        page1 = merger.page(limit=3)
        blob = page1.next_cursor.to_dict()
        restored = Cursor.from_dict(blob)
        self.assertEqual(restored, page1.next_cursor)
        page2 = Merger(make_shards()).page(restored, limit=3)
        self.assertEqual([r.row_id for r in page2.rows], ["b1", "b2", "a4"])


class TestSnapshotInvalidation(unittest.TestCase):
    def test_same_total_rows_but_different_snapshot_invalidates_cursor(self):
        """统计总行数相同、快照不同：旧游标必须明确失效。"""
        old = Merger(make_shards())
        page1 = old.page(limit=3)
        self.assertEqual(page1.total, 7)

        # 分片 B 被替换：行数与内容相同，仅快照标识变化
        replaced = [
            Shard("A", "snap-A-1", [(1.0, "a1"), (2.0, "a2"), (2.0, "a3"), (5.0, "a4")]),
            Shard("B", "snap-B-2", [(2.0, "b1"), (3.0, "b2"), (5.0, "b3")]),
        ]
        new = Merger(replaced)
        self.assertEqual(new.total_rows, old.total_rows)  # 统计量相同
        with self.assertRaises(SnapshotInvalidated):
            new.page(page1.next_cursor, limit=3)

        # 新快照下从头分页则正常
        fresh = new.page(limit=3)
        self.assertEqual([r.row_id for r in fresh.rows], ["a1", "a2", "a3"])

    def test_serialized_old_cursor_also_invalidated(self):
        old = Merger(make_shards())
        blob = old.page(limit=2).next_cursor.to_dict()
        replaced = Merger([Shard("A", "snap-A-9", [(1.0, "a1")]),
                           Shard("B", "snap-B-1", [(2.0, "b1")])])
        with self.assertRaises(SnapshotInvalidated):
            replaced.page(Cursor.from_dict(blob), limit=1)


class TestDefensiveValidation(unittest.TestCase):
    def test_unsorted_shard_rejected(self):
        with self.assertRaises(UnsortedShardError):
            Merger([Shard("A", "sa", [(2.0, "a1"), (1.0, "a2")])])

    def test_unsorted_respecting_missing_placement(self):
        # missing="last" 时 None 排最后，(None)->(1.0) 视为降序
        with self.assertRaises(UnsortedShardError):
            Merger([Shard("A", "sa", [(None, "a1"), (1.0, "a2")])], missing="last")
        # missing="first" 时同一序列合法
        Merger([Shard("A", "sa", [(None, "a1"), (1.0, "a2")])], missing="first")

    def test_bad_limit_and_cursor(self):
        merger = Merger(make_shards())
        with self.assertRaises(ValueError):
            merger.page(limit=0)
        with self.assertRaises(InvalidCursor):
            merger.page(Cursor(offsets=(0,), snapshots=merger.snapshots), limit=1)
        with self.assertRaises(InvalidCursor):
            merger.page(
                Cursor(offsets=(0, 99), snapshots=merger.snapshots), limit=1
            )
        with self.assertRaises(InvalidCursor):
            Cursor.from_dict({"offsets": "nope"})

    def test_empty_shard_and_empty_result_tail(self):
        shards = [Shard("A", "sa", []), Shard("B", "sb", [(1.0, "b1")])]
        merger = Merger(shards)
        page = merger.page(limit=10)
        self.assertEqual([r.row_id for r in page.rows], ["b1"])
        self.assertTrue(page.done)
        tail = merger.page(page.next_cursor, limit=10)
        self.assertEqual(tail.rows, ())
        self.assertTrue(tail.done)


if __name__ == "__main__":
    unittest.main()
