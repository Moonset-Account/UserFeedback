import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from receiver.models import (
    REASON_BAD_KEY,
    REASON_CONFLICT,
    REASON_KEY_UNDISCLOSED,
    REASON_NO_PACKET,
)
from receiver.receiver import OfflineReceiver
from tests.sender_helper import build_chain, make_key, make_packet


def kinds(events):
    return [getattr(e, "kind", type(e).__name__) for e in events]


class KeyDisclosureTest(unittest.TestCase):
    def setUp(self):
        # T=100, d=2, W=3；关闭时刻 (s+5)*100。
        self.chain = build_chain(0, chain_length=8, retention_window=3)
        self.rx = OfflineReceiver(self.chain.config)

    def _admit(self, *slots):
        for s in slots:
            # 上界严格早于披露时刻 (s+2)*100。
            pkt = make_packet(
                self.chain, s, f"msg{s}".encode(), 0, (s + 2) * 100 - 1
            )
            self.rx.handle_packet(pkt)

    def test_out_of_order_high_slot_key_backfills_chain(self):
        self._admit(0, 1, 2, 3)
        events = self.rx.handle_key(make_key(self.chain, 3), observed_at_ms=450)
        self.assertIn("key_accepted", kinds(events))
        # 高点密钥沿链补出 0..3 全部时隙密钥。
        self.assertEqual(set(self.rx.known_keys(0)), {0, 1, 2, 3})
        self.assertEqual([r.slot for r in self.rx.releases], [0, 1, 2, 3])
        self.assertEqual(
            [r.payload for r in self.rx.releases],
            [b"msg0", b"msg1", b"msg2", b"msg3"],
        )

    def test_duplicate_and_conflicting_key_publication(self):
        self._admit(1)
        self.rx.handle_key(make_key(self.chain, 1), observed_at_ms=400)
        dup = self.rx.handle_key(make_key(self.chain, 1), observed_at_ms=420)
        self.assertIn("key_duplicate", kinds(dup))

        from receiver.models import KeyPacket

        conflict = KeyPacket(generation=0, slot=1, key=b"x" * 32)
        ev = self.rx.handle_key(conflict, observed_at_ms=430)
        self.assertIn("key_conflict", kinds(ev))
        rej = [e for e in ev if e.kind == "rejected"]
        self.assertTrue(any(e.reason == REASON_CONFLICT for e in rej))
        # 严格保序：slot 0 未关闭前 slot 1 已认证但暂不释放；
        # 推进时钟关闭 slot 0（关闭时刻 500）后，缺口与消息依次出队。
        self.rx.advance_clock(500)
        self.assertEqual(
            [(m.slot, m.reason) for m in self.rx.missing],
            [(0, REASON_NO_PACKET)],
        )
        self.assertEqual([r.slot for r in self.rx.releases], [1])

    def test_bad_key_rejected_by_chain_check(self):
        from receiver.models import KeyPacket

        ev = self.rx.handle_key(
            KeyPacket(generation=0, slot=2, key=b"z" * 32), observed_at_ms=300
        )
        rej = [e for e in ev if e.kind == "rejected"][0]
        self.assertEqual(rej.reason, REASON_BAD_KEY)
        self.assertEqual(self.rx.known_keys(0), {})

    def test_skipped_slot_gap_becomes_missing_after_window(self):
        # 只有 0、2 的分组，时隙 1 从未出现。
        self._admit(0, 2)
        self.rx.handle_key(make_key(self.chain, 2), observed_at_ms=350)
        # 时钟推进到 600：slot 1 关闭时刻 = 600，clock//100 - 5 = 1。
        self.rx.advance_clock(600)
        slots = [(m.generation, m.slot, m.reason) for m in self.rx.missing]
        self.assertIn((0, 1, REASON_NO_PACKET), slots)
        # 已认证的 0 与 2 仍按序释放。
        self.assertEqual([r.slot for r in self.rx.releases], [0, 2])

    def test_undisclosed_key_at_close_records_key_undisclosed(self):
        self._admit(0, 1)  # 只缓存，不给密钥
        self.rx.advance_clock(500)  # slot 0 关闭时刻 = 500
        missing = [(m.slot, m.reason) for m in self.rx.missing]
        self.assertIn((0, REASON_KEY_UNDISCLOSED), missing)
        self.assertEqual(self.rx.releases, [])

    def test_clock_only_advances_and_never_shrinks(self):
        self.rx.advance_clock(700)
        ev = self.rx.advance_clock(600)  # 倒退的观测被忽略
        self.assertNotIn("clock", kinds(ev))
        self.assertEqual(self.rx.clock_high_water_ms, 700)


if __name__ == "__main__":
    unittest.main()
