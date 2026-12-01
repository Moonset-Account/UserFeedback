import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from receiver.models import (
    REASON_BAD_TAG,
    REASON_KEY_ALREADY_KNOWN,
    REASON_LATE_ARRIVAL,
)
from receiver.receiver import OfflineReceiver, REPLAY_REJECTED_REDELIVERY
from tests.sender_helper import (
    build_chain,
    make_key,
    make_packet,
    make_tampered_packet,
)


def kinds(events):
    return [getattr(e, "kind", type(e).__name__) for e in events]


class AdmissionTest(unittest.TestCase):
    def setUp(self):
        # T=100ms, d=2, W=3；时隙 s 披露时刻 = (s+2)*100
        self.chain = build_chain(
            0, chain_length=6, slot_length_ms=100,
            disclosure_delay=2, retention_window=3,
        )
        self.rx = OfflineReceiver(self.chain.config)

    def test_strict_boundary_upper_equals_disclosure_is_rejected(self):
        # slot 1 披露时刻 = 300；上界恰好 300 -> 不满足“严格早于”。
        pkt = make_packet(self.chain, 1, b"edge", 250, 300)
        events = self.rx.handle_packet(pkt)
        self.assertIn("rejected", kinds(events))
        rej = [e for e in events if e.kind == "rejected"][0]
        self.assertEqual(rej.reason, REASON_LATE_ARRIVAL)
        self.assertEqual(self.rx.releases, [])

    def test_upper_just_before_disclosure_is_admitted_and_verified(self):
        # 上界 299 < 300，准入；随后披露密钥补证。
        pkt = make_packet(self.chain, 1, b"ok", 200, 299)
        self.rx.handle_packet(pkt)
        self.assertEqual(self.rx.releases, [])
        events = self.rx.handle_key(make_key(self.chain, 1), observed_at_ms=400)
        self.assertIn("key_accepted", kinds(events))
        # 严格保序：时隙 0 尚无结论，slot 1 先不释放。
        self.assertEqual(self.rx.releases, [])
        # 时钟推进到时隙 0 关闭（关闭时刻 500），缺口记账后 slot 1 释放。
        self.rx.advance_clock(500)
        self.assertEqual(len(self.rx.releases), 1)
        self.assertEqual(self.rx.releases[0].payload, b"ok")
        self.assertEqual(
            [(m.slot, m.reason) for m in self.rx.missing],
            [(0, "no_packet")],
        )

    def test_narrowed_clock_cannot_retroactively_admit(self):
        # 第一次到达：上界 300（=披露时刻）被拒。
        pkt = make_packet(self.chain, 1, b"late", 250, 300)
        self.rx.handle_packet(pkt)
        # 后来时钟精度提高，同一分组以更窄区间 [250,280] 重投——不能追认。
        narrow = make_packet(self.chain, 1, b"late", 250, 280)
        events = self.rx.handle_packet(narrow)
        replay = [
            e for e in events
            if getattr(e, "replay_type", None) == REPLAY_REJECTED_REDELIVERY
        ]
        self.assertEqual(len(replay), 1)
        self.assertEqual(self.rx.releases, [])

    def test_packet_after_key_disclosure_is_rejected(self):
        self.rx.handle_key(make_key(self.chain, 1), observed_at_ms=350)
        pkt = make_packet(self.chain, 1, b"after", 360, 380)
        events = self.rx.handle_packet(pkt)
        rej = [e for e in events if e.kind == "rejected"][0]
        self.assertEqual(rej.reason, REASON_KEY_ALREADY_KNOWN)

    def test_tampered_packet_fails_mac_once_key_arrives(self):
        pkt = make_packet(self.chain, 2, b"real", 200, 350)
        bad = make_tampered_packet(pkt)
        self.rx.handle_packet(bad)  # 先缓存候验
        events = self.rx.handle_key(make_key(self.chain, 2), observed_at_ms=500)
        rej = [e for e in events if e.kind == "rejected"]
        self.assertTrue(any(e.reason == REASON_BAD_TAG for e in rej))
        self.assertEqual(self.rx.releases, [])
        # 固化后重投仍是拒绝轨迹。
        again = self.rx.handle_packet(bad)
        self.assertTrue(
            any(
                getattr(e, "replay_type", None) == REPLAY_REJECTED_REDELIVERY
                for e in again
            )
        )


if __name__ == "__main__":
    unittest.main()
