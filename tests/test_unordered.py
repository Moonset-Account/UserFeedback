"""乱序投递链路下的整体场景收敛测试（本地内存链路，无真实网络）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _scenario import expected_payload, run_scenario  # noqa: E402


class UnorderedLinkTest(unittest.TestCase):
    def test_reordered_delivery_converges_to_same_result(self):
        """控制帧/数据帧随机乱序投递，最终状态与有序顺跑一致。"""
        baseline, _, _, _ = run_scenario(restart_at=None, ordered=True)
        for seed in (1, 7, 42, 2026):
            with self.subTest(seed=seed):
                state, net, _, _ = run_scenario(
                    restart_at=None, ordered=False, seed=seed
                )
                self.assertEqual(state["delivered"], expected_payload())
                self.assertEqual(state, baseline)
                self.assertEqual(net.pending(), 0)

    def test_reordered_delivery_with_restart(self):
        """乱序链路 + 握手中途重启重放，仍然收敛到顺跑结果。"""
        baseline, _, _, _ = run_scenario(restart_at=None, ordered=True)
        for seed, cp in (
            (3, "pausing"),
            (11, "pause_sent"),
            (99, "resume_sent"),
            (5, "paused2"),
        ):
            with self.subTest(seed=seed, checkpoint=cp):
                state, net, _, _ = run_scenario(
                    restart_at=cp, ordered=False, seed=seed
                )
                self.assertEqual(state, baseline)
                self.assertEqual(net.pending(), 0)


if __name__ == "__main__":
    unittest.main()
