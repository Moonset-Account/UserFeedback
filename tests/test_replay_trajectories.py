"""重放轨迹：迟到披露 与 跨链同序号并存。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from receiver.models import (
    Packet,
    REASON_BAD_TAG,
    REASON_KEY_UNDISCLOSED,
    REASON_LATE_ARRIVAL,
    REASON_NO_PACKET,
)
from receiver.receiver import (
    OfflineReceiver,
    REPLAY_CROSS_CHAIN_SAME_SLOT,
    REPLAY_LATE_DISCLOSURE,
)
from tests.sender_helper import (
    build_chain,
    make_handover,
    make_key,
    make_packet,
)


class LateDisclosureTrajectoryTest(unittest.TestCase):
    def setUp(self):
        # T=100, d=2, W=1：slot s 关闭时刻 (s+3)*100。
        self.chain = build_chain(
            0, chain_length=4, disclosure_delay=2, retention_window=1
        )
        self.rx = OfflineReceiver(self.chain.config)

    def test_late_key_leaves_missing_record_and_emits_replay_trace(self):
        # slot 0 分组按时缓存（上界 199 < 披露时刻 200），但密钥迟迟不公布。
        self.rx.handle_packet(make_packet(self.chain, 0, b"a0", 100, 199))
        # 时钟推进到 299：floor(299/100)-3 = -1，尚无时隙关闭。
        self.rx.advance_clock(299)
        self.assertFalse(self.rx.is_closed(0, 0))
        self.assertEqual(self.rx.missing, [])
        # 推进到 300：floor(300/100)-3 = 0，恰好只关闭 slot 0。
        self.rx.advance_clock(300)
        self.assertTrue(self.rx.is_closed(0, 0))
        missing = [(m.slot, m.reason) for m in self.rx.missing]
        self.assertEqual(missing, [(0, REASON_KEY_UNDISCLOSED)])

        # 关闭后密钥才公布：链验证通过，但只产生迟到披露重放轨迹。
        ev = self.rx.handle_key(make_key(self.chain, 0), observed_at_ms=350)
        self.assertTrue(
            any(getattr(e, "kind", None) == "key_late" for e in ev)
        )
        traces = [e for e in ev if getattr(e, "replay_type", None)]
        self.assertEqual([t.replay_type for t in traces], [REPLAY_LATE_DISCLOSURE])
        self.assertEqual(traces[0].slot, 0)
        # 缺失记录不被改写，也没有新释放。
        self.assertEqual(
            [(m.slot, m.reason) for m in self.rx.missing],
            [(0, REASON_KEY_UNDISCLOSED)],
        )
        self.assertEqual(self.rx.releases, [])

    def test_late_packet_after_close_is_rejected_and_traced_on_redelivery(self):
        # 不缓存任何分组，推进到 300，恰好只关闭 slot 0。
        self.rx.advance_clock(300)
        self.assertEqual(
            [(m.slot, m.reason) for m in self.rx.missing],
            [(0, REASON_NO_PACKET)],
        )
        pkt = make_packet(self.chain, 0, b"a0", 310, 350)
        ev = self.rx.handle_packet(pkt)
        rej = [e for e in ev if e.kind == "rejected"][0]
        self.assertEqual(rej.reason, REASON_LATE_ARRIVAL)
        # 再次投递仍是固化拒绝的重放轨迹。
        again = self.rx.handle_packet(pkt)
        self.assertTrue(
            any(
                getattr(e, "replay_type", None) == "rejected_redelivery"
                for e in again
            )
        )


class CrossChainSameSlotTrajectoryTest(unittest.TestCase):
    def setUp(self):
        # T=100, d=2, W=2；交接锚点放在旧链时隙 2（披露时刻 400）。
        self.chain0 = build_chain(0, chain_length=3, retention_window=2)
        self.chain1 = build_chain(1, chain_length=3, retention_window=2)
        self.rx = OfflineReceiver(self.chain0.config)

    def _confirm_handover(self):
        ho = make_handover(self.chain0, self.chain1, anchor_slot=2)
        self.rx.handle_handover(ho, observed_at_ms=300)
        return self.rx.handle_key(
            make_key(self.chain0, 2), observed_at_ms=400
        )

    def test_same_slot_across_chains_coexists_and_replica_is_traced(self):
        # 旧链 slot 1 的真实分组先缓存（上界 299 < 披露时刻 300）。
        old_pkt = make_packet(self.chain0, 1, b"shared", 200, 299)
        self.rx.handle_packet(old_pkt)
        key_events = self._confirm_handover()
        self.assertIn(
            "handover_confirmed",
            [getattr(e, "kind", "") for e in key_events],
        )
        # 锚点密钥 K2 沿链补证，旧链 slot 1 随之认证。
        self.assertIn(
            (0, 1), [(r.generation, r.slot) for r in self.rx.releases]
        )

        # 重放副本：载荷/标签完全照搬旧链实体，仅世代号被改成新链。
        # 选新链 slot 1：时钟到 400 时它尚未关闭（关闭时刻 500）。
        replica = Packet(
            generation=1,
            slot=old_pkt.slot,
            payload=old_pkt.payload,
            tag=old_pkt.tag,
            arrival_lower_ms=old_pkt.arrival_lower_ms,
            arrival_upper_ms=old_pkt.arrival_upper_ms,
        )
        ev = self.rx.handle_packet(replica)
        traces = [
            e for e in ev
            if getattr(e, "replay_type", None) == REPLAY_CROSS_CHAIN_SAME_SLOT
        ]
        self.assertEqual(len(traces), 1)
        self.assertIn("跨链重放副本", traces[0].detail)

        # 新链密钥披露：副本标签属于旧链 MAC，在新链密钥下认证失败。
        ev3 = self.rx.handle_key(
            make_key(self.chain1, 1), observed_at_ms=450
        )
        self.assertTrue(
            any(
                getattr(e, "kind", None) == "rejected"
                and getattr(e, "reason", None) == REASON_BAD_TAG
                for e in ev3
            )
        )

    def test_distinct_cross_chain_same_slot_messages_both_deliver(self):
        # 旧链 slot 0、1 的实体分组。
        self.rx.handle_packet(
            make_packet(self.chain0, 0, b"old-0", 100, 199)
        )
        self.rx.handle_packet(
            make_packet(self.chain0, 1, b"old-1", 200, 299)
        )
        self._confirm_handover()

        # 新链 slot 1 的不同分组（与旧链 slot 1 同序号、不同内容）。
        new_pkt = make_packet(self.chain1, 1, b"new-1", 200, 299)
        ev = self.rx.handle_packet(new_pkt)
        traces = [
            e for e in ev
            if getattr(e, "replay_type", None) == REPLAY_CROSS_CHAIN_SAME_SLOT
        ]
        self.assertEqual(len(traces), 1)
        self.assertIn("各自独立成轨", traces[0].detail)

        # 旧链 slot 0/1 已由锚点 K2 补证；新链 slot 1 单独认证。
        self.rx.handle_key(make_key(self.chain1, 1), observed_at_ms=470)
        # 严格保序：新链 slot 0 尚无结论，slot 1 暂不释放。
        self.assertNotIn(
            (1, 1), [(r.generation, r.slot) for r in self.rx.releases]
        )
        # 时钟推进到 600：新链 slot 0（关闭线 400）与 slot 1（关闭线 500）
        # 均已关闭；slot 0 缺口 no_packet 出队后，已认证 slot 1 随即释放。
        self.rx.advance_clock(600)
        delivered = {(r.generation, r.slot): r.payload for r in self.rx.releases}
        self.assertEqual(delivered.get((0, 1)), b"old-1")
        self.assertEqual(delivered.get((1, 1)), b"new-1")
        self.assertIn(
            (1, 0, REASON_NO_PACKET),
            [(m.generation, m.slot, m.reason) for m in self.rx.missing],
        )


if __name__ == "__main__":
    unittest.main()
