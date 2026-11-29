"""拆分 / 合并声明与来源链（provenance）测试（本地合成数据）。"""

import unittest
from datetime import date

from bitemporal import (
    BitemporalStore,
    Correct,
    InvalidBoundaryError,
    Merge,
    Register,
    Split,
    Submission,
)

D = date


class SplitMergeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = BitemporalStore()
        self.store.submit(
            Submission(
                declarations=(
                    Register(
                        owner="老城运",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 1, 1),
                        reason="整排初始登记",
                    ),
                )
            )
        )

    def test_split_creates_pieces_each_with_source(self) -> None:
        seq = self.store.submit(
            Submission(
                declarations=(
                    Split(
                        owner="老城运",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 3, 1),
                        split_at=(26, 61),
                        new_owners=("北区队", "中区队", "南区队"),
                        reason="按路段拆账",
                    ),
                )
            )
        )
        self.assertEqual(seq, 2)
        result = self.store.as_of(D(2026, 4, 1), hwm=2)
        self.assertEqual(
            {(e.lo, e.hi, e.owner) for e in result.entries},
            {
                (1, 26, "北区队"),
                (26, 61, "中区队"),
                (61, 101, "南区队"),
            },
        )
        for e in result.entries:
            self.assertEqual(e.kind, "split")
            # 每段都保留被拆分登记的来源版本
            self.assertEqual(len(e.source_ids), 1)
            root = self.store.lineage(e.version_id)[0]
            self.assertEqual(root.kind, "register")
            self.assertEqual(root.owner, "老城运")

        # 拆分生效日之前仍是原登记
        before = self.store.as_of(D(2026, 2, 28), hwm=2)
        self.assertEqual(len(before.entries), 1)
        self.assertEqual(before.entries[0].owner, "老城运")

    def test_split_with_single_owner_applies_to_all_pieces(self) -> None:
        self.store.submit(
            Submission(
                declarations=(
                    Split(
                        owner="托管方",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 3, 1),
                        split_at=(51,),
                        new_owners=("托管方",),
                    ),
                )
            )
        )
        owners = {
            (e.lo, e.hi): e.owner
            for e in self.store.as_of(D(2026, 3, 2), hwm=2).entries
        }
        self.assertEqual(owners, {(1, 51): "托管方", (51, 101): "托管方"})

    def test_invalid_split_cut_points_rejected(self) -> None:
        base = dict(owner="X", lo=1, hi=101, valid_from=D(2026, 3, 1))
        # 切分点落在区间外
        with self.assertRaises(InvalidBoundaryError):
            self.store.submit(
                Submission(
                    declarations=(Split(**base, split_at=(0, 50), new_owners=("a", "b", "c")),)
                )
            )
        # 切分点未严格递增
        with self.assertRaises(InvalidBoundaryError):
            self.store.submit(
                Submission(
                    declarations=(Split(**base, split_at=(50, 50), new_owners=("a", "b", "c")),)
                )
            )
        # 归属数量与段数不匹配
        with self.assertRaises(InvalidBoundaryError):
            self.store.submit(
                Submission(
                    declarations=(Split(**base, split_at=(50,), new_owners=("a", "b", "c")),)
                )
            )
        self.assertEqual(self.store.hwm, 1)

    def test_merge_collapses_adjacent_pieces_and_keeps_all_sources(self) -> None:
        # 先拆三段，再把前两段合并
        self.store.submit(
            Submission(
                declarations=(
                    Split(
                        owner="老城运",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 3, 1),
                        split_at=(26, 61),
                        new_owners=("北区队", "中区队", "南区队"),
                    ),
                )
            )
        )
        self.store.submit(
            Submission(
                declarations=(
                    Merge(
                        owner="城北联合",
                        lo=1,
                        hi=61,
                        valid_from=D(2026, 5, 1),
                        reason="北区与中区合并收费",
                    ),
                )
            )
        )
        result = self.store.as_of(D(2026, 6, 1), hwm=3)
        self.assertEqual(
            {(e.lo, e.hi, e.owner) for e in result.entries},
            {(1, 61, "城北联合"), (61, 101, "南区队")},
        )
        merged = next(e for e in result.entries if e.kind == "merge")
        # 合并版本保留两段来源
        self.assertEqual(len(merged.source_ids), 2)
        chain = self.store.lineage(merged.version_id)
        self.assertEqual(chain[0].kind, "register")
        split_kinds = [v.kind for v in chain if v.kind == "split"]
        self.assertEqual(len(split_kinds), 2)

    def test_split_overlapping_in_one_batch_rejected(self) -> None:
        with self.assertRaises(Exception):
            self.store.submit(
                Submission(
                    declarations=(
                        Split(
                            owner="X",
                            lo=1,
                            hi=60,
                            valid_from=D(2026, 3, 1),
                            split_at=(30,),
                            new_owners=("a", "b"),
                        ),
                        Split(
                            owner="Y",
                            lo=40,
                            hi=101,
                            valid_from=D(2026, 3, 1),
                            split_at=(70,),
                            new_owners=("c", "d"),
                        ),
                    )
                )
            )
        self.assertEqual(self.store.hwm, 1)
        self.assertEqual(
            len(self.store.as_of(D(2026, 4, 1), hwm=1).entries), 1
        )

    def test_split_pieces_keep_only_sources_actually_covering_them(self) -> None:
        # 独立 store：先在同一排上制造两个相邻但归属不同的开放版本
        store = BitemporalStore()
        store.submit(
            Submission(
                declarations=(
                    Register(
                        owner="甲段",
                        lo=1,
                        hi=51,
                        valid_from=D(2026, 1, 1),
                    ),
                    Register(
                        owner="乙段",
                        lo=51,
                        hi=101,
                        valid_from=D(2026, 1, 1),
                    ),
                )
            )
        )
        # 用拆分声明在 26、76 处重新切三段
        store.submit(
            Submission(
                declarations=(
                    Split(
                        owner="托管",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 5, 1),
                        split_at=(26, 76),
                        new_owners=("新A", "新B", "新C"),
                    ),
                )
            )
        )
        entries = {
            (e.lo, e.hi): e
            for e in store.as_of(D(2026, 5, 2), hwm=2).entries
        }
        # 中段 [26,76) 横跨甲乙两个旧版本，应同时保留两个来源
        middle = entries[(26, 76)]
        self.assertEqual(len(middle.source_ids), 2)
        source_owners = {
            next(v.owner for v in store.all_versions() if v.version_id == sid)
            for sid in middle.source_ids
        }
        self.assertEqual(source_owners, {"甲段", "乙段"})
        # 左右两段各只有一个来源
        self.assertEqual(len(entries[(1, 26)].source_ids), 1)
        self.assertEqual(len(entries[(76, 101)].source_ids), 1)

    def test_provenance_after_correction_on_split_piece(self) -> None:
        self.store.submit(
            Submission(
                declarations=(
                    Split(
                        owner="老城运",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 3, 1),
                        split_at=(51,),
                        new_owners=("北队", "南队"),
                        reason="拆账",
                    ),
                )
            )
        )
        self.store.submit(
            Submission(
                declarations=(
                    # 对北队一段再追溯纠正
                    Correct(
                        owner="更正后北队",
                        lo=1,
                        hi=51,
                        valid_from=D(2026, 3, 1),
                        reason="北队账单审计纠正",
                    ),
                )
            )
        )
        entry = self.store.lookup(25, D(2026, 4, 1), hwm=3)
        chain = self.store.lineage(entry.version_id)
        kinds = [v.kind for v in chain]
        self.assertEqual(kinds, ["register", "split", "correct"])
        # 南队不受影响
        south = self.store.lookup(80, D(2026, 4, 1), hwm=3)
        self.assertEqual(south.owner, "南队")


if __name__ == "__main__":
    unittest.main()
