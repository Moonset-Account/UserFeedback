"""可运行演示：打印迟到披露与跨链同序号并存的重放轨迹。

运行：python3 demo_replay_trace.py
全部数据在本机内存合成，不访问网络、不读取任何凭据。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from receiver.models import Packet
from receiver.receiver import OfflineReceiver
from tests.sender_helper import (
    build_chain,
    make_handover,
    make_key,
    make_packet,
)


def describe(events):
    for e in events:
        kind = getattr(e, "kind", None)
        replay_type = getattr(e, "replay_type", None)
        if replay_type:
            print(f"  [REPLAY] {replay_type}: {e.detail}")
        elif kind:
            extra = getattr(e, "reason", "") or getattr(e, "detail", "")
            print(f"  [{kind}] {extra}")


def demo_late_disclosure():
    print("== 轨迹 A：迟到披露 ==")
    chain = build_chain(0, chain_length=3, disclosure_delay=2, retention_window=1)
    rx = OfflineReceiver(chain.config)

    pkt = make_packet(chain, 0, b"announcement-0", 100, 199)
    print("分组到达（上界 199 < 披露时刻 200），纳入候验")
    rx.handle_packet(pkt)

    print("时钟推进到 300，时隙 0 越过保留窗口关闭：")
    describe(rx.advance_clock(300))
    print("  缺失记录:", rx.missing)

    print("时隙关闭后密钥才公布（450）：")
    describe(rx.handle_key(make_key(chain, 0), observed_at_ms=450))
    print("  释放（应保持为空）:", rx.releases)
    print()


def demo_cross_chain_same_slot():
    print("== 轨迹 B：跨链同序号并存 ==")
    chain0 = build_chain(0, chain_length=3, retention_window=2)
    chain1 = build_chain(1, chain_length=3, retention_window=2)
    rx = OfflineReceiver(chain0.config)

    old = make_packet(chain0, 1, b"shared-announcement", 200, 299)
    rx.handle_packet(old)
    ho = make_handover(chain0, chain1, anchor_slot=2)
    rx.handle_handover(ho, observed_at_ms=350)
    print("锚点密钥 K2 公布，旧链补证、换链交接确认：")
    describe(rx.handle_key(make_key(chain0, 2), observed_at_ms=399))

    print("旧链分组被改挂到新世代重放（标签照搬旧链），照常准入但留轨迹：")
    replica = Packet(
        generation=1,
        slot=old.slot,
        payload=old.payload,
        tag=old.tag,
        arrival_lower_ms=old.arrival_lower_ms,
        arrival_upper_ms=old.arrival_upper_ms,
    )
    describe(rx.handle_packet(replica))

    print("新链 K1 在关闭线（500）前公布：副本标签属旧链 MAC，认证失败：")
    describe(rx.handle_key(make_key(chain1, 1), observed_at_ms=450))
    print("  旧链合法消息已释放:", end=" ")
    rx.advance_clock(600)
    print([(r.generation, r.slot, r.payload) for r in rx.releases])
    print("  新链该时隙的拒绝原因:", rx._rejected.get((1, 1)))  # noqa: SLF001


if __name__ == "__main__":
    demo_late_disclosure()
    demo_cross_chain_same_slot()
