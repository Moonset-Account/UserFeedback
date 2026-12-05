"""正常顺跑场景：三条边界记账、累计额度不变量、小窗口恢复行为。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from longrpc import (  # noqa: E402
    AckFrame,
    DataFrame,
    GrantFrame,
    Network,
    ReceiverSession,
    SenderSession,
    State,
)

from _scenario import (  # noqa: E402
    INITIAL_WINDOW,
    P1,
    P3,
    expected_payload,
    run_scenario,
)


class StraightRunTest(unittest.TestCase):
    def test_final_state_matches_single_run_semantics(self):
        state, net, _, _ = run_scenario(restart_at=None, ordered=True)
        s, r = state["sender"], state["receiver"]

        # 应用看到的正文与一次顺跑完全相同
        self.assertEqual(state["delivered"], expected_payload())

        # 三条边界：确认已消费(acked/consumed)、已经收到(recv)、已经发送(sent)
        self.assertEqual(s["sent"], r["recv"])
        self.assertEqual(s["sent"], r["consumed"])
        self.assertEqual(s["acked"], r["consumed"])
        self.assertEqual(s["sent"], len(expected_payload()))

        # 暂停次数：两轮握手，两端各记 2 次
        self.assertEqual(s["pause_count"], 2)
        self.assertEqual(r["pause_count"], 2)

        # 最终都在开放代，没有遗留缺口/待发
        self.assertEqual(s["state"], State.OPEN.name)
        self.assertEqual(r["state"], State.OPEN.name)
        self.assertEqual(s["pending"], b"")
        self.assertEqual(r["ready"], b"")
        self.assertEqual(r["buffer_gaps"], 0)
        self.assertEqual(net.pending(), 0)

    def test_grant_invariant_holds_throughout(self):
        """发送端任何时刻 sent <= granted；接收端 recv <= granted。"""
        sender = SenderSession(frame_size=8, initial_grant=0)
        receiver = ReceiverSession(frame_size=8, initial_window=20)
        net = Network(sender, receiver)

        net.run_until_idle()
        self.assertEqual(sender.granted, 20)
        sender.offer(b"x" * 100)
        # 初始窗口 20：最多发 20 字节
        net.drain()
        self.assertEqual(sender.sent, 20)
        self.assertLessEqual(sender.sent, sender.granted)

        for _ in range(10):
            net.run_until_idle()
            self.assertLessEqual(sender.sent, sender.granted)
            self.assertLessEqual(receiver.recv, receiver.granted)
            receiver.read(5)
        # 再跑若干轮，让 GRANT/ACK 反馈把剩余数据全部排空
        for _ in range(40):
            net.run_until_idle()
            if receiver.ready:
                receiver.read()
        net.run_until_idle()
        self.assertEqual(receiver.consumed, 100)
        self.assertEqual(sender.sent, 100)
        self.assertEqual(sender.acked, 100)

    def test_small_resume_window_caps_new_sending(self):
        """恢复窗口 8：应用读数据之前，恢复后新正文一个字节都不能新增。"""
        state, net, _, sent_before_reads = run_scenario(
            restart_at=None, ordered=True
        )
        # P3 在小窗口恢复后 offer；读到正文前发送边界未越过旧封口
        self.assertLessEqual(sent_before_reads, state["sender"]["sent"])

        # 单独构造：小窗口恢复后窗口用尽即停，消费后追加 GRANT 再放行
        sender = SenderSession(frame_size=4, initial_grant=0)
        receiver = ReceiverSession(frame_size=4, initial_window=8)
        net = Network(sender, receiver)
        net.run_until_idle()
        sender.offer(b"a" * 8)
        net.run_until_idle()
        self.assertEqual(sender.sent, 8)
        receiver.read()
        net.run_until_idle()

        receiver.pause_request()
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()
        self.assertEqual(receiver.state, State.PAUSED)
        # 发送端靠 ACK 到封口线进入 PAUSED（幂等重发同一 ACK 即可驱动）
        sender.on_frame(AckFrame(gen=0, ack=8))
        self.assertEqual(sender.state, State.PAUSED)

        receiver.resume(window=4)  # 窗口只有 4
        net.run_until_idle()
        sender.offer(b"b" * 20)
        net.run_until_idle()
        self.assertEqual(sender.sent, 8 + 4)  # 旧 8 字节 + 新窗口 4 字节
        self.assertLessEqual(sender.sent, sender.granted)

        # 应用持续读取：每轮 read 触发 ACK + 追加 GRANT，反馈驱动剩余数据流出
        for _ in range(20):
            net.run_until_idle()
            if not receiver.ready and not net.pending():
                break
            receiver.read()
        net.run_until_idle()
        self.assertEqual(sender.sent, 28)  # 旧 8 + 新 20
        self.assertEqual(receiver.consumed, 28)
        self.assertEqual(receiver.read(), b"")

    def test_boundary_bookkeeping_on_partial_reads(self):
        """分段读取时 acked/consumed 同步推进，ready 暂存连续数据。"""
        sender = SenderSession(frame_size=5, initial_grant=0)
        receiver = ReceiverSession(frame_size=5, initial_window=50)
        net = Network(sender, receiver)
        net.run_until_idle()

        sender.offer(b"0123456789abc")  # 13 字节
        net.run_until_idle()
        self.assertEqual(receiver.recv, 13)
        first = receiver.read(4)
        net.run_until_idle()
        self.assertEqual(first, b"0123")
        self.assertEqual(receiver.consumed, 4)
        self.assertEqual(sender.acked, 4)
        self.assertEqual(bytes(receiver.ready), b"456789abc")

        second = receiver.read(100)
        net.run_until_idle()
        self.assertEqual(second, b"456789abc")
        self.assertEqual(receiver.consumed, 13)
        self.assertEqual(sender.acked, 13)
        self.assertEqual(sender.sent, 13)

    def test_frames_carry_cumulative_offsets_across_generations(self):
        """新代从封口线继续编号，偏移不回零。"""
        sender = SenderSession(frame_size=4, initial_grant=0)
        receiver = ReceiverSession(frame_size=4, initial_window=16)
        net = Network(sender, receiver)
        net.run_until_idle()
        sender.offer(b"abcdefgh")  # 8 字节
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()

        data_offsets = [f["offset"] for f in net.s2r.log if f["kind"] == "DATA"]
        self.assertEqual(data_offsets, [0, 4])

        receiver.pause_request()
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()
        seal = next(f for f in net.s2r.log if f["kind"] == "SEAL")
        self.assertEqual(seal["seal"], 8)

        receiver.resume(window=16)
        net.run_until_idle()
        sender.offer(b"ijkl")
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()

        post_resume = [
            f for f in net.s2r.log if f["kind"] == "DATA" and f["gen"] == 1
        ]
        self.assertEqual([f["offset"] for f in post_resume], [8])  # 接着封口线
        self.assertEqual(sender.gen, 1)
        self.assertEqual(receiver.gen, 1)


if __name__ == "__main__":
    unittest.main()
