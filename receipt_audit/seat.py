"""审批席位上下文：交接版本时间线、当班区间与单回执核对规则。

规则要点（全部基于合成事件，不接触任何真实系统）：

1. 回执发出时身份必须处于当班区间内（半开区间 ``[start, end)``）；
   临时代班若已在 ``revoked_at`` 撤销，撤销时刻起的回执按
   :data:`~receipt_audit.model.REASON_SUBSTITUTE_REVOKED` 驳回。
2. 回执引用的版本必须存在，且在**发出时刻**已经生效，否则分别按
   :data:`~receipt_audit.model.REASON_UNKNOWN_VERSION` /
   :data:`~receipt_audit.model.REASON_VERSION_FUTURE` 驳回。
3. 新旧版本以**读回到达时刻**生效的席位版本为准（交班时回执可能尚在
   等待前一班读回）：引用版本等于到达时刻当前版本，按当前版本采纳。
4. 引用版本在到达时刻已被取代（旧回执）：
   - 读回到达时间距取代交接超过宽限期 →
     :data:`~receipt_audit.model.REASON_GRACE_EXPIRED`；
   - 回执针对的是取代交接之后重新发起的请求（请求签发不早于取代交接）→
     :data:`~receipt_audit.model.REASON_REISSUED`，即使仍在宽限期内也驳回，
     即旧回执不能用于后续重新发起的请求；
   - 其余情况在宽限期内采纳，依据记为其引用的旧版本
     (:data:`~receipt_audit.model.BASIS_STALE_GRACE`)，可结束原请求。
"""

from __future__ import annotations

from bisect import bisect_right

from .model import (
    BASIS_CURRENT,
    BASIS_STALE_GRACE,
    Decision,
    Duty,
    Handover,
    Receipt,
    Request,
    REASON_GRACE_EXPIRED,
    REASON_NOT_ON_DUTY,
    REASON_REISSUED,
    REASON_SUBSTITUTE_REVOKED,
    REASON_UNKNOWN_VERSION,
    REASON_VERSION_FUTURE,
)


class SeatContext:
    """一个共享审批席位的交接时间线、当班表与宽限期配置。"""

    def __init__(
        self,
        handovers: list[Handover],
        duties: list[Duty],
        grace_period: int,
    ) -> None:
        if not isinstance(grace_period, int) or isinstance(grace_period, bool):
            raise TypeError("grace_period 必须为整数")
        if grace_period < 0:
            raise ValueError("grace_period 不能为负数")
        if not handovers:
            raise ValueError("至少需要一个交接版本（席位初始版本）")

        ordered = sorted(handovers, key=lambda h: (h.at, h.version))
        versions = [h.version for h in ordered]
        if len(set(versions)) != len(versions):
            raise ValueError("交接版本号不得重复")
        if versions != list(range(versions[0], versions[0] + len(versions))):
            raise ValueError("交接版本号必须从初始版本起连续递增")
        times = [h.at for h in ordered]
        if len(set(times)) != len(times):
            raise ValueError("同一时刻只能有一次交接")

        seen_identities: set[str] = set()
        for duty in duties:
            if not isinstance(duty, Duty):
                raise TypeError("duties 必须全部为 Duty 实例")
            if duty.identity in seen_identities:
                raise ValueError(f"同一身份只能登记一个当班区间: {duty.identity}")
            seen_identities.add(duty.identity)

        self._handovers = tuple(ordered)
        self._versions = tuple(versions)
        self._times = tuple(times)
        self._duties = tuple(duties)
        self.grace_period = grace_period

    # ---- 基本查询 -----------------------------------------------------

    @property
    def handovers(self) -> tuple[Handover, ...]:
        return self._handovers

    @property
    def duties(self) -> tuple[Duty, ...]:
        return self._duties

    def version_at(self, t: int) -> int:
        """时刻 ``t`` 生效的席位版本（取最后一个 ``at <= t`` 的交接）。"""
        idx = bisect_right(self._times, t) - 1
        if idx < 0:
            raise ValueError(
                f"时刻 {t} 早于席位初始版本生效时间 {self._times[0]}"
            )
        return self._versions[idx]

    def handover_time(self, version: int) -> int | None:
        """指定版本的生效时间；版本不存在返回 ``None``。"""
        offset = version - self._versions[0]
        if 0 <= offset < len(self._versions):
            return self._times[offset]
        return None

    def duty_of(self, identity: str) -> Duty | None:
        for duty in self._duties:
            if duty.identity == identity:
                return duty
        return None

    def active_identities(self, t: int) -> tuple[str, ...]:
        """时刻 ``t`` 处于当班状态的全部身份（按登记顺序）。"""
        return tuple(d.identity for d in self._duties if d.active_at(t))

    def _duty_status(self, identity: str, t: int) -> tuple[bool, str | None]:
        """返回 ``(是否当班, 拒绝原因)``。"""
        duty = self.duty_of(identity)
        if duty is None:
            return False, REASON_NOT_ON_DUTY
        if duty.active_at(t):
            return True, None
        if (
            duty.revoked_at is not None
            and duty.start <= t < duty.end
            and t >= duty.revoked_at
        ):
            return False, REASON_SUBSTITUTE_REVOKED
        return False, REASON_NOT_ON_DUTY

    # ---- 单回执核对 ---------------------------------------------------

    def inspect_receipt(self, receipt: Receipt, request: Request) -> Decision:
        """对单张回执做规则核对，返回 :class:`Decision`。

        本方法只判断回执本身是否成立；同一身份的重复签认在
        :func:`receipt_audit.audit.audit_receipts` 聚合阶段处理。
        """
        common = dict(
            receipt_id=receipt.receipt_id,
            identity=receipt.identity,
            ref_version=receipt.ref_version,
        )

        def reject(reason: str, detail: str) -> Decision:
            return Decision(accepted=False, reason=reason, detail=detail, **common)

        # 规则 1：发出时刻的当班身份（含代班撤销判定）
        on_duty, duty_reason = self._duty_status(
            receipt.identity, receipt.issued_at
        )
        if not on_duty:
            return reject(
                duty_reason or REASON_NOT_ON_DUTY,
                f"身份 {receipt.identity} 在时刻 {receipt.issued_at} 不当班",
            )

        # 规则 2：引用版本必须存在且已生效
        ref_time = self.handover_time(receipt.ref_version)
        if ref_time is None:
            return reject(
                REASON_UNKNOWN_VERSION,
                f"席位不存在版本 {receipt.ref_version}",
            )
        if ref_time > receipt.issued_at:
            return reject(
                REASON_VERSION_FUTURE,
                f"版本 {receipt.ref_version} 于 {ref_time} 才生效，"
                f"回执发出于 {receipt.issued_at}",
            )

        # 规则 3/4：新旧版本以读回到达时刻的生效版本为准。
        # 交班时回执可能尚未读回，因此发出时引用的是当时版本，
        # 到达时却可能已经被新交接取代。
        arrival_at = receipt.arrival_at  # 已在 Receipt 构造期归一化
        assert arrival_at is not None
        current_version = self.version_at(arrival_at)

        # 规则 3：到达时引用版本仍是当前版本，直接采纳
        if receipt.ref_version == current_version:
            return Decision(
                accepted=True,
                reason=BASIS_CURRENT,
                basis_version=current_version,
                detail="回执读回时引用版本仍为当前版本",
                **common,
            )

        # 规则 4：引用版本在到达时刻已被取代（旧回执）
        supersede_time = self.handover_time(current_version)
        assert supersede_time is not None
        age = arrival_at - supersede_time

        # 4b：旧回执用于重新发起的请求 —— 优先于宽限期判断
        if request.issued_at >= supersede_time:
            return reject(
                REASON_REISSUED,
                f"请求 {request.request_id} 签发于 {request.issued_at}，"
                f"不早于取代交接 {supersede_time}；旧版本 "
                f"{receipt.ref_version} 的回执不能用于重新发起的请求",
            )

        # 4a：宽限期边界（arrival - handover <= grace 仍可采纳）
        if age > self.grace_period:
            return reject(
                REASON_GRACE_EXPIRED,
                f"旧回执读回延迟 {age} 超过宽限期 {self.grace_period}",
            )

        # 4c：宽限期内结束原请求
        return Decision(
            accepted=True,
            reason=BASIS_STALE_GRACE,
            basis_version=receipt.ref_version,
            detail=(
                f"旧版本 {receipt.ref_version} 回执在宽限期 "
                f"{self.grace_period} 内读回（延迟 {age}），可结束原请求"
            ),
            **common,
        )
