"""srp 模块的单元测试：正常场景、边界拒绝、并发交错与确认重投。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import srp
from srp import AuthError, SrpClient, SrpServer


def run_handshake(server, client, account="alice"):
    """完整走一次握手，返回 (M2, receipt, 客户端接受的回执)。"""
    handle, A = client.start()
    salt, sid, B = server.begin(account, A)
    m1 = client.respond(handle, salt, sid, B)
    m2, receipt = server.confirm(sid, m1)
    accepted = client.finalize(handle, m2, receipt)
    return m2, receipt, accepted


class TestNormalFlow(unittest.TestCase):
    def setUp(self):
        self.server = SrpServer()
        self.server.register("alice", "correct horse battery staple")

    def test_successful_login_issues_receipt(self):
        client = SrpClient("alice", "correct horse battery staple")
        m2, receipt, accepted = run_handshake(self.server, client)
        self.assertTrue(receipt.startswith("receipt:"))
        self.assertEqual(receipt, accepted)
        self.assertEqual(len(m2), 64)  # SHA-256 hex

    def test_server_stores_only_salt_and_verifier(self):
        salt, v = self.server._users["alice"]
        self.assertIsInstance(salt, bytes)
        x = srp.compute_x("alice", salt, "correct horse battery staple")
        self.assertEqual(v, pow(srp.G, x, srp.N))
        # 存储中不出现口令本身
        self.assertNotIn("correct horse", repr(self.server._users))

    def test_wrong_password_rejected(self):
        client = SrpClient("alice", "wrong password")
        handle, A = client.start()
        salt, sid, B = self.server.begin("alice", A)
        m1 = client.respond(handle, salt, sid, B)
        with self.assertRaises(AuthError):
            self.server.confirm(sid, m1)

    def test_unknown_account_rejected(self):
        with self.assertRaises(AuthError):
            self.server.begin("mallory", 12345)

    def test_tampered_confirmation_rejected(self):
        client = SrpClient("alice", "correct horse battery staple")
        handle, A = client.start()
        salt, sid, B = self.server.begin("alice", A)
        client.respond(handle, salt, sid, B)
        with self.assertRaises(AuthError):
            self.server.confirm(sid, "0" * 64)

    def test_direction_distinguished_confirmations(self):
        # 客户端证明不能当作服务端证明使用（方向区分）
        client = SrpClient("alice", "correct horse battery staple")
        handle, A = client.start()
        salt, sid, B = self.server.begin("alice", A)
        m1 = client.respond(handle, salt, sid, B)
        m2, receipt = self.server.confirm(sid, m1)
        self.assertNotEqual(m1, m2)
        with self.assertRaises(AuthError):
            client.finalize(handle, m1, receipt)  # 用 M1 冒充 M2


class TestBoundaryRejections(unittest.TestCase):
    def setUp(self):
        self.server = SrpServer()
        self.server.register("alice", "pw")

    def test_zero_A_rejected(self):
        with self.assertRaises(AuthError):
            self.server.begin("alice", 0)

    def test_multiple_of_N_A_rejected(self):
        with self.assertRaises(AuthError):
            self.server.begin("alice", 2 * srp.N)

    def test_zero_B_rejected_by_client(self):
        client = SrpClient("alice", "pw")
        handle, _A = client.start()
        with self.assertRaises(AuthError):
            client.respond(handle, b"\x00" * 16, "sid", 0)
        with self.assertRaises(AuthError):
            client.respond(handle, b"\x00" * 16, "sid", srp.N)

    def test_zero_u_rejected_on_server(self):
        # 模拟转录摘要退化为 0 的边界情况
        with mock.patch("srp.compute_u", return_value=0):
            with self.assertRaises(AuthError):
                self.server.begin("alice", pow(srp.G, 7, srp.N))

    def test_zero_u_rejected_on_client(self):
        client = SrpClient("alice", "pw")
        handle, _A = client.start()
        with mock.patch("srp.compute_u", return_value=0):
            with self.assertRaises(AuthError):
                client.respond(handle, b"\x01" * 16, "sid", pow(srp.G, 9, srp.N))

    def test_expired_session_rejected(self):
        now = [1000.0]
        server = SrpServer(timeout=30.0, clock=lambda: now[0])
        server.register("alice", "pw")
        client = SrpClient("alice", "pw")
        handle, A = client.start()
        salt, sid, B = server.begin("alice", A)
        m1 = client.respond(handle, salt, sid, B)
        now[0] += 31.0  # 超过超时窗口
        with self.assertRaises(AuthError):
            server.confirm(sid, m1)
        # 超时后会话被清除，再次确认同样拒绝
        with self.assertRaises(AuthError):
            server.confirm(sid, m1)

    def test_unknown_session_rejected(self):
        with self.assertRaises(AuthError):
            self.server.confirm("no-such-session", "0" * 64)


class TestInterleavedAndReplay(unittest.TestCase):
    def setUp(self):
        self.server = SrpServer()
        self.server.register("alice", "pw")
        self.client = SrpClient("alice", "pw")

    def test_interleaved_concurrent_handshakes(self):
        # 同一账号同时发起两次握手
        h1, A1 = self.client.start()
        h2, A2 = self.client.start()
        salt1, sid1, B1 = self.server.begin("alice", A1)
        salt2, sid2, B2 = self.server.begin("alice", A2)
        self.assertNotEqual(sid1, sid2)
        # 确认消息交错到达：先完成第二个会话，再完成第一个
        m1_1 = self.client.respond(h1, salt1, sid1, B1)
        m1_2 = self.client.respond(h2, salt2, sid2, B2)
        m2_2, receipt2 = self.server.confirm(sid2, m1_2)
        m2_1, receipt1 = self.server.confirm(sid1, m1_1)
        # 双方各自得到正确结果，回执互不相同
        self.assertEqual(self.client.finalize(h1, m2_1, receipt1), receipt1)
        self.assertEqual(self.client.finalize(h2, m2_2, receipt2), receipt2)
        self.assertNotEqual(receipt1, receipt2)

    def test_cross_session_confirmation_rejected(self):
        # 会话 1 的确认值不能用于会话 2
        h1, A1 = self.client.start()
        h2, A2 = self.client.start()
        salt1, sid1, B1 = self.server.begin("alice", A1)
        salt2, sid2, B2 = self.server.begin("alice", A2)
        m1_1 = self.client.respond(h1, salt1, sid1, B1)
        with self.assertRaises(AuthError):
            self.server.confirm(sid2, m1_1)

    def test_replay_completed_confirmation_returns_same_receipt(self):
        handle, A = self.client.start()
        salt, sid, B = self.server.begin("alice", A)
        m1 = self.client.respond(handle, salt, sid, B)
        m2_first, receipt_first = self.server.confirm(sid, m1)
        # 重投已完成的同一确认：幂等返回原 M2 与原回执
        m2_again, receipt_again = self.server.confirm(sid, m1)
        self.assertEqual(m2_first, m2_again)
        self.assertEqual(receipt_first, receipt_again)
        # 已完成会话收到不符的确认值则拒绝
        with self.assertRaises(AuthError):
            self.server.confirm(sid, "f" * 64)

    def test_duplicate_session_id_rejected(self):
        _h, A = self.client.start()
        self.server.begin("alice", A, session_id="fixed-sid")
        with self.assertRaises(AuthError):
            self.server.begin("alice", A, session_id="fixed-sid")


if __name__ == "__main__":
    unittest.main()
