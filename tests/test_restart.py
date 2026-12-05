"""两端在封口握手各阶段分别保存并重启后，结果与一次顺跑相同。"""

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from longrpc import Network, ReceiverSession, SenderSession  # noqa: E402

from _scenario import CHECKPOINTS, expected_payload, run_scenario  # noqa: E402


class RestartEquivalenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline, _, _, _ = run_scenario(restart_at=None, ordered=True)

    def _assert_equivalent(self, state):
        # 最终正文
        self.assertEqual(state["delivered"], expected_payload())
        # 与一次顺跑逐字段相同
        self.assertEqual(state, self.baseline)

    def test_restart_at_every_checkpoint(self):
        for cp in CHECKPOINTS:
            with self.subTest(checkpoint=cp):
                state, net, _, _ = run_scenario(restart_at=cp, ordered=True)
                self._assert_equivalent(state)
                self.assertEqual(net.pending(), 0)

    def test_one_sided_restart_sender_only(self):
        """只重启发送端：接收端实例不动，发送端从快照恢复并重放在途日志。"""
        for cp in ("pause_sent", "pausing", "paused", "resume_sent"):
            with self.subTest(checkpoint=cp):
                state, net, _, _ = run_scenario(
                    restart_at=cp, ordered=True, restart_side="sender"
                )
                self._assert_equivalent(state)
                self.assertEqual(net.sender.pause_count, 2)
                self.assertEqual(net.receiver.pause_count, 2)

    def test_one_sided_restart_receiver_only(self):
        """只重启接收端：发送端实例不动，接收端从快照恢复并重放在途日志。"""
        for cp in ("pause_sent", "pausing", "paused", "resume2_sent"):
            with self.subTest(checkpoint=cp):
                state, net, _, _ = run_scenario(
                    restart_at=cp, ordered=True, restart_side="receiver"
                )
                self._assert_equivalent(state)
                self.assertEqual(net.sender.pause_count, 2)
                self.assertEqual(net.receiver.pause_count, 2)

    def test_snapshot_round_trip_is_faithful(self):
        """快照内容可独立恢复，恢复后记账字段完全一致。"""
        _, net, snapshots, _ = run_scenario(restart_at=None, ordered=True)
        for name, (s_snap, r_snap) in snapshots.items():
            with self.subTest(snapshot=name):
                s2 = SenderSession.restore(copy.deepcopy(s_snap))
                r2 = ReceiverSession.restore(copy.deepcopy(r_snap))
                self.assertEqual(s2.snapshot(), s_snap)
                self.assertEqual(r2.snapshot(), r_snap)

    def test_restart_replays_old_frames_without_protocol_error(self):
        """重放日志包含已处理过的旧帧，整个过程不得抛协议错误。"""
        state, net, _, _ = run_scenario(restart_at="pausing", ordered=True)
        # 日志里存在重复帧（重放导致），状态机必须全部幂等消化
        self.assertGreater(len(net.logged_frames()), 0)
        self.assertEqual(state["delivered"], expected_payload())


if __name__ == "__main__":
    unittest.main()
