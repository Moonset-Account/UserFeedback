"""意外重叠整笔拒绝、边界与时间轴交错测试（本地合成数据）。"""

import unittest
from datetime import date, timedelta

from bitemporal import (
    BitemporalStore,
    Correct,
    InvalidBoundaryError,
    NoTargetError,
    OverlapError,
    Register,
    Rename,
    Submission,
)

D = date


class OverlapRejectionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = BitemporalStore()
        self.store.submit(
            Submission(
                declarations=(
                    Register(
                        owner="甲公司",
                        lo=1,
                        hi=51,
                        valid_from=D(2026, 1, 1),
                    ),
                )
            )
        )

    def test_overlapping_spot_ranges_in_one_batch_rejected_whole(self) -> None:
        batch = Submission(
            declarations=(
                Rename(
                    owner="乙公司",
                    lo=1,
                    hi=31,
                    valid_from=D(2026, 2, 1),
                ),
                Rename(
                    owner="丙公司",
                    lo=21,
                    hi=41,  # 与第一条在 21-30 号重叠
                    valid_from=D(2026, 2, 1),
                ),
            )
        )
        with self.assertRaises(OverlapError):
            self.store.submit(batch)
        # 整笔拒绝：高水位不前进，状态保持提交前
        self.assertEqual(self.store.hwm, 1)
        result = self.store.as_of(D(2026, 3, 1), hwm=2)
        self.assertEqual(self.store.hwm, 1)
        self.assertTrue(all(e.owner == "甲公司" for e in result.entries))

    def test_overlap_on_date_axis_rejected_even_when_spots_adjacent(self) -> None:
        # 车位段相邻不重叠，但生效日期区间交叠 → 车位×日期矩形仍重叠
        batch = Submission(
            declarations=(
                Correct(
                    owner="乙公司",
                    lo=1,
                    hi=26,
                    valid_from=D(2026, 1, 1),
                    valid_to=D(2026, 3, 1),
                ),
                Correct(
                    owner="丙公司",
                    lo=1,
                    hi=26,
                    valid_from=D(2026, 2, 1),  # 与第一条日期区间重叠
                    valid_to=D(2026, 4, 1),
                ),
            )
        )
        with self.assertRaises(OverlapError):
            self.store.submit(batch)
        self.assertEqual(self.store.hwm, 1)

    def test_adjacent_spot_and_touching_date_are_not_overlap(self) -> None:
        # 半开区间：车位 [1,26) 与 [26,51)、日期端点相接均不算重叠
        seq = self.store.submit(
            Submission(
                declarations=(
                    Rename(
                        owner="乙公司",
                        lo=1,
                        hi=26,
                        valid_from=D(2026, 1, 1),
                        valid_to=D(2026, 3, 1),
                    ),
                    Rename(
                        owner="丙公司",
                        lo=26,
                        hi=51,
                        valid_from=D(2026, 3, 1),
                    ),
                )
            )
        )
        self.assertEqual(seq, 2)
        # 端点精确查询：2 月 28 日仍为乙，3 月 1 日起甲的登记被第二份声明覆盖
        self.assertEqual(
            self.store.lookup(10, D(2026, 2, 28), hwm=2).owner, "乙公司"
        )
        self.assertEqual(
            self.store.lookup(10, D(2026, 3, 1), hwm=2).owner, "甲公司"
        )
        self.assertEqual(
            self.store.lookup(30, D(2026, 3, 1), hwm=2).owner, "丙公司"
        )

    def test_correct_without_target_rejected(self) -> None:
        with self.assertRaises(NoTargetError):
            self.store.submit(
                Submission(
                    declarations=(
                        Correct(
                            owner="乙公司",
                            lo=80,
                            hi=90,  # 从未登记的车位段
                            valid_from=D(2026, 1, 1),
                        ),
                    )
                )
            )
        # 业务日期完全落在登记生效日之前也算无目标
        with self.assertRaises(NoTargetError):
            self.store.submit(
                Submission(
                    declarations=(
                        Correct(
                            owner="乙公司",
                            lo=1,
                            hi=11,
                            valid_from=D(2020, 1, 1),
                            valid_to=D(2020, 6, 1),
                        ),
                    )
                )
            )
        self.assertEqual(self.store.hwm, 1)

    def test_failed_batch_does_not_consume_water_mark_or_ids(self) -> None:
        ids_before = [v.version_id for v in self.store.all_versions()]
        with self.assertRaises(OverlapError):
            self.store.submit(
                Submission(
                    declarations=(
                        Rename(owner="X", lo=1, hi=30, valid_from=D(2026, 2, 1)),
                        Rename(owner="Y", lo=20, hi=40, valid_from=D(2026, 2, 1)),
                    )
                )
            )
        ids_after = [v.version_id for v in self.store.all_versions()]
        self.assertEqual(ids_before, ids_after)
        # 下一笔成功提交拿到的仍是序号 2
        seq = self.store.submit(
            Submission(
                declarations=(
                    Rename(owner="乙公司", lo=1, hi=11, valid_from=D(2026, 2, 1)),
                )
            )
        )
        self.assertEqual(seq, 2)


class BoundaryValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = BitemporalStore()

    def test_invalid_spot_boundaries(self) -> None:
        for lo, hi in ((5, 5), (10, 9), (-1, 5), (0, 0)):
            with self.subTest(lo=lo, hi=hi):
                with self.assertRaises(InvalidBoundaryError):
                    self.store.submit(
                        Submission(
                            declarations=(
                                Register(
                                    owner="甲",
                                    lo=lo,
                                    hi=hi,
                                    valid_from=D(2026, 1, 1),
                                ),
                            )
                        )
                    )

    def test_invalid_date_boundaries(self) -> None:
        with self.assertRaises(InvalidBoundaryError):
            self.store.submit(
                Submission(
                    declarations=(
                        Register(
                            owner="甲",
                            lo=1,
                            hi=10,
                            valid_from=D(2026, 3, 1),
                            valid_to=D(2026, 3, 1),
                        ),
                    )
                )
            )
        with self.assertRaises(InvalidBoundaryError):
            self.store.submit(
                Submission(
                    declarations=(
                        Register(
                            owner="甲",
                            lo=1,
                            hi=10,
                            valid_from=D(2026, 3, 2),
                            valid_to=D(2026, 3, 1),
                        ),
                    )
                )
            )

    def test_boolean_and_bad_types_rejected(self) -> None:
        with self.assertRaises(InvalidBoundaryError):
            self.store.submit(
                Submission(
                    declarations=(
                        Register(
                            owner="甲",
                            lo=True,  # type: ignore[arg-type]
                            hi=10,
                            valid_from=D(2026, 1, 1),
                        ),
                    )
                )
            )
        with self.assertRaises(InvalidBoundaryError):
            self.store.as_of(D(2026, 1, 1), hwm=-1)

    def test_empty_submission_rejected(self) -> None:
        with self.assertRaises(Exception):
            self.store.submit(Submission(declarations=()))


class InterleavingTest(unittest.TestCase):
    """两条业务时间线与提交时间线交错：晚到的更正只影响过去，不影响未来登记。"""

    def test_retro_correction_does_not_touch_later_registration(self) -> None:
        store = BitemporalStore()
        store.submit(
            Submission(
                declarations=(
                    Register(
                        owner="甲",
                        lo=1,
                        hi=21,
                        valid_from=D(2026, 1, 1),
                        valid_to=D(2026, 6, 1),
                        reason="上半年合同",
                    ),
                )
            )
        )
        store.submit(
            Submission(
                declarations=(
                    Register(
                        owner="乙",
                        lo=1,
                        hi=21,
                        valid_from=D(2026, 6, 1),
                        reason="下半年合同",
                    ),
                )
            )
        )
        # 提交#3 追溯更正 3-4 月的归属，只应改写历史区间
        store.submit(
            Submission(
                declarations=(
                    Correct(
                        owner="丙",
                        lo=1,
                        hi=21,
                        valid_from=D(2026, 3, 1),
                        valid_to=D(2026, 5, 1),
                        reason="3-4 月欠费路段重新归属",
                    ),
                )
            )
        )

        def owner_at(day: date) -> str:
            return store.lookup(10, day, hwm=3).owner

        self.assertEqual(owner_at(D(2026, 2, 1)), "甲")
        self.assertEqual(owner_at(D(2026, 4, 1)), "丙")
        self.assertEqual(owner_at(D(2026, 5, 31)), "甲")
        self.assertEqual(owner_at(D(2026, 6, 1)), "乙")

        # 旧高水位 2 完全看不到追溯更正
        self.assertEqual(store.lookup(10, D(2026, 4, 1), hwm=2).owner, "甲")

        # 更正区间在日期轴上把甲的版本切成两段残余，来源都指向原登记
        versions = store.all_versions()
        clips = [
            v
            for v in versions
            if v.kind == "clip"
            and v.tx_to is None
            and v.valid_from < D(2026, 6, 1)
        ]
        clip_dates = sorted((v.valid_from, v.valid_to) for v in clips)
        self.assertIn((D(2026, 1, 1), D(2026, 3, 1)), clip_dates)
        self.assertIn((D(2026, 5, 1), D(2026, 6, 1)), clip_dates)
        for v in clips:
            self.assertEqual(len(v.source_ids), 1)

    def test_repeated_corrections_accumulate_and_each_water_mark_is_stable(self) -> None:
        store = BitemporalStore()
        store.submit(
            Submission(
                declarations=(
                    Register(owner="甲", lo=1, hi=11, valid_from=D(2026, 1, 1)),
                )
            )
        )
        owners = ["乙", "丙", "丁"]
        for i, owner in enumerate(owners, start=2):
            store.submit(
                Submission(
                    declarations=(
                        Correct(
                            owner=owner,
                            lo=1,
                            hi=11,
                            valid_from=D(2026, 1, 1),
                            reason=f"第{i-1}次纠正",
                        ),
                    )
                )
            )
            # 每个高水位对同一业务日期的查询结果永远稳定
            for hwm in range(1, i + 1):
                expected = "甲" if hwm == 1 else owners[hwm - 2]
                self.assertEqual(
                    store.lookup(5, D(2026, 1, 10), hwm=hwm).owner,
                    expected,
                )
        self.assertEqual(store.lookup(5, D(2026, 1, 10)).owner, "丁")

    def test_many_days_stable_under_repeated_queries(self) -> None:
        store = BitemporalStore()
        store.submit(
            Submission(
                declarations=(
                    Register(owner="甲", lo=1, hi=101, valid_from=D(2026, 1, 1)),
                )
            )
        )
        store.submit(
            Submission(
                declarations=(
                    Correct(
                        owner="乙",
                        lo=40,
                        hi=60,
                        valid_from=D(2026, 1, 1),
                        reason="中段纠正",
                    ),
                )
            )
        )
        day = D(2026, 1, 1)
        seen = {}
        for _ in range(30):
            result = store.as_of(day, hwm=2)
            snapshot = tuple(sorted((e.lo, e.hi, e.owner) for e in result.entries))
            seen.setdefault(snapshot, 0)
            seen[snapshot] += 1
            day += timedelta(days=1)
        self.assertEqual(len(seen), 1)
        self.assertEqual(list(seen.values())[0], 30)


if __name__ == "__main__":
    unittest.main()
