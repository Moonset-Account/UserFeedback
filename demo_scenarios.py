"""端到端合成演示：题面要求的四类交错场景，仅使用本地合成数据。

运行：python3 -I demo_scenarios.py
"""

import os
import sys

# -I 隔离模式不自动加入脚本目录，显式加入工作区以导入本地包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from receipt_audit import (
    DUTY_MAKEUP,
    DUTY_REGULAR,
    DUTY_SUBSTITUTE,
    Duty,
    Handover,
    Receipt,
    Request,
    SeatContext,
    audit_receipts,
)

HANDOVERS = [Handover(0, 0), Handover(1, 100), Handover(2, 200), Handover(3, 300)]
DUTIES = [
    Duty("A", 0, 100, DUTY_REGULAR),
    Duty("B", 100, 200, DUTY_REGULAR),
    Duty("C", 200, 320, DUTY_REGULAR),
    Duty("S", 120, 180, DUTY_SUBSTITUTE, revoked_at=150),
    Duty("M", 250, 300, DUTY_MAKEUP),
]


def scenario_substitute_revocation():
    print("== 场景 1：临时代班中途撤销 ==")
    ctx = SeatContext(HANDOVERS, DUTIES, grace_period=30)
    req = Request("RX-1", issued_at=110, requires_two=True)
    receipts = [
        Receipt("p1", "RX-1", "B", issued_at=130, ref_version=1),
        Receipt("p2", "RX-1", "S", issued_at=145, ref_version=1),  # 撤销前
        Receipt("p3", "RX-1", "S", issued_at=160, ref_version=1),  # 撤销后
    ]
    print(audit_receipts(ctx, [req], receipts).summary())
    print()


def scenario_reverse_arrival():
    print("== 场景 2：前两班回执逆序抵达（宽限 120）==")
    ctx = SeatContext(HANDOVERS, DUTIES, grace_period=120)
    req = Request("RX-2", issued_at=40, requires_two=True)
    receipts = [
        Receipt("q1", "RX-2", "B", issued_at=160, ref_version=1, arrival_at=210),
        Receipt("q2", "RX-2", "A", issued_at=80, ref_version=0, arrival_at=260),
    ]
    print(audit_receipts(ctx, [req], receipts).summary())
    print()


def scenario_reissued_request():
    print("== 场景 3：旧回执不能用于重新发起的请求 ==")
    ctx = SeatContext(HANDOVERS, DUTIES, grace_period=30)
    original = Request("RX-3a", issued_at=180, generation=1, superseded_at=205)
    reissued = Request("RX-3b", issued_at=205, generation=2)
    stale = Receipt(
        "q3", "RX-3b", "B", issued_at=190, ref_version=1, arrival_at=210
    )
    fresh = Receipt("q4", "RX-3b", "C", issued_at=220, ref_version=2)
    print(audit_receipts(ctx, [original, reissued], [stale, fresh]).summary())
    print()


def scenario_makeup_overlap():
    print("== 场景 4：补班与正班重叠的两人确认 ==")
    ctx = SeatContext(HANDOVERS, DUTIES, grace_period=30)
    req = Request("RX-4", issued_at=240, requires_two=True)
    receipts = [
        Receipt("m1", "RX-4", "C", issued_at=255, ref_version=2),
        Receipt("m2", "RX-4", "M", issued_at=270, ref_version=2),
    ]
    print(audit_receipts(ctx, [req], receipts).summary())


if __name__ == "__main__":
    scenario_substitute_revocation()
    scenario_reverse_arrival()
    scenario_reissued_request()
    scenario_makeup_overlap()
