"""同拍（相同逻辑时刻）事件测试。"""

import unittest

from optimistic.kernel import OptimisticKernel
from optimistic.scenarios import (
    assert_matches_serial,
    same_tick_scenario,
    serial_execute,
)


class TestSameTick(unittest.TestCase):
    def setUp(self):
        self.initial, self.rule, self.seeds, self.trace = same_tick_scenario()
        self.kernel = OptimisticKernel(self.initial, self.rule).run(self.trace)

    def test_same_tick_rollback_and_ordering(self):
        rollbacks = self.kernel.events("rollback")
        self.assertEqual(len(rollbacks), 1)
        self.assertEqual(rollbacks[0]["to"], [5, "a5"])
        self.assertEqual(rollbacks[0]["canceled"], ["b5"])
        # 审计日志保留完整过程：b5 先被乐观处理，回滚后按 (time, mid) 重演
        p0_journal = [
            (e["time"], e["mid"])
            for e in self.kernel.events("process")
            if e["partition"] == 0
        ]
        self.assertEqual(p0_journal, [(5, "b5"), (5, "a5"), (5, "b5")])
        # 存活状态里的处理顺序（化石回收后历史可能为空，状态 log 是权威结果）
        # 严格按 (time, mid)：a5 在 b5 前
        self.assertEqual(
            self.kernel.state(0)["log"],
            [(5, "a5", 4), (5, "b5", 3)],
        )

    def test_same_tick_downstream_ordering(self):
        self.assertEqual(
            self.kernel.state(1)["log"],
            [(6, "a5.p1", 4), (6, "b5.p1", 7)],
        )

    def test_anti_first_then_annihilation_in_same_tick(self):
        self.assertEqual(len(self.kernel.events("anti_buffered")), 1)
        self.assertEqual(len(self.kernel.events("annihilate")), 1)

    def test_matches_serial_execution_item_by_item(self):
        assert_matches_serial(
            self, self.kernel, self.initial, self.rule, self.seeds
        )

    def test_serial_reference_orders_by_time_then_identity(self):
        ref = serial_execute(self.initial, self.rule, self.seeds)
        p0 = [(t, mid) for (pid, t, mid, _c) in ref.process_order if pid == 0]
        self.assertEqual(p0, [(5, "a5"), (5, "b5")])


if __name__ == "__main__":
    unittest.main()
