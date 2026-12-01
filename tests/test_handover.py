import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from receiver.models import REASON_UNKNOWN_GENERATION
from receiver.receiver import (
    OfflineReceiver,
    REPLAY_CROSS_CHAIN_SAME_SLOT,
)
from tests.sender_helper import (
    build_chain,
    make_handover,
    make_key,
    make_packet,
)


def kinds(events):
    return [getattr(e, "kind", type(e).__name__) for e in events]


class HandoverTest(unittest.TestCase):
    def setUp(self):
        # 两条链均 3 个时隙（0..2），T=100, d=2, W=3。
        self.chain0 = build_chain(0, chain_length=3)
        self.chain1 = build_chain(1, chain_length=3)
        self.rx = OfflineReceiver(self.chain0.config)

    def _admit_g0(self, slots):
        for s in slots:
            self.rx.handle_packet(
                make_packet(self.chain0, s, f"g0-{s}".encode(), 0, (s + 2) * 100 - 1)
            )

    def test_new_generation_rejected_before_handover_confirmed(self):
        pkt = make_packet(self.chain1, 0, b"rogue", 0, 150)
        ev = self.rx.handle_packet(pkt)
        rej = [e for e in ev if e.kind == "rejected"][0]
        self.assertEqual(rej.reason, REASON_UNKNOWN_GENERATION)

    def test_handover_binds_commitment_and_ordered_cross_chain_release(self):
        self._admit_g0([0, 1, 2])
        # 先到交接分组，但锚点 slot 2 的密钥未披露 -> 缓存。
        ho = make_handover(self.chain0, self.chain1, anchor_slot=2)
        buffered = self.rx.handle_handover(ho, observed_at_ms=300)
        self.assertIn("handover_buffered", kinds(buffered))

        # 新世代分组在交接确认前仍被拒。
        rogue = make_packet(self.chain1, 0, b"rogue", 100, 150)
        self.assertEqual(
            [e for e in self.rx.handle_packet(rogue) if e.kind == "rejected"][0].reason,
            REASON_UNKNOWN_GENERATION,
        )

        # 公布 slot 2 密钥（披露时刻 400）：旧链全部补证，交接随即补确认。
        ev = self.rx.handle_key(make_key(self.chain0, 2), observed_at_ms=400)
        self.assertIn("handover_confirmed", kinds(ev))

        # 旧链三个消息先全部释放，然后世代切换。
        self.assertEqual(
            [(r.generation, r.slot) for r in self.rx.releases],
            [(0, 0), (0, 1), (0, 2)],
        )
        switched = [e for e in ev if e.kind == "generation_switched"]
        self.assertEqual(len(switched), 1)
        self.assertEqual(switched[0].generation, 1)

        # 新链 slot 1 与旧链 slot 1 同序号：合法新分组准入并留并存轨迹。
        p1 = make_packet(self.chain1, 1, b"g1-1", 100, 299)
        ev = self.rx.handle_packet(p1)
        coexist = [
            e for e in ev
            if getattr(e, "replay_type", None) == REPLAY_CROSS_CHAIN_SAME_SLOT
        ]
        self.assertEqual(len(coexist), 1)
        ev2 = self.rx.handle_key(make_key(self.chain1, 1), observed_at_ms=450)
        self.assertIn("key_accepted", kinds(ev2))
        # 严格保序：新链 slot 0 缺口未关闭前 slot 1 暂不释放。
        self.assertNotIn(
            (1, 1), [(r.generation, r.slot) for r in self.rx.releases]
        )
        # 时钟到 500 关闭新链 slot 0（W=3: floor(500/100)-5=0），随后释放。
        self.rx.advance_clock(500)
        self.assertIn((1, 1), [(r.generation, r.slot) for r in self.rx.releases])
        self.assertIn(
            (1, 0, "no_packet"),
            [(m.generation, m.slot, m.reason) for m in self.rx.missing],
        )

    def test_handover_with_bad_tag_is_rejected(self):
        self.rx.handle_key(make_key(self.chain0, 2), observed_at_ms=450)
        ho = make_handover(self.chain0, self.chain1, anchor_slot=2)
        # 破坏交接标签。
        bad = type(ho)(**{**ho.__dict__, "tag": "deadbeef"})
        ev = self.rx.handle_handover(bad, observed_at_ms=460)
        rej = [e for e in ev if e.kind == "rejected"]
        self.assertTrue(any(e.reason == "bad_tag" for e in rej))
        self.assertNotIn(1, self.rx._chains)  # type: ignore[attr-defined]

    def test_duplicate_handover_is_idempotent(self):
        self.rx.handle_key(make_key(self.chain0, 2), observed_at_ms=450)
        ho = make_handover(self.chain0, self.chain1, anchor_slot=2)
        first = self.rx.handle_handover(ho, observed_at_ms=460)
        self.assertIn("handover_confirmed", kinds(first))
        second = self.rx.handle_handover(ho, observed_at_ms=470)
        self.assertTrue(
            any(getattr(e, "replay_type", None) == "duplicate" for e in second)
        )
        # 没有重复建链。
        self.assertEqual(set(self.rx._chains), {0, 1})  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
