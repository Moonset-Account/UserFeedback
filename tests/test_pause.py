"""暂停/恢复封口握手的状态机专项测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from longrpc import (  # noqa: E402
    AckFrame,
    DataFrame,
    GrantFrame,
    Network,
    PauseFrame,
    ProtocolError,
    ReceiverSession,
    ResumeFrame,
    SealFrame,
    SenderSession,
    State,
)


class PauseHandshakeTest(unittest.TestCase):
    def _build(self, frame_size=4, window=16):
        sender = SenderSession(frame_size=frame_size, initial_grant=0)
        receiver = ReceiverSession(
            frame_size=frame_size, initial_window=window
        )
        net = Network(sender, receiver)
        net.run_until_idle()
        return sender, receiver, net

    def test_seal_line_caps_in_flight_old_generation(self):
        sender, receiver, net = self._build()
        sender.offer(b"abcdefgh")  # 8 字节全部发完
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()

        receiver.pause_request()
        net.run_until_idle()
        # 发送端确认的封口线 == 已发送边界（无 pending 时）
        self.assertEqual(sender.seal, 8)
        self.assertEqual(receiver.seal, 8)
        # 接收端旧代数据已消费到封口线，进入 PAUSED
        self.assertEqual(receiver.state, State.PAUSED)
        # 发送端进入 PAUSING；由对端 ACK 到封口线后推进到 PAUSED
        self.assertEqual(sender.state, State.PAUSING)
        sender.on_frame(AckFrame(gen=0, ack=8))
        self.assertEqual(sender.state, State.PAUSED)
        self.assertEqual(receiver.state, State.PAUSED)

    def test_seal_includes_data_queued_during_handshake(self):
        """握手期间发送端新 offer 的数据计入封口线（仍是旧代在途）。"""
        sender, receiver, net = self._build(window=32)
        sender.offer(b"abcd")  # 4
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()

        receiver.pause_request()  # 提议上界 32
        net.drain()
        # PAUSE 尚未投递时再 offer 8 字节
        sender.offer(b"efghijkl")
        net.run_until_idle()
        self.assertEqual(sender.seal, 12)  # 4 已发 + 8 排队
        self.assertEqual(sender.sent, 12)
        receiver.read()
        net.run_until_idle()
        self.assertEqual(receiver.state, State.PAUSED)
        self.assertEqual(receiver.consumed, 12)

        # 新代从封口线 12 继续编号
        receiver.resume(window=16)
        net.run_until_idle()
        sender.offer(b"mnop")
        net.run_until_idle()
        data_g1 = [f for f in net.s2r.log if f["kind"] == "DATA" and f["gen"] == 1]
        self.assertEqual([f["offset"] for f in data_g1], [12])
        receiver.read()
        net.run_until_idle()
        self.assertEqual(receiver.consumed, 16)

    def test_data_crossing_seal_is_rejected(self):
        sender, receiver, net = self._build(window=32)
        sender.offer(b"abcd")
        net.run_until_idle()
        receiver.read()
        net.run_until_idle()
        receiver.pause_request()
        net.run_until_idle()
        # PAUSING：封口提议上界 = max(granted, recv) = max(36, 4) = 36，
        # 越过提议上界的 DATA 被拒
        self.assertEqual(receiver.proposed_seal, 36)
        with self.assertRaises(ProtocolError):
            receiver.on_frame(
                DataFrame(gen=0, offset=36, data=b"xx")
            )
        # 越过累计额度 granted 的 DATA 同样被拒
        with self.assertRaises(ProtocolError):
            receiver.on_frame(
                DataFrame(gen=0, offset=20, data=b"y" * 20)
            )

    def test_resume_before_pause_is_error(self):
        sender, receiver, net = self._build()
        with self.assertRaises(ProtocolError):
            receiver.resume(window=8)
        with self.assertRaises(ProtocolError):
            sender.on_frame(
                ResumeFrame(gen=0, nonce=99, granted=0, window=8)
            )

    def test_pause_nonce_correlation(self):
        sender, receiver, net = self._build()
        # 不匹配任何在途握手的 RESUME -> 协议错误
        with self.assertRaises(ProtocolError):
            sender.on_frame(
                ResumeFrame(gen=0, nonce=42, granted=0, window=4)
            )

    def test_drain_first_when_resume_grant_belows_backlog(self):
        """合成可达场景：恢复额度小于尚未消费的历史积压。

        正常握手要求 PAUSED 时积压已清空；这里用发送端快照/手工帧模拟
        “ACK 尚未回到发送端、恢复额度已经下发”的交错：sender.sent=8、
        acked=0，恢复 granted=4 < sent，发送端必须先消化积压，不新增发送。
        """
        sender = SenderSession(frame_size=4, initial_grant=8)
        sender.offer(b"abcdefgh")
        sender.pump()
        self.assertEqual(sender.sent, 8)
        self.assertEqual(sender.acked, 0)

        # 制造一个已完成暂停握手的发送端状态（ACK=8 让它进入 PAUSED）
        sender.on_frame(PauseFrame(gen=0, nonce=1, seal=8))
        sender.on_frame(AckFrame(gen=0, ack=8))
        self.assertEqual(sender.state, State.PAUSED)
        self.assertEqual(sender.seal, 8)
        # 手工回退 acked，模拟“接收端已消费、但 ACK 在恢复之后才到发送端”
        # 的重启交错：sent=8、acked=0，历史积压 8 字节尚未被发送端记账消化
        sender.acked = 0

        # 恢复基线只有 4，严格小于在途积压 8
        sender.offer(b"ijkl")  # 应用还想发新数据
        sender.on_frame(
            ResumeFrame(gen=1, nonce=1, granted=4, window=4)
        )
        self.assertEqual(sender.state, State.OPEN)
        self.assertTrue(sender.drain_first)
        self.assertEqual(sender.granted, 4)
        # 先消化积压：新数据一个字节都不能发
        self.assertEqual(sender.sent, 8)
        self.assertEqual(bytes(sender.pending), b"ijkl")

        # 消费 4 字节但积压仍 > 0，依旧不能发新数据
        sender.on_frame(AckFrame(gen=1, ack=4))
        self.assertEqual(sender.sent, 8)
        self.assertTrue(sender.drain_first)

        # 积压清空（ACK=8）：仍受 granted=4 < sent=8 限制，直到追加 GRANT
        sender.on_frame(AckFrame(gen=1, ack=8))
        self.assertFalse(sender.drain_first)
        self.assertEqual(sender.sent, 8)
        sender.on_frame(GrantFrame(gen=1, granted=16))
        self.assertEqual(sender.sent, 12)  # 新数据现在才发出
        self.assertEqual(bytes(sender.pending), b"")

    def test_drain_first_end_to_end_via_network(self):
        """完整双端链路：恢复额度小于历史积压，先消化积压再新增发送。"""
        sender = SenderSession(frame_size=4, initial_grant=16)
        receiver = ReceiverSession(frame_size=4, initial_window=16)
        net = Network(sender, receiver)
        net.run_until_idle()

        # 发 16 字节但接收端不消费：sent=16、acked=0，历史积压 16
        payload = b"0123456789abcdef"
        sender.offer(payload)
        net.run_until_idle()
        self.assertEqual(sender.sent, 16)
        self.assertEqual(sender.acked, 0)
        self.assertEqual(receiver.recv, 16)
        self.assertEqual(receiver.consumed, 0)

        # 暂停封口（发送端视角），随后用低于积压的额度 8 恢复
        sender.on_frame(PauseFrame(gen=0, nonce=1, seal=16))
        new_payload = b"new-data-block"  # 14 字节
        sender.offer(new_payload)
        sender.on_frame(ResumeFrame(gen=1, nonce=1, granted=8, window=8))
        self.assertTrue(sender.drain_first)
        self.assertEqual(sender.sent, 16)  # 积压未消化，新数据一个字节不发
        self.assertEqual(bytes(sender.pending), new_payload)

        # ACK 逐步消化积压，期间 sent 不增长
        sender.on_frame(AckFrame(gen=1, ack=8))
        self.assertTrue(sender.drain_first)
        self.assertEqual(sender.sent, 16)
        sender.on_frame(AckFrame(gen=1, ack=16))
        self.assertFalse(sender.drain_first)

        # 积压清空，但 granted=8 < sent=16 仍卡住；追加 GRANT 后新数据才发
        sender.on_frame(GrantFrame(gen=1, granted=40))
        self.assertEqual(sender.sent, 30)
        self.assertEqual(bytes(sender.pending), b"")

    def test_app_pause_count_matches_across_endpoints(self):
        """应用看到的暂停次数：两端对每轮握手各计一次，重放不重复。"""
        sender, receiver, net = self._build()
        for i in range(3):
            sender.offer(bytes([i]) * 8)
            net.run_until_idle()
            receiver.read()
            net.run_until_idle()
            receiver.pause_request()
            net.run_until_idle()
            receiver.read()
            net.run_until_idle()
            receiver.resume(window=16)
            net.run_until_idle()
        self.assertEqual(receiver.pause_count, 3)
        self.assertEqual(sender.pause_count, 3)
        self.assertEqual(receiver.gen, 3)
        self.assertEqual(sender.gen, 3)


if __name__ == "__main__":
    unittest.main()
