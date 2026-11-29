"""回执核对模块的单元测试（全部基于本地合成数据）。

合成时间线（整数时钟，单位视为分钟）：

==========  ================
席位版本     生效时刻
==========  ================
v0          0
v1          100
v2          200
v3          300
==========  ================

当班区间（半开 [start, end)）：

- A 正班 [0, 100)
- B 正班 [100, 200)
- C 正班 [200, 320)
- S 临时代班 [120, 180)，150 时刻中途撤销
- M 补班 [250, 300)，与 C 的正班重叠

宽限期 grace_period = 30。
"""

from __future__ import annotations

import unittest

from receipt_audit import (
    BASIS_CURRENT,
    BASIS_STALE_GRACE,
    DUTY_MAKEUP,
    DUTY_REGULAR,
    DUTY_SUBSTITUTE,
    Duty,
    Handover,
    Receipt,
    Request,
    REASON_DUPLICATE_IDENTITY,
    REASON_GRACE_EXPIRED,
    REASON_NOT_ON_DUTY,
    REASON_REISSUED,
    REASON_SUBSTITUTE_REVOKED,
    REASON_UNKNOWN_REQUEST,
    REASON_UNKNOWN_VERSION,
    REASON_VERSION_FUTURE,
    SeatContext,
    audit_receipts,
)

HANDOVERS = [
    Handover(0, 0),
    Handover(1, 100),
    Handover(2, 200),
    Handover(3, 300),
]
GRACE = 30
DUTIES = [
    Duty("A", 0, 100, DUTY_REGULAR),
    Duty("B", 100, 200, DUTY_REGULAR),
    Duty("C", 200, 320, DUTY_REGULAR),
    Duty("S", 120, 180, DUTY_SUBSTITUTE, revoked_at=150),
    Duty("M", 250, 300, DUTY_MAKEUP),
]


def make_context(grace_period: int = GRACE, duties=None) -> SeatContext:
    return SeatContext(
        handovers=list(HANDOVERS),
        duties=list(DUTIES if duties is not None else DUTIES),
        grace_period=grace_period,
    )


def rejection_reasons(result, request_id: str) -> list[str]:
    return [r.reason for r in result.rejected_for(request_id)]


def adopted_identities(result, request_id: str) -> list[str]:
    return [a.identity for a in result.for_request(request_id).adopted]


class TestReceiptAudit(unittest.TestCase):
    # ---- 正常场景 -----------------------------------------------------

    def test_01_single_confirmation_current_version(self):
        """一人事项：当前版本回执直接采纳并满足。"""
        ctx = make_context()
        req = Request("R1", issued_at=50, requires_two=False)
        receipts = [Receipt("r1", "R1", "A", issued_at=60, ref_version=0)]
        result = audit_receipts(ctx, [req], receipts)

        audit = result.for_request("R1")
        self.assertTrue(audit.satisfied)
        self.assertEqual(audit.required_confirmations, 1)
        self.assertEqual(len(audit.adopted), 1)
        adoption = audit.adopted[0]
        self.assertEqual(adoption.identity, "A")
        self.assertEqual(adoption.basis, BASIS_CURRENT)
        self.assertEqual(adoption.basis_version, 0)
        self.assertEqual(audit.rejected, ())

    def test_02_two_confirmation_two_independent_identities(self):
        """两人事项：两个独立当班身份各自签认才满足。"""
        ctx = make_context()
        req = Request("R2", issued_at=210, requires_two=True)
        receipts = [
            Receipt("r1", "R2", "C", issued_at=220, ref_version=2),
            Receipt("r2", "R2", "M", issued_at=260, ref_version=2),
        ]
        result = audit_receipts(ctx, [req], receipts)

        audit = result.for_request("R2")
        self.assertTrue(audit.satisfied)
        self.assertEqual(adopted_identities(result, "R2"), ["C", "M"])
        self.assertEqual(audit.basis_versions, (2,))

    def test_03_two_confirmation_same_identity_not_enough(self):
        """两人事项：同一身份两张回执只算一个独立签认，不满足。"""
        ctx = make_context()
        req = Request("R3", issued_at=210, requires_two=True)
        receipts = [
            Receipt("r1", "R3", "C", issued_at=220, ref_version=2),
            Receipt("r2", "R3", "C", issued_at=230, ref_version=2),
        ]
        result = audit_receipts(ctx, [req], receipts)

        audit = result.for_request("R3")
        self.assertFalse(audit.satisfied)
        self.assertEqual(adopted_identities(result, "R3"), ["C"])
        self.assertEqual(rejection_reasons(result, "R3"), [REASON_DUPLICATE_IDENTITY])

    # ---- 宽限期与旧回执 ----------------------------------------------

    def test_04_stale_receipt_within_grace_closes_original_request(self):
        """旧版本回执在宽限期内读回，可结束原请求，依据记旧版本。"""
        ctx = make_context()  # v2 在 200 生效，宽限 30
        req = Request("R4", issued_at=150, requires_two=False)  # 原请求
        receipts = [
            Receipt(
                "r1",
                "R4",
                "B",
                issued_at=190,
                ref_version=1,
                arrival_at=220,  # 延迟 20，<= 30
            )
        ]
        result = audit_receipts(ctx, [req], receipts)

        audit = result.for_request("R4")
        self.assertTrue(audit.satisfied)
        adoption = audit.adopted[0]
        self.assertEqual(adoption.basis, BASIS_STALE_GRACE)
        self.assertEqual(adoption.ref_version, 1)
        self.assertEqual(adoption.basis_version, 1)

    def test_05_stale_receipt_grace_boundary_inclusive(self):
        """宽限边界：延迟恰好等于宽限期仍采纳，超出 1 个单位即驳回。"""
        ctx = make_context()
        req = Request("R5", issued_at=150)

        on_boundary = Receipt(
            "r-ok", "R5", "B", issued_at=190, ref_version=1, arrival_at=230
        )  # 230 - 200 = 30 == grace
        result = audit_receipts(ctx, [req], [on_boundary])
        self.assertTrue(result.for_request("R5").satisfied)
        self.assertEqual(
            result.for_request("R5").adopted[0].basis, BASIS_STALE_GRACE
        )

        over_boundary = Receipt(
            "r-bad", "R5", "B", issued_at=190, ref_version=1, arrival_at=231
        )  # 延迟 31
        result = audit_receipts(ctx, [req], [over_boundary])
        self.assertFalse(result.for_request("R5").satisfied)
        self.assertEqual(
            rejection_reasons(result, "R5"), [REASON_GRACE_EXPIRED]
        )

    def test_06_stale_receipt_cannot_serve_reissued_request(self):
        """旧回执即使在宽限期内，也不能用于取代交接之后重新发起的请求。"""
        ctx = make_context()
        # 原请求 180 签发；200 交接 v2 后于 205 重新发起
        original = Request(
            "R6-old", issued_at=180, generation=1, superseded_at=205
        )
        reissued = Request("R6-new", issued_at=205, generation=2)
        stale = Receipt(
            "r-stale",
            "R6-new",
            "B",
            issued_at=190,
            ref_version=1,
            arrival_at=210,  # 延迟 10，本在宽限内
        )
        result = audit_receipts(ctx, [original, reissued], [stale])

        self.assertFalse(result.for_request("R6-new").satisfied)
        self.assertEqual(
            rejection_reasons(result, "R6-new"), [REASON_REISSUED]
        )
        # 原请求没有任何回执，未满足但也没有驳回
        old_audit = result.for_request("R6-old")
        self.assertFalse(old_audit.satisfied)
        self.assertEqual(old_audit.rejected, ())

    def test_07_reissued_reason_takes_precedence_over_grace_expiry(self):
        """同时超出宽限且针对重发请求时，驳回原因固定为重发不可用。"""
        ctx = make_context()
        reissued = Request("R7", issued_at=205, generation=2)
        stale = Receipt(
            "r-stale",
            "R7",
            "B",
            issued_at=190,
            ref_version=1,
            arrival_at=240,  # 延迟 40 > 30
        )
        result = audit_receipts(ctx, [reissued], [stale])
        self.assertEqual(
            rejection_reasons(result, "R7"), [REASON_REISSUED]
        )

    # ---- 临时代班中途撤销 --------------------------------------------

    def test_08_substitute_valid_before_revocation(self):
        """代班撤销前发出的回执有效，可与正班身份共同满足两人事项。"""
        ctx = make_context()
        req = Request("R8", issued_at=110, requires_two=True)
        receipts = [
            Receipt("r1", "R8", "B", issued_at=125, ref_version=1),
            Receipt("r2", "R8", "S", issued_at=140, ref_version=1),
        ]
        result = audit_receipts(ctx, [req], receipts)
        audit = result.for_request("R8")
        self.assertTrue(audit.satisfied)
        self.assertEqual(adopted_identities(result, "R8"), ["B", "S"])

    def test_09_substitute_receipt_after_revocation_rejected(self):
        """代班撤销时刻起（含）发出的回执按撤销驳回，两人事项不满足。"""
        ctx = make_context()
        req = Request("R9", issued_at=110, requires_two=True)
        receipts = [
            Receipt("r1", "R9", "B", issued_at=125, ref_version=1),
            # 150 为撤销时刻（含），区间 [120,150) 已结束
            Receipt("r2", "R9", "S", issued_at=150, ref_version=1),
        ]
        result = audit_receipts(ctx, [req], receipts)
        audit = result.for_request("R9")
        self.assertFalse(audit.satisfied)
        self.assertEqual(adopted_identities(result, "R9"), ["B"])
        self.assertEqual(
            rejection_reasons(result, "R9"), [REASON_SUBSTITUTE_REVOKED]
        )

    # ---- 回执逆序抵达 ------------------------------------------------

    def test_10_reverse_arrival_order_does_not_change_result(self):
        """前两班的回执逆序读回：结论只取决于发出时间与版本。"""
        ctx = make_context(grace_period=120)
        # 原请求跨 v1/v2 两班；A 在 v0 班、B 在 v1 班分别发出
        req = Request("R10", issued_at=40, requires_two=True)
        early = Receipt(
            "r-early",
            "R10",
            "A",
            issued_at=80,
            ref_version=0,
            arrival_at=260,  # 后读回
        )
        late = Receipt(
            "r-late",
            "R10",
            "B",
            issued_at=160,
            ref_version=1,
            arrival_at=210,  # v2 于 200 交接后才读回，且先于 A 的回执读回
        )

        result_shuffled = audit_receipts(ctx, [req], [late, early])
        result_natural = audit_receipts(ctx, [req], [early, late])

        for result in (result_shuffled, result_natural):
            audit = result.for_request("R10")
            self.assertTrue(audit.satisfied)
            # 采纳顺序按发出时间稳定排列，与到达顺序无关
            self.assertEqual(
                adopted_identities(result, "R10"), ["A", "B"]
            )
            self.assertEqual(
                [a.basis for a in audit.adopted],
                [BASIS_STALE_GRACE, BASIS_STALE_GRACE],
            )
            self.assertEqual(audit.basis_versions, (0, 1))

        self.assertEqual(
            result_shuffled.summary(), result_natural.summary()
        )

    def test_11_reverse_arrival_expired_stale_still_rejected(self):
        """逆序抵达不改变宽限判定：超过宽限的旧回执仍驳回。"""
        ctx = make_context()
        req = Request("R11", issued_at=50)
        expired = Receipt(
            "r-expired",
            "R11",
            "A",
            issued_at=80,
            ref_version=0,
            arrival_at=260,  # v1 于 100 生效，延迟 160 > 30
        )
        current = Receipt(
            "r-current", "R11", "C", issued_at=260, ref_version=2
        )
        result = audit_receipts(ctx, [req], [current, expired])
        audit = result.for_request("R11")
        self.assertTrue(audit.satisfied)  # 当前版本回执已足够
        self.assertEqual(
            rejection_reasons(result, "R11"), [REASON_GRACE_EXPIRED]
        )
        self.assertEqual(adopted_identities(result, "R11"), ["C"])

    # ---- 补班重叠 -----------------------------------------------------

    def test_12_makeup_overlap_provides_second_independent_identity(self):
        """补班与正班重叠时，两个独立当班身份可共同满足两人事项。"""
        ctx = make_context()
        req = Request("R12", issued_at=240, requires_two=True)
        receipts = [
            Receipt("r1", "R12", "C", issued_at=255, ref_version=2),
            Receipt("r2", "R12", "M", issued_at=270, ref_version=2),
        ]
        result = audit_receipts(ctx, [req], receipts)
        audit = result.for_request("R12")
        self.assertTrue(audit.satisfied)
        self.assertEqual(
            set(adopted_identities(result, "R12")), {"C", "M"}
        )
        self.assertEqual(
            ctx.active_identities(270), ("C", "M")
        )

    def test_13_makeup_interval_half_open_boundary(self):
        """补班半开区间：右边界时刻 M 已下班，仅 C 当班。"""
        ctx = make_context()
        self.assertEqual(ctx.active_identities(249), ("C",))
        self.assertEqual(ctx.active_identities(250), ("C", "M"))
        self.assertEqual(ctx.active_identities(299), ("C", "M"))
        self.assertEqual(ctx.active_identities(300), ("C",))  # M 区间结束

        req = Request("R13", issued_at=290, requires_two=True)
        receipts = [
            Receipt("r1", "R13", "C", issued_at=295, ref_version=2),
            Receipt("r2", "R13", "M", issued_at=300, ref_version=3),
        ]
        result = audit_receipts(ctx, [req], receipts)
        self.assertFalse(result.for_request("R13").satisfied)
        self.assertEqual(
            rejection_reasons(result, "R13"), [REASON_NOT_ON_DUTY]
        )

    # ---- 版本与当班的边界/异常 ---------------------------------------

    def test_14_unknown_and_future_version_rejected(self):
        """引用不存在的版本与尚未生效的版本分别驳回。"""
        ctx = make_context()
        req = Request("R14", issued_at=50)
        receipts = [
            Receipt("r-unknown", "R14", "A", issued_at=60, ref_version=9),
            Receipt(
                "r-future", "R14", "A", issued_at=60, ref_version=1
            ),  # v1 在 100 才生效
        ]
        result = audit_receipts(ctx, [req], receipts)
        # 聚合按 (issued_at, receipt_id) 排序：r-future 先于 r-unknown
        self.assertEqual(
            rejection_reasons(result, "R14"),
            [REASON_VERSION_FUTURE, REASON_UNKNOWN_VERSION],
        )
        self.assertFalse(result.for_request("R14").satisfied)

    def test_15_handover_boundary_versions(self):
        """交接时刻（含）起新版本生效，前一时刻仍是旧版本。"""
        ctx = make_context()
        self.assertEqual(ctx.version_at(99), 0)
        self.assertEqual(ctx.version_at(100), 1)
        self.assertEqual(ctx.version_at(199), 1)
        self.assertEqual(ctx.version_at(200), 2)

        req = Request("R15", issued_at=90)
        # 99 时刻 A 引用 v0：当前版本
        ok = Receipt("r-ok", "R15", "A", issued_at=99, ref_version=0)
        # 100 时刻 A 已下班且 v0 已被取代，双重不合法
        bad = Receipt(
            "r-bad",
            "R15",
            "A",
            issued_at=100,
            ref_version=0,
            arrival_at=100,
        )
        result = audit_receipts(ctx, [req], [ok, bad])
        audit = result.for_request("R15")
        self.assertTrue(audit.satisfied)
        self.assertEqual(adopted_identities(result, "R15"), ["A"])
        self.assertEqual(
            rejection_reasons(result, "R15"), [REASON_NOT_ON_DUTY]
        )

    def test_16_identity_off_duty_rejected(self):
        """非当班身份（含完全未登记身份）的回执驳回。"""
        ctx = make_context()
        req = Request("R16", issued_at=210)
        receipts = [
            # B 的区间 [100,200) 已结束
            Receipt("r1", "R16", "B", issued_at=210, ref_version=2),
            # X 从未登记
            Receipt("r2", "R16", "X", issued_at=210, ref_version=2),
            # 合法对照
            Receipt("r3", "R16", "C", issued_at=210, ref_version=2),
        ]
        result = audit_receipts(ctx, [req], receipts)
        self.assertTrue(result.for_request("R16").satisfied)
        self.assertEqual(
            rejection_reasons(result, "R16"),
            [REASON_NOT_ON_DUTY, REASON_NOT_ON_DUTY],
        )

    # ---- 聚合与输入校验 ----------------------------------------------

    def test_17_orphan_receipts_and_empty_request(self):
        """未知请求的回执进孤儿清单；无回执请求标记未满足。"""
        ctx = make_context()
        req = Request("R17", issued_at=50)
        orphan = Receipt("r-orphan", "R-GONE", "A", issued_at=60, ref_version=0)
        result = audit_receipts(ctx, [req], [orphan])

        self.assertFalse(result.for_request("R17").satisfied)
        self.assertEqual(len(result.orphan_receipts), 1)
        self.assertEqual(result.orphan_receipts[0].receipt_id, "r-orphan")
        self.assertIn(REASON_UNKNOWN_REQUEST, result.summary())

    def test_18_context_construction_validation(self):
        """构造期校验：版本连续、时间唯一、撤销区间合法、宽限非负。"""
        with self.assertRaises(ValueError):
            SeatContext(
                [Handover(0, 0), Handover(2, 100)], [], grace_period=10
            )  # 版本不连续
        with self.assertRaises(ValueError):
            SeatContext(
                [Handover(0, 0), Handover(1, 0)], [], grace_period=10
            )  # 同一时刻两次交接
        with self.assertRaises(ValueError):
            SeatContext(HANDOVERS, [], grace_period=-1)
        with self.assertRaises(ValueError):
            Duty("S", 10, 20, DUTY_SUBSTITUTE, revoked_at=10)  # 撤销须晚于 start
        with self.assertRaises(ValueError):
            Duty("A", 20, 10)  # 空区间
        with self.assertRaises(ValueError):
            Duty("A", 0, 10, DUTY_REGULAR, revoked_at=5)  # 正班不可撤销

    def test_19_receipt_arrival_cannot_precede_issue(self):
        with self.assertRaises(ValueError):
            Receipt("r", "R", "A", issued_at=100, ref_version=0, arrival_at=99)

    def test_20_zero_grace_period_means_no_tolerance(self):
        """宽限期为 0 时，任何旧版本读回都不再容忍。"""
        ctx = make_context(grace_period=0)
        req = Request("R20", issued_at=150)
        stale = Receipt(
            "r1", "R20", "B", issued_at=190, ref_version=1, arrival_at=200
        )  # 延迟 0
        result = audit_receipts(ctx, [req], [stale])
        self.assertTrue(result.for_request("R20").satisfied)  # 延迟 0 仍采纳

        stale_late = Receipt(
            "r2", "R20", "B", issued_at=190, ref_version=1, arrival_at=201
        )  # 延迟 1
        result = audit_receipts(ctx, [req], [stale_late])
        self.assertEqual(
            rejection_reasons(result, "R20"), [REASON_GRACE_EXPIRED]
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
