"""回执核对聚合层。

将逐张回执的 :class:`~receipt_audit.model.Decision` 按请求汇总：

- 同一身份对同一请求的后续有效回执视为重复签认
  (:data:`~receipt_audit.model.REASON_DUPLICATE_IDENTITY`)，不计入独立身份；
- 需要两人确认的请求必须取得两个**不同当班身份**的采纳签认；
- 核对按回执发出时间排序进行，与读回到达的先后无关，因此逆序抵达
  （后发先至）不会改变结论；
- 引用了未知请求的回执进入 ``orphan_receipts``；
- 没有任何回执的请求同样出现在结果中，标记为未满足。
"""

from __future__ import annotations

from .model import (
    Adoption,
    Decision,
    Receipt,
    Rejection,
    Request,
    RequestAudit,
    REASON_DUPLICATE_IDENTITY,
    REASON_UNKNOWN_REQUEST,
)
from .seat import SeatContext


def audit_receipts(
    context: SeatContext,
    requests: list[Request],
    receipts: list[Receipt],
) -> "AuditResult":
    """核对全部回执并按请求输出采纳签认与版本依据。

    :param context: 席位上下文（交接版本、当班区间、宽限期）。
    :param requests: 待核对的请求清单。
    :param receipts: 合成回执事件，读回顺序任意（内部按发出时间重排）。
    """
    request_ids = {r.request_id for r in requests}
    if len(request_ids) != len(requests):
        raise ValueError("request_id 不得重复")

    by_request: dict[str, list[Receipt]] = {r.request_id: [] for r in requests}
    orphans: list[Receipt] = []
    for receipt in receipts:
        if receipt.request_id in request_ids:
            by_request[receipt.request_id].append(receipt)
        else:
            orphans.append(receipt)

    request_map = {r.request_id: r for r in requests}
    audits: list[RequestAudit] = []

    for request in requests:
        bucket = by_request[request.request_id]
        # 发出时间为主序、回执标识为次序，保证结论与读回到达顺序无关
        ordered = sorted(bucket, key=lambda x: (x.issued_at, x.receipt_id))

        adopted: list[Adoption] = []
        rejected: list[Rejection] = []
        used_identities: set[str] = set()

        for receipt in ordered:
            decision: Decision = context.inspect_receipt(
                receipt, request_map[request.request_id]
            )
            if decision.accepted:
                if receipt.identity in used_identities:
                    rejected.append(
                        Rejection(
                            receipt_id=receipt.receipt_id,
                            identity=receipt.identity,
                            reason=REASON_DUPLICATE_IDENTITY,
                            ref_version=receipt.ref_version,
                            detail=(
                                f"身份 {receipt.identity} 已对请求 "
                                f"{request.request_id} 作出有效签认"
                            ),
                        )
                    )
                    continue
                used_identities.add(receipt.identity)
                adopted.append(
                    Adoption(
                        receipt_id=receipt.receipt_id,
                        identity=receipt.identity,
                        basis=decision.reason,
                        ref_version=receipt.ref_version,
                        basis_version=decision.basis_version,  # type: ignore[arg-type]
                    )
                )
            else:
                rejected.append(
                    Rejection(
                        receipt_id=receipt.receipt_id,
                        identity=receipt.identity,
                        reason=decision.reason,
                        ref_version=receipt.ref_version,
                        detail=decision.detail,
                    )
                )

        required = 2 if request.requires_two else 1
        audits.append(
            RequestAudit(
                request_id=request.request_id,
                required_confirmations=required,
                adopted=tuple(adopted),
                rejected=tuple(rejected),
                satisfied=len(adopted) >= required,
            )
        )

    return AuditResult(
        request_audits=tuple(audits),
        orphan_receipts=tuple(sorted(orphans, key=lambda x: x.receipt_id)),
    )


class AuditResult:
    """整批回执的核对结果。"""

    def __init__(
        self,
        request_audits: tuple[RequestAudit, ...],
        orphan_receipts: tuple[Receipt, ...],
    ) -> None:
        self.request_audits = request_audits
        self.orphan_receipts = orphan_receipts

    def for_request(self, request_id: str) -> RequestAudit:
        for audit in self.request_audits:
            if audit.request_id == request_id:
                return audit
        raise KeyError(f"未知请求: {request_id}")

    def rejected_for(self, request_id: str) -> tuple[Rejection, ...]:
        return self.for_request(request_id).rejected

    def summary(self) -> str:
        """便于人工读校的文本汇总。"""
        lines: list[str] = []
        for audit in self.request_audits:
            status = "已满足" if audit.satisfied else "未满足"
            lines.append(
                f"请求 {audit.request_id}（需 {audit.required_confirmations} 人）"
                f"-> {status}"
            )
            for adoption in audit.adopted:
                lines.append(
                    f"  采纳 {adoption.receipt_id} 身份={adoption.identity} "
                    f"依据={adoption.basis} 引用版本={adoption.ref_version} "
                    f"版本依据={adoption.basis_version}"
                )
            for rejection in audit.rejected:
                lines.append(
                    f"  驳回 {rejection.receipt_id} 身份={rejection.identity} "
                    f"原因={rejection.reason}"
                )
        for receipt in self.orphan_receipts:
            lines.append(
                f"孤儿回执 {receipt.receipt_id}：未知请求 "
                f"{receipt.request_id}（{REASON_UNKNOWN_REQUEST}）"
            )
        return "\n".join(lines)
