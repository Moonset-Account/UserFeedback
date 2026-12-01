"""端到端交错场景：单条时间线上混合乱序披露、跳格、窗口关闭、
换链交接、迟到披露与跨链同序号，断言接收端的完整行为序列。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from receiver.models import REASON_NO_PACKET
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


class EndToEndInterleavingTest(unittest.TestCase):
    def test_full_interleaved_timeline(self):
        # T=100, d=2, W=2：关闭时刻 (s+4)*100。
        chain0 = build_chain(0, chain_length=4, retention_window=2)
        chain1 = build_chain(1, chain_length=3, retention_window=2)
        rx = OfflineReceiver(chain0.config)

        def replay_types(events):
            return [getattr(e, "replay_type", None) for e in events if getattr(e, "replay_type", None)]

        # 1) 时隙 0、2、3 分组先到（时隙 1 跳过，无分组）。
        rx.handle_packet(make_packet(chain0, 0, b"m0", 100, 199))
        rx.handle_packet(make_packet(chain0, 2, b"m2", 200, 399))
        rx.handle_packet(make_packet(chain0, 3, b"m3", 200, 399))

        # 2) 交接分组先缓存（锚点 slot 3，密钥未披露）。
        ho = make_handover(chain0, chain1, anchor_slot=3)
        self.assertIn(
            "handover_buffered",
            [getattr(e, "kind", "") for e in rx.handle_handover(ho, 350)],
        )

        # 3) 乱序先公布高点密钥 K3（观测 399 < slot0 关闭线 400）：
        #    沿链补出 K0..K3，时隙 0/2/3 全部认证，交接补确认。
        ev = rx.handle_key(make_key(chain0, 3), observed_at_ms=399)
        self.assertIn("handover_confirmed", [getattr(e, "kind", "") for e in ev])
        self.assertEqual(set(rx.known_keys(0)), {0, 1, 2, 3})

        # 4) 重复公布 K3：幂等。
        dup = rx.handle_key(make_key(chain0, 3), observed_at_ms=420)
        self.assertIn("key_duplicate", [getattr(e, "kind", "") for e in dup])

        # 5) 时钟尚在 420，新链已确认建立（但世代切换要等旧链排空）。
        #    新链 slot 2（上界 399 < 披露 400）与旧链 slot 2 同序号 -> 并存轨迹；
        #    slot 1 分组缓存但密钥将永不按时公布（披露时刻 300，尚未到）。
        self.assertIn(1, rx._chains)  # type: ignore[attr-defined]
        ev = rx.handle_packet(
            make_packet(chain1, 2, b"g1-m2", 300, 399)
        )
        self.assertIn(REPLAY_CROSS_CHAIN_SAME_SLOT, replay_types(ev))
        rx.handle_packet(make_packet(chain1, 1, b"g1-m1", 200, 299))

        # 6) 新链 slot 2 密钥在其关闭线（600）前公布，沿链补出 K0..K2，
        #    slot 1 候验分组同步补证；但 slot 0 无结论，保序暂不释放。
        rx.handle_key(make_key(chain1, 2), observed_at_ms=450)
        self.assertNotIn(
            (1, 2), [(r.generation, r.slot) for r in rx.releases]
        )

        # 7) 时钟到 600：旧链 slot 1（关闭线 500）形成 no_packet 缺口，
        #    旧链排空；新链 slot 0（无分组，关闭线 400）形成 no_packet。
        #    slot 1/2 均已认证，在 slot 0 缺口出队后依次释放。
        rx.advance_clock(600)
        self.assertEqual(rx.active_generation, 1)
        self.assertEqual(
            [(r.generation, r.slot) for r in rx.releases],
            [(0, 0), (0, 2), (0, 3), (1, 1), (1, 2)],
        )
        missing_reasons = {(m.generation, m.slot): m.reason for m in rx.missing}
        self.assertEqual(missing_reasons[(0, 1)], REASON_NO_PACKET)
        self.assertEqual(missing_reasons[(1, 0)], REASON_NO_PACKET)
        # 新链内部：slot 0 缺口先出队，slot 1、2 消息随后保序释放。
        new_chain_out = [
            m.slot for m in rx.missing if m.generation == 1
        ] + [r.slot for r in rx.releases if r.generation == 1]
        self.assertEqual(new_chain_out, [0, 1, 2])

        # 8) K2 早已沿链补出 K0..K2：关闭后再公布 K0 属于重复披露，
        #    幂等忽略且不改变任何结论（迟到披露的专门轨迹见
        #    test_replay_trajectories.LateDisclosureTrajectoryTest）。
        dup_late = rx.handle_key(make_key(chain1, 0), observed_at_ms=650)
        self.assertIn(
            "key_duplicate",
            [getattr(e, "kind", "") for e in dup_late],
        )
        self.assertEqual(
            {(m.generation, m.slot): m.reason for m in rx.missing}[(1, 0)],
            REASON_NO_PACKET,
        )

        # 9) 全局释放按世代、时隙严格有序。
        ordered = [(r.generation, r.slot) for r in rx.releases]
        self.assertEqual(ordered, sorted(ordered))


if __name__ == "__main__":
    unittest.main()
