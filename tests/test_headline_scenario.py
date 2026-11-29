"""主场景：整排改名 → 追溯纠正其中一段 → 账单在两个观察时点归属不同。

时间线（全部为本地合成数据）：

* 提交#1 登记 2026-01-01 起 1-100 号车位归属「城东运营」；
* 提交#2 整排改名，2026-02-01 起 1-100 号整体划归「市政停车集团」；
* 提交#3 追溯更正：审计发现 31-60 号 2 月起仍应由「城东运营」收费，
  原因「2 月划转合同未覆盖 31-60 号，追溯纠正」。

账单取 45 号车位、业务日期 2026-03-15：
在高水位 2（只看得到前两笔）时归属市政停车集团；在高水位 3 时回到城东运营。
"""

import unittest
from datetime import date

from bitemporal import (
    BitemporalStore,
    Correct,
    Register,
    Rename,
    Submission,
)

D = date


class HeadlineScenarioTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = BitemporalStore()
        # 提交#1：初次登记
        self.s1 = self.store.submit(
            Submission(
                declarations=(
                    Register(
                        owner="城东运营",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 1, 1),
                        reason="年初首次登记",
                    ),
                )
            )
        )
        # 提交#2：先按整排改名
        self.s2 = self.store.submit(
            Submission(
                declarations=(
                    Rename(
                        owner="市政停车集团",
                        lo=1,
                        hi=101,
                        valid_from=D(2026, 2, 1),
                        reason="2 月整排划转更名",
                    ),
                )
            )
        )
        # 提交#3：后来追溯纠正其中一段（31-60 号）
        self.s3 = self.store.submit(
            Submission(
                declarations=(
                    Correct(
                        owner="城东运营",
                        lo=31,
                        hi=61,
                        valid_from=D(2026, 2, 1),
                        reason="2 月划转合同未覆盖 31-60 号，追溯纠正",
                    ),
                )
            )
        )

    def test_submission_sequence_is_high_water_mark(self) -> None:
        self.assertEqual((self.s1, self.s2, self.s3), (1, 2, 3))
        self.assertEqual(self.store.hwm, 3)

    def test_old_water_mark_still_returns_original_owner(self) -> None:
        # 高水位 2：更正还没发生，45 号在 3 月 15 日属于整排改名后的集团
        old = self.store.lookup(45, D(2026, 3, 15), hwm=2)
        self.assertIsNotNone(old)
        self.assertEqual(old.owner, "市政停车集团")
        self.assertEqual(old.kind, "rename")

        # 高水位 1：连改名都还没发生，仍是城东运营
        oldest = self.store.lookup(45, D(2026, 3, 15), hwm=1)
        self.assertEqual(oldest.owner, "城东运营")
        self.assertEqual(oldest.kind, "register")

    def test_new_water_mark_returns_corrected_owner(self) -> None:
        new = self.store.lookup(45, D(2026, 3, 15), hwm=3)
        self.assertIsNotNone(new)
        self.assertEqual(new.owner, "城东运营")
        self.assertEqual(new.kind, "correct")
        self.assertEqual(new.reason, "2 月划转合同未覆盖 31-60 号，追溯纠正")

    def test_bill_explanation_across_two_observation_points(self) -> None:
        explanation = self.store.explain_bill(
            spot=45,
            business_date=D(2026, 3, 15),
            old_hwm=2,
            new_hwm=3,
        )
        self.assertTrue(explanation.changed)
        self.assertEqual(explanation.old_owner, "市政停车集团")
        self.assertEqual(explanation.new_owner, "城东运营")
        self.assertEqual(len(explanation.reasons), 1)
        self.assertIn("追溯纠正", explanation.reasons[0])
        self.assertIn("高水位 2 时归属「市政停车集团」", explanation.narrative)
        self.assertIn("高水位 3 时归属「城东运营」", explanation.narrative)

    def test_correction_splits_record_and_each_piece_keeps_source(self) -> None:
        # 更正把原 rename 版本在车位维度切成两段残余（1-31 与 61-101），
        # 每段 clip 版本都保留被替换版本的来源。
        result = self.store.as_of(D(2026, 3, 15), hwm=3)
        owners_by_spot = {
            (e.lo, e.hi): e.owner for e in result.entries
        }
        self.assertEqual(
            owners_by_spot,
            {
                (1, 31): "市政停车集团",
                (31, 61): "城东运营",
                (61, 101): "市政停车集团",
            },
        )
        clips = [e for e in result.entries if e.kind == "clip"]
        self.assertEqual(len(clips), 2)
        for clip in clips:
            self.assertEqual(len(clip.source_ids), 1)

        # 更正版本的来源链最终能追溯到初次登记版本
        corrected = self.store.lookup(45, D(2026, 3, 15), hwm=3)
        chain = self.store.lineage(corrected.version_id)
        kinds = [v.kind for v in chain]
        self.assertEqual(kinds[0], "register")
        self.assertIn("rename", kinds)
        self.assertEqual(kinds[-1], "correct")
        chain_ids = [v.version_id for v in chain]
        self.assertEqual(len(chain_ids), len(set(chain_ids)))

    def test_entries_are_disjoint_and_cover_full_row(self) -> None:
        for hwm in (1, 2, 3):
            with self.subTest(hwm=hwm):
                result = self.store.as_of(D(2026, 3, 15), hwm=hwm)
                entries = sorted(result.entries, key=lambda e: e.lo)
                # 无缝、无重叠覆盖 1-100
                self.assertEqual(entries[0].lo, 1)
                self.assertEqual(entries[-1].hi, 101)
                for earlier, later in zip(entries, entries[1:]):
                    self.assertEqual(earlier.hi, later.lo)

    def test_business_date_before_rename_is_untouched_by_rename(self) -> None:
        # 1 月 15 日：改名尚未生效；更正从 2 月 1 日起，也不影响 1 月。
        # 该日期的登记版本在 2 月改名时被切成残余片段（kind=clip），
        # 但归属不变且来源链根仍是初次登记。
        entry = self.store.lookup(45, D(2026, 1, 15), hwm=3)
        self.assertEqual(entry.owner, "城东运营")
        chain = self.store.lineage(entry.version_id)
        self.assertEqual(chain[0].kind, "register")
        self.assertEqual(chain[0].owner, "城东运营")

    def test_default_hwm_uses_latest_visible_commit(self) -> None:
        latest = self.store.lookup(45, D(2026, 3, 15))
        self.assertEqual(latest.owner, "城东运营")
        self.assertEqual(self.store.as_of(D(2026, 3, 15)).hwm, 3)

    def test_unregistered_spot_and_empty_water_mark(self) -> None:
        self.assertIsNone(self.store.lookup(999, D(2026, 3, 15), hwm=3))
        zero = self.store.as_of(D(2026, 3, 15), hwm=0)
        self.assertEqual(zero.entries, ())


if __name__ == "__main__":
    unittest.main()
