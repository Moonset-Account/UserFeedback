"""DeltaOperator 的本地合成数据测试。

运行：python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from delta_operator import (
    AddReading,
    BatchResult,
    CorrectReading,
    DeleteReading,
    DeltaOperator,
    MoveDevice,
    RenameSite,
    SiteActiveCountChanged,
    SiteAlarmChanged,
    content_hash,
)

DEVICE_THRESHOLD = 100
SITE_THRESHOLD = 1000


def new_op() -> DeltaOperator:
    return DeltaOperator(device_active_threshold=DEVICE_THRESHOLD, site_alarm_threshold=SITE_THRESHOLD)


class TestAccumulationAndEvents(unittest.TestCase):
    """正常场景：累计、门槛跨越、事件只在真正变化时发出。"""

    def test_accumulate_and_threshold_crossing_events(self):
        op = new_op()
        r1 = op.apply_batch("b1", [AddReading("d1", "s1", 50)])
        self.assertEqual(r1.status, "applied")
        self.assertEqual(r1.logical_time, 1)
        self.assertEqual(r1.events, ())  # 未达任何门槛

        r2 = op.apply_batch("b2", [AddReading("d1", "s1", 60)])  # d1=110 >= 100
        self.assertEqual(r2.events, (SiteActiveCountChanged("s1", 0, 1),))

        r3 = op.apply_batch("b3", [AddReading("d2", "s1", 200)])  # d2 活跃，站点 310
        self.assertEqual(r3.events, (SiteActiveCountChanged("s1", 1, 2),))

        r4 = op.apply_batch("b4", [AddReading("d3", "s1", 700)])  # 站点 1010 >= 1000
        self.assertEqual(
            r4.events,
            (SiteActiveCountChanged("s1", 2, 3), SiteAlarmChanged("s1", False, True)),
        )
        self.assertEqual(op.site_total("s1"), 1010)
        self.assertEqual(op.active_count("s1"), 3)
        self.assertTrue(op.site_alarm("s1"))

    def test_no_repeat_events_when_nothing_changes(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 1200)])  # 活跃 + 告警
        r = op.apply_batch("b2", [AddReading("d1", "s1", 10)])
        self.assertEqual(r.events, ())  # 状态未变，不重复发

    def test_alarm_deactivation_on_delete(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 1200)])
        r = op.apply_batch("b2", [DeleteReading("d1", "s1", 300)])  # 站点 900
        self.assertEqual(r.events, (SiteAlarmChanged("s1", True, False),))
        self.assertFalse(op.site_alarm("s1"))
        self.assertEqual(op.active_count("s1"), 1)  # d1=900 仍活跃

    def test_correction_updates_totals_and_events(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 90)])
        r = op.apply_batch("b2", [CorrectReading("d1", "s1", 90, 150)])  # 跨过设备门槛
        self.assertEqual(r.events, (SiteActiveCountChanged("s1", 0, 1),))
        self.assertEqual(op.device_total("d1"), 150)
        self.assertEqual(op.site_total("s1"), 150)

    def test_zero_value_batch_commits_without_events(self):
        op = new_op()
        r = op.apply_batch("b1", [AddReading("d1", "s1", 0)])
        self.assertEqual(r.status, "applied")
        self.assertEqual(r.logical_time, 1)
        self.assertEqual(r.events, ())
        self.assertEqual(op.device_total("d1"), 0)


class TestNetChangeWithinBatch(unittest.TestCase):
    """批内先越过再跌回：不得出现短暂报警，只按整批净变化发事件。"""

    def test_site_alarm_cross_and_fall_back_in_one_batch(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 950)])
        r = op.apply_batch(
            "b2",
            [AddReading("d2", "s1", 100), DeleteReading("d2", "s1", 100)],  # 1050 -> 950
        )
        self.assertEqual(r.status, "applied")
        self.assertEqual(r.events, ())
        self.assertFalse(op.site_alarm("s1"))
        self.assertEqual(op.site_total("s1"), 950)

    def test_device_active_cross_and_fall_back_in_one_batch(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 90)])
        r = op.apply_batch(
            "b2",
            [AddReading("d1", "s1", 20), CorrectReading("d1", "s1", 110, 95)],  # 110 -> 95
        )
        self.assertEqual(r.events, ())
        self.assertEqual(op.active_count("s1"), 0)
        self.assertEqual(op.device_total("d1"), 95)

    def test_net_change_only_counts_final_state(self):
        op = new_op()
        # 批内多次往返，最终只跨越一次设备门槛
        r = op.apply_batch(
            "b1",
            [
                AddReading("d1", "s1", 150),
                DeleteReading("d1", "s1", 150),
                AddReading("d1", "s1", 120),
            ],
        )
        self.assertEqual(r.events, (SiteActiveCountChanged("s1", 0, 1),))
        self.assertEqual(op.device_total("d1"), 120)


class TestRenameAndMove(unittest.TestCase):
    """站点更名与设备迁站：带原值的新旧记录，撤回不得扣到新站。"""

    def test_rename_site_moves_totals_and_devices(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 400), AddReading("d2", "s1", 600)])
        r = op.apply_batch("b2", [RenameSite("s1", "s2", 1000)])
        self.assertEqual(r.status, "applied")
        self.assertEqual(
            set(r.events),
            {
                SiteActiveCountChanged("s1", 2, 0),
                SiteAlarmChanged("s1", True, False),
                SiteActiveCountChanged("s2", 0, 2),
                SiteAlarmChanged("s2", False, True),
            },
        )
        self.assertEqual(op.site_total("s1"), 0)
        self.assertEqual(op.site_total("s2"), 1000)  # 撤回未扣到新站
        self.assertEqual(op.device_site("d1"), "s2")
        self.assertEqual(op.device_site("d2"), "s2")
        # 更名后继续累计：基于 1000 而非 0
        op.apply_batch("b3", [AddReading("d1", "s2", 50)])
        self.assertEqual(op.site_total("s2"), 1050)

    def test_rename_with_wrong_original_value_rejected(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 300)])
        r = op.apply_batch("b2", [RenameSite("s1", "s2", 999)])
        self.assertEqual(r.status, "rejected")
        self.assertEqual(op.site_total("s1"), 300)
        self.assertEqual(op.site_total("s2"), 0)
        self.assertEqual(op.device_site("d1"), "s1")
        self.assertEqual(op.logical_time, 1)

    def test_rename_onto_existing_site_rejected(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 300), AddReading("d2", "s2", 10)])
        r = op.apply_batch("b2", [RenameSite("s1", "s2", 300)])
        self.assertEqual(r.status, "rejected")
        self.assertEqual(op.site_total("s1"), 300)
        self.assertEqual(op.site_total("s2"), 10)

    def test_move_device_retraction_not_deducted_from_new_site(self):
        op = new_op()
        op.apply_batch(
            "b1",
            [AddReading("d1", "s1", 120), AddReading("d2", "s1", 80), AddReading("d3", "s2", 500)],
        )
        r = op.apply_batch("b2", [MoveDevice("d1", "s1", "s2", 120)])
        self.assertEqual(r.status, "applied")
        self.assertEqual(
            r.events,
            (SiteActiveCountChanged("s1", 1, 0), SiteActiveCountChanged("s2", 1, 2)),
        )
        self.assertEqual(op.site_total("s1"), 80)   # 撤回只扣原站
        self.assertEqual(op.site_total("s2"), 620)  # 新站只加不扣
        self.assertEqual(op.device_total("d1"), 120)  # 设备累计值原样携带
        self.assertEqual(op.device_site("d1"), "s2")

    def test_move_device_wrong_value_or_site_rejected(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 120)])
        r1 = op.apply_batch("b2", [MoveDevice("d1", "s1", "s2", 999)])
        self.assertEqual(r1.status, "rejected")
        r2 = op.apply_batch("b3", [MoveDevice("d1", "sX", "s2", 120)])
        self.assertEqual(r2.status, "rejected")
        r3 = op.apply_batch("b4", [MoveDevice("dZ", "s1", "s2", 1)])
        self.assertEqual(r3.status, "rejected")
        self.assertEqual(op.site_total("s1"), 120)
        self.assertEqual(op.site_total("s2"), 0)
        self.assertEqual(op.device_site("d1"), "s1")
        self.assertEqual(op.logical_time, 1)


class TestExactlyOnceAndAtomicity(unittest.TestCase):
    """重复投递核对、批号冲突拒绝、整批原子性。"""

    def test_duplicate_batch_is_idempotent(self):
        op = new_op()
        changes = [AddReading("d1", "s1", 150)]
        r1 = op.apply_batch("b1", changes)
        self.assertEqual(r1.status, "applied")
        # 内容相同的新对象列表，仍判定为重复（按内容核对而非对象标识）
        r2 = op.apply_batch("b1", [AddReading("d1", "s1", 150)])
        self.assertEqual(r2.status, "duplicate")
        self.assertEqual(r2.events, ())
        self.assertEqual(op.logical_time, 1)
        self.assertEqual(op.device_total("d1"), 150)

    def test_same_batch_id_different_content_rejected(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 150)])
        r = op.apply_batch("b1", [AddReading("d1", "s1", 151)])
        self.assertEqual(r.status, "rejected")
        self.assertIsNotNone(r.reason)
        self.assertEqual(op.device_total("d1"), 150)  # 状态不变
        self.assertEqual(op.logical_time, 1)
        # 拒绝不污染后续新批号
        r2 = op.apply_batch("b2", [AddReading("d1", "s1", 1)])
        self.assertEqual(r2.status, "applied")

    def test_batch_atomicity_on_validation_error(self):
        op = new_op()
        r = op.apply_batch(
            "b1",
            [AddReading("d1", "s1", 50), DeleteReading("dX", "s1", 10)],  # dX 不存在
        )
        self.assertEqual(r.status, "rejected")
        self.assertEqual(op.device_total("d1"), 0)  # 有效部分也未生效
        self.assertEqual(op.site_total("s1"), 0)
        self.assertEqual(op.logical_time, 0)

    def test_over_delete_and_negative_correction_rejected(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 50)])
        r1 = op.apply_batch("b2", [DeleteReading("d1", "s1", 60)])
        self.assertEqual(r1.status, "rejected")
        r2 = op.apply_batch("b3", [CorrectReading("d1", "s1", 50, -10)])
        self.assertEqual(r2.status, "rejected")
        self.assertEqual(op.device_total("d1"), 50)
        self.assertEqual(op.site_total("s1"), 50)
        self.assertEqual(op.logical_time, 1)

    def test_add_at_wrong_site_rejected(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 10)])
        r = op.apply_batch("b2", [AddReading("d1", "s2", 10)])
        self.assertEqual(r.status, "rejected")
        self.assertEqual(op.site_total("s2"), 0)

    def test_logical_time_only_advances_on_commit(self):
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 10)])
        op.apply_batch("b1", [AddReading("d1", "s1", 10)])  # duplicate
        op.apply_batch("b2", [DeleteReading("dZ", "s1", 1)])  # rejected
        self.assertEqual(op.logical_time, 1)
        op.apply_batch("b3", [AddReading("d1", "s1", 5)])
        self.assertEqual(op.logical_time, 2)


class TestCheckpointAndResume(unittest.TestCase):
    """检查点与续跑：任一已提交时刻可取点，恢复后状态与核对信息一致。"""

    def _build(self) -> DeltaOperator:
        op = new_op()
        op.apply_batch("b1", [AddReading("d1", "s1", 150)])
        op.apply_batch("b2", [AddReading("d2", "s1", 900)])  # 站点 1050，告警
        return op

    def test_checkpoint_restore_and_continue(self):
        op = self._build()
        cp = op.checkpoint()
        op.apply_batch("b3", [AddReading("d3", "s1", 500)])  # 检查点之后的变化

        restored = DeltaOperator.restore(cp)
        self.assertEqual(restored.logical_time, 2)
        self.assertEqual(restored.site_total("s1"), 1050)
        self.assertEqual(restored.device_total("d3"), 0)
        self.assertEqual(restored.checkpoint(), cp)

        # 恢复后续跑：新批次正常生效
        r = restored.apply_batch("b3", [AddReading("d3", "s2", 200)])
        self.assertEqual(r.status, "applied")
        self.assertEqual(r.logical_time, 3)
        self.assertEqual(restored.site_total("s2"), 200)

        # 恢复后重复投递核对信息仍在
        dup = restored.apply_batch("b1", [AddReading("d1", "s1", 150)])
        self.assertEqual(dup.status, "duplicate")
        conflict = restored.apply_batch("b1", [AddReading("d1", "s1", 151)])
        self.assertEqual(conflict.status, "rejected")

    def test_checkpoint_at_any_committed_time(self):
        op = self._build()
        op.apply_batch("b3", [AddReading("d3", "s1", 500)])
        self.assertEqual(op.logical_time, 3)

        cp1 = op.checkpoint_at(1)
        self.assertEqual(cp1.logical_time, 1)
        restored = DeltaOperator.restore(cp1)
        self.assertEqual(restored.site_total("s1"), 150)
        self.assertEqual(restored.device_total("d2"), 0)

        cp0 = op.checkpoint_at(0)
        self.assertEqual(cp0.device_total, {})

        with self.assertRaises(KeyError):
            op.checkpoint_at(99)
        with self.assertRaises(KeyError):
            op.checkpoint_at(-1)

    def test_checkpoint_is_decoupled_and_reusable(self):
        op = self._build()
        cp = op.checkpoint()
        r1 = DeltaOperator.restore(cp)
        r2 = DeltaOperator.restore(cp)  # 同一检查点可多次续跑
        r1.apply_batch("bX", [AddReading("d9", "s9", 1)])
        self.assertEqual(r2.device_total("d9"), 0)  # 两个分支互不影响
        self.assertEqual(r2.checkpoint(), cp)

    def test_restored_branch_produces_same_events_as_original(self):
        op = self._build()
        cp = op.checkpoint()
        changes = [AddReading("d3", "s1", 100)]  # 站点 1150，无新事件；d3 活跃
        r_orig = op.apply_batch("b3", changes)
        r_rest = DeltaOperator.restore(cp).apply_batch("b3", changes)
        self.assertEqual(r_orig, r_rest)


class TestInterleavedBatch(unittest.TestCase):
    """交错情况：一批内多设备多站点混合变更，事件确定且只含真实变化。"""

    def test_mixed_batch_events_are_deterministic(self):
        op = new_op()
        op.apply_batch(
            "b1",
            [AddReading("d1", "s1", 150), AddReading("d2", "s2", 950)],
        )
        r = op.apply_batch(
            "b2",
            [
                AddReading("d2", "s2", 100),          # s2: 1050 告警开，d2 仍活跃
                MoveDevice("d1", "s1", "s2", 150),    # s1 活跃 1->0；s2 活跃 1->2
                AddReading("d3", "s1", 5),            # s1 总量 5，无新事件
            ],
        )
        self.assertEqual(r.status, "applied")
        self.assertEqual(
            r.events,
            (
                SiteActiveCountChanged("s1", 1, 0),
                SiteActiveCountChanged("s2", 1, 2),
                SiteAlarmChanged("s2", False, True),
            ),
        )
        self.assertEqual(op.site_total("s1"), 5)
        self.assertEqual(op.site_total("s2"), 1200)
        self.assertEqual(op.active_count("s1"), 0)
        self.assertEqual(op.active_count("s2"), 2)
        self.assertTrue(op.site_alarm("s2"))

    def test_rename_and_move_in_same_batch(self):
        op = new_op()
        op.apply_batch(
            "b1",
            [AddReading("d1", "s1", 120), AddReading("d2", "s2", 30)],
        )
        r = op.apply_batch(
            "b2",
            [
                RenameSite("s1", "s1r", 120),        # s1 -> s1r
                MoveDevice("d2", "s2", "s1r", 30),   # 迁入更名后的站点
            ],
        )
        self.assertEqual(r.status, "applied")
        self.assertEqual(op.site_total("s1"), 0)
        self.assertEqual(op.site_total("s1r"), 150)
        self.assertEqual(op.site_total("s2"), 0)
        self.assertEqual(op.device_site("d1"), "s1r")
        self.assertEqual(op.device_site("d2"), "s1r")


class TestContentHash(unittest.TestCase):
    def test_content_hash_depends_only_on_content(self):
        a = content_hash([AddReading("d1", "s1", 1), CorrectReading("d1", "s1", 1, 2)])
        b = content_hash([AddReading("d1", "s1", 1), CorrectReading("d1", "s1", 1, 2)])
        c = content_hash([AddReading("d1", "s1", 1), CorrectReading("d1", "s1", 1, 3)])
        d = content_hash([CorrectReading("d1", "s1", 1, 2), AddReading("d1", "s1", 1)])
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertNotEqual(a, d)  # 顺序属于内容的一部分


if __name__ == "__main__":
    unittest.main()
