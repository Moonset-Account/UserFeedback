"""乱序控制帧与重复 DATA 帧的重放接口测试。"""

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
from longrpc.frames import frame_from_dict  # noqa: E402


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.sender = SenderSession(frame_size=4, initial_grant=0)
        self.receiver = ReceiverSession(frame_size=4, initial_window=16)
        self.net = Network(self.sender, self.receiver)
        self.net.run_until_idle()  # 初始 GRANT 投递
        self.sender.offer(b"abcdefgh")
        self.net.run_until_idle()
        self.receiver.read()
        self.net.run_until_idle()

    def test_duplicate_data_frames_are_idempotent(self):
        """重复 DATA 重放：不重复记账，负载不一致则协议错误。"""
        first = DataFrame(gen=0, offset=0, data=b"abcd")
        # 已通过链路处理过一次，再直接重放同样的帧
        self.receiver.on_frame(first)
        self.receiver.on_frame(first)
        self.assertEqual(self.receiver.recv, 8)
        self.assertEqual(self.receiver.consumed, 8)

        # 同偏移不同负载 -> 协议错误
        with self.assertRaises(ProtocolError):
            self.receiver.on_frame(
                DataFrame(gen=0, offset=0, data=b"zzzz")
            )

    def test_duplicate_ack_and_grant_are_idempotent(self):
        self.sender.on_frame(AckFrame(gen=0, ack=4))
        self.assertEqual(self.sender.acked, 8)  # 旧 ACK 被忽略
        self.sender.on_frame(AckFrame(gen=0, ack=8))
        self.assertEqual(self.sender.acked, 8)

        # setUp 中 read() 已触发追加 GRANT：consumed 8 + window 16 = 24
        self.assertEqual(self.sender.granted, 24)
        self.sender.on_frame(GrantFrame(gen=0, granted=12))  # 旧 GRANT 忽略
        self.assertEqual(self.sender.granted, 24)
        self.sender.on_frame(GrantFrame(gen=0, granted=32))
        self.assertEqual(self.sender.granted, 32)

        # 超出 sent 的 ACK 是协议错误
        with self.assertRaises(ProtocolError):
            self.sender.on_frame(AckFrame(gen=0, ack=99))

    def test_replay_full_frame_log_on_restored_instances(self):
        """把链路持久日志完整喂给快照恢复出的新实例，结果收敛一致。"""
        log_s2r = list(self.net.s2r.log)
        log_r2s = list(self.net.r2s.log)

        # 模拟两端同时重启：从快照恢复（带全部记账/去重状态），再重放日志
        new_sender = SenderSession.restore(self.sender.snapshot())
        new_receiver = ReceiverSession.restore(self.receiver.snapshot())
        # 交叉重放两遍，模拟重启后日志回放 + 对端再次重发
        for _ in range(2):
            for item in log_r2s:
                new_sender.on_frame(frame_from_dict(item))
            for item in log_s2r:
                new_receiver.on_frame(frame_from_dict(item))

        self.assertEqual(new_sender.sent, 8)
        self.assertEqual(new_sender.acked, 8)
        self.assertEqual(new_receiver.recv, 8)
        self.assertEqual(new_receiver.consumed, 8)

    def test_out_of_order_control_frames(self):
        """控制帧乱序：旧代 GRANT、过期 nonce 的 PAUSE/SEAL 安全忽略。"""
        # 先完成一轮暂停/恢复
        self.receiver.pause_request()
        self.net.run_until_idle()
        self.receiver.read()
        self.net.run_until_idle()
        self.assertEqual(self.receiver.state, State.PAUSED)
        self.receiver.resume(window=16)
        self.net.run_until_idle()
        self.assertEqual(self.sender.gen, 1)
        self.assertEqual(self.receiver.gen, 1)

        # 旧代 GRANT 乱序到达：不改变新代额度
        self.sender.on_frame(GrantFrame(gen=0, granted=999))
        self.assertNotEqual(self.sender.granted, 999)

        # 已完成握手的旧 PAUSE（nonce=1）重放：不重新进入暂停
        self.sender.on_frame(PauseFrame(gen=0, nonce=1, seal=8))
        self.assertEqual(self.sender.state, State.OPEN)

        # 旧 SEAL 重放到接收端：nonce 已封口，幂等返回
        self.receiver.on_frame(SealFrame(gen=0, nonce=1, seal=8))
        self.assertEqual(self.receiver.state, State.OPEN)

        # 旧 RESUME 重放到发送端：nonce 已恢复，幂等返回
        grant_now = self.sender.granted
        self.sender.on_frame(
            ResumeFrame(gen=1, nonce=1, granted=grant_now, window=16)
        )
        self.assertEqual(self.sender.granted, grant_now)

    def test_seal_mismatch_on_replay_is_error(self):
        self.receiver.pause_request()
        self.net.run_until_idle()
        self.receiver.read()
        self.net.run_until_idle()
        # 同 nonce 重放一个越过提议上界的 SEAL -> 协议错误
        upper = self.receiver.proposed_seal
        with self.assertRaises(ProtocolError):
            self.receiver.on_frame(
                SealFrame(gen=0, nonce=1, seal=upper + 1)
            )
        # 乱序到达的更小旧封口线则幂等忽略，不报错
        self.receiver.on_frame(SealFrame(gen=0, nonce=1, seal=0))

    def test_generation_mismatch_future_data_is_error(self):
        # 未来代 DATA：接收端还在 gen 0
        with self.assertRaises(ProtocolError):
            self.receiver.on_frame(
                DataFrame(gen=5, offset=0, data=b"x")
            )

    def test_pause_request_is_idempotent(self):
        frame1 = self.receiver.pause_request()
        frame2 = self.receiver.pause_request()
        self.assertEqual(frame1, frame2)
        self.assertEqual(self.receiver.pause_count, 1)
        self.net.run_until_idle()
        # 发送端收到重复 PAUSE 也不重复计数
        self.net.drain()
        self.assertEqual(self.sender.pause_count, 1)


if __name__ == "__main__":
    unittest.main()
