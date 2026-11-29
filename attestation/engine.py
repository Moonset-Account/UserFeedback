"""纯事件签认核查引擎。

输入待确认字段组、生效版本、合成终端读回回执、访客确认回执（以及
更正、代理更换事件和再确认策略），输出每个字段组：

1. 仍然缺失的签认（哪些字段还没有有效确认）；
2. 可复核的读回证据（每张读回回执的状态及其上的确认情况）。

设计约定（详见 README）：

* 纯函数：不修改任何入参、不做 I/O、相同输入恒得相同输出；
* 顺序以事件 ``observed_at`` 为准，同刻按 读回 < 更正 < 代理更换 <
  确认 的事件次序、再按 ``arrival_index`` 决胜，从而覆盖跨终端交错；
* 一次确认只确认其绑定读回承载的那个字段；
* 字段被更正后，同组内引用该字段、且读回发生在更正之前的旧确认作废，
  不相关字段组的确认保留；
* 代理更换后是否需要本人重新确认完全由输入策略决定。策略命中的组记录
  ``principal_required_since`` 门槛：门槛之后仅本人确认有效，代办人
  确认以 not_principal 作废，门槛之前的确认不受影响。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .events import (
    AgentChange,
    ConfirmationReceipt,
    FieldCorrection,
    FieldGroup,
    ReadbackReceipt,
    ReconfirmationPolicy,
)

__all__ = [
    # 读回证据状态
    "EVIDENCE_CURRENT",
    "EVIDENCE_SUPERSEDED_BY_CORRECTION",
    "EVIDENCE_STALE_VERSION",
    "EVIDENCE_CONTENT_MISMATCH",
    "EVIDENCE_UNKNOWN_GROUP",
    "EVIDENCE_UNKNOWN_FIELD",
    # 确认失效原因
    "REASON_BOUND_EVIDENCE_UNUSABLE",
    "REASON_CORRECTION",
    "REASON_STALE_VERSION",
    "REASON_CONTENT_MISMATCH",
    "REASON_NOT_PRINCIPAL",
    "REASON_ORPHAN_READBACK",
    "REASON_CONFIRMATION_BEFORE_READBACK",
    # 确认状态
    "CONFIRMATION_VALID",
    "CONFIRMATION_VOID",
    "CONFIRMATION_ORPHAN",
    # 输出结构与入口
    "Anomaly",
    "ConfirmationStatus",
    "ReadbackEvidence",
    "GroupVerification",
    "VerificationReport",
    "verify",
    "verify_events",
]

# ---------------------------------------------------------------------------
# 状态与原因常量
# ---------------------------------------------------------------------------

EVIDENCE_CURRENT = "current"
EVIDENCE_SUPERSEDED_BY_CORRECTION = "superseded_by_correction"
EVIDENCE_STALE_VERSION = "stale_version"
EVIDENCE_CONTENT_MISMATCH = "content_mismatch"
EVIDENCE_UNKNOWN_GROUP = "unknown_group"
EVIDENCE_UNKNOWN_FIELD = "unknown_field"

REASON_BOUND_EVIDENCE_UNUSABLE = "bound_evidence_unusable"
REASON_CORRECTION = "superseded_by_correction"
REASON_STALE_VERSION = "stale_version"
REASON_CONTENT_MISMATCH = "content_mismatch"
REASON_NOT_PRINCIPAL = "not_principal_after_agent_change"
REASON_ORPHAN_READBACK = "bound_readback_unknown"
REASON_CONFIRMATION_BEFORE_READBACK = "confirmation_before_readback"

CONFIRMATION_VALID = "valid"
CONFIRMATION_VOID = "void"
CONFIRMATION_ORPHAN = "orphan"

# 同一时间戳上的事件类别决胜次序：先发生念读，再发生编辑，再换代理，
# 最后才是确认。语义上"确认"永远针对它之前已经存在的读回。
_TYPE_RANK = {
    ReadbackReceipt: 0,
    FieldCorrection: 1,
    AgentChange: 2,
    ConfirmationReceipt: 3,
}


# ---------------------------------------------------------------------------
# 输出结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Anomaly:
    """不阻断核查、但需要单独暴露的异常记录。"""

    code: str
    message: str
    event_kind: str
    event_id: str | None = None
    group_id: str | None = None
    field_id: str | None = None


@dataclass(frozen=True)
class ConfirmationStatus:
    """一张确认回执的核查结论。"""

    confirmation: ConfirmationReceipt
    status: str
    reasons: tuple[str, ...] = ()
    bound_readback: ReadbackReceipt | None = None
    terminal_id: str = ""
    observed_at: int = 0

    @property
    def is_valid(self) -> bool:
        return self.status == CONFIRMATION_VALID


@dataclass(frozen=True)
class ReadbackEvidence:
    """一张可复核的读回证据及其状态、绑定在其上的确认。"""

    readback: ReadbackReceipt
    status: str
    confirmations: tuple[ConfirmationStatus, ...] = ()

    @property
    def receipt_id(self) -> str:
        return self.readback.receipt_id

    @property
    def has_valid_confirmation(self) -> bool:
        return any(item.is_valid for item in self.confirmations)


@dataclass(frozen=True)
class GroupVerification:
    """单个字段组的核查结论。"""

    group: FieldGroup
    missing_attestations: tuple[str, ...]
    evidence: tuple[ReadbackEvidence, ...]
    corrections: tuple[FieldCorrection, ...] = ()
    principal_required_since: int | None = None
    anomalies: tuple[Anomaly, ...] = ()

    @property
    def is_complete(self) -> bool:
        return not self.missing_attestations

    def evidence_for(self, receipt_id: str) -> ReadbackEvidence | None:
        for item in self.evidence:
            if item.receipt_id == receipt_id:
                return item
        return None


@dataclass(frozen=True)
class VerificationReport:
    """整次核查的完整报告。"""

    groups: Mapping[str, GroupVerification]
    orphan_confirmations: tuple[ConfirmationStatus, ...]
    anomalies: tuple[Anomaly, ...]
    effective_versions: Mapping[str, int]

    def group(self, group_id: str) -> GroupVerification:
        return self.groups[group_id]


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------


def _event_key(event: object) -> tuple[int, int, int]:
    observed_at = getattr(event, "observed_at")
    arrival_index = getattr(event, "arrival_index", 0)
    return (observed_at, _TYPE_RANK[type(event)], arrival_index)


def _freeze_versions(
    groups: Sequence[FieldGroup],
    effective_versions: int | Mapping[str, int],
) -> dict[str, int]:
    if isinstance(effective_versions, int):
        return {group.group_id: effective_versions for group in groups}
    resolved: dict[str, int] = {}
    for group in groups:
        if group.group_id not in effective_versions:
            raise KeyError(
                f"effective_versions 缺少字段组 {group.group_id!r} 的生效版本"
            )
        resolved[group.group_id] = int(effective_versions[group.group_id])
    return resolved


def _as_policy(
    policy: ReconfirmationPolicy | Callable[[str, AgentChange], bool] | None,
) -> ReconfirmationPolicy:
    if policy is None:
        # 默认策略：不内置任何业务假设，代理更换不强制重新确认。
        from .policies import NoReconfirmation

        return NoReconfirmation()
    if callable(policy) and not hasattr(policy, "requires_principal_reconfirmation"):
        from .policies import CallableReconfirmationPolicy

        return CallableReconfirmationPolicy(policy)
    return policy  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def verify(
    groups: Sequence[FieldGroup],
    effective_versions: int | Mapping[str, int],
    readbacks: Sequence[ReadbackReceipt] = (),
    confirmations: Sequence[ConfirmationReceipt] = (),
    corrections: Sequence[FieldCorrection] = (),
    agent_changes: Sequence[AgentChange] = (),
    reconfirmation_policy: (
        ReconfirmationPolicy | Callable[[str, AgentChange], bool] | None
    ) = None,
) -> VerificationReport:
    """执行纯事件核查。

    参数
    ----
    groups:
        待确认字段组声明。
    effective_versions:
        生效版本。可传一个整数（所有组共用），或 ``{group_id: version}``。
    readbacks / confirmations / corrections / agent_changes:
        各类事件回执，允许以任意到达顺序传入——引擎按事件时间重放。
    reconfirmation_policy:
        代理更换后决定某组是否需要本人重新确认的策略；可传策略对象、
        同签名函数，或 ``None``（等同于 :class:`NoReconfirmation`）。
    """

    groups = tuple(groups)
    readbacks = tuple(readbacks)
    confirmations = tuple(confirmations)
    corrections = tuple(corrections)
    agent_changes = tuple(agent_changes)
    policy = _as_policy(reconfirmation_policy)
    versions = _freeze_versions(groups, effective_versions)

    group_index = {group.group_id: group for group in groups}
    anomalies: list[Anomaly] = []

    # 业务顺序只看事件时间与决胜键，不看列表位置；下面各索引与汇总
    # 均通过 _event_key 排序后构建，从而支持任意到达顺序与跨终端交错。

    # 读回索引（重复 id 记异常，先到者占用）。
    readback_index: dict[str, ReadbackReceipt] = {}
    seen_readback_ids: set[str] = set()
    for rb in sorted(readbacks, key=_event_key):
        if rb.receipt_id in seen_readback_ids:
            anomalies.append(
                Anomaly(
                    code="duplicate_readback_id",
                    message=f"读回回执 id {rb.receipt_id!r} 重复，忽略后者",
                    event_kind="ReadbackReceipt",
                    event_id=rb.receipt_id,
                    group_id=rb.group_id,
                    field_id=rb.field_id,
                )
            )
            continue
        seen_readback_ids.add(rb.receipt_id)
        readback_index[rb.receipt_id] = rb

    # 同组同字段的更正时间线（已按时间排序）。
    correction_times: dict[tuple[str, str], list[int]] = {}
    for correction in sorted(corrections, key=_event_key):
        group = group_index.get(correction.group_id)
        if group is None:
            anomalies.append(
                Anomaly(
                    code="correction_unknown_group",
                    message=(
                        f"更正引用了未知字段组 {correction.group_id!r}，"
                        "不影响任何组的核查"
                    ),
                    event_kind="FieldCorrection",
                    group_id=correction.group_id,
                    field_id=correction.field_id,
                )
            )
            continue
        if group.spec(correction.field_id) is None:
            anomalies.append(
                Anomaly(
                    code="correction_unknown_field",
                    message=(
                        f"组 {correction.group_id!r} 中没有字段 "
                        f"{correction.field_id!r}，更正被忽略"
                    ),
                    event_kind="FieldCorrection",
                    group_id=correction.group_id,
                    field_id=correction.field_id,
                )
            )
            continue
        correction_times.setdefault(
            (correction.group_id, correction.field_id), []
        ).append(correction.observed_at)

    # 代理更换按时间排序；策略决定每个组的"需本人确认起点"。
    sorted_agent_changes = sorted(agent_changes, key=_event_key)
    principal_required_since: dict[str, int] = {}
    for change in sorted_agent_changes:
        for group in groups:
            if policy.requires_principal_reconfirmation(group.group_id, change):
                # 多次更换取最近一次的时间作为门槛。
                principal_required_since[group.group_id] = change.observed_at

    # 重复确认 id 记异常。
    seen_confirmation_ids: set[str] = set()
    duplicate_confirmation_ids: set[str] = set()
    for conf in confirmations:
        if conf.receipt_id in seen_confirmation_ids:
            duplicate_confirmation_ids.add(conf.receipt_id)
            anomalies.append(
                Anomaly(
                    code="duplicate_confirmation_id",
                    message=(
                        f"确认回执 id {conf.receipt_id!r} 重复，"
                        "重复件仍逐条核查但请上游排查"
                    ),
                    event_kind="ConfirmationReceipt",
                    event_id=conf.receipt_id,
                )
            )
        seen_confirmation_ids.add(conf.receipt_id)

    # 先核查确认（含孤儿），再挂回到对应读回证据上。
    confirmation_statuses: list[ConfirmationStatus] = []
    orphan_statuses: list[ConfirmationStatus] = []
    for conf in sorted(confirmations, key=_event_key):
        bound = readback_index.get(conf.bound_readback_id)
        if bound is None:
            status = ConfirmationStatus(
                confirmation=conf,
                status=CONFIRMATION_ORPHAN,
                reasons=(REASON_ORPHAN_READBACK,),
                bound_readback=None,
                terminal_id=conf.terminal_id,
                observed_at=conf.observed_at,
            )
            orphan_statuses.append(status)
            confirmation_statuses.append(status)
            anomalies.append(
                Anomaly(
                    code="confirmation_bound_readback_unknown",
                    message=(
                        f"确认 {conf.receipt_id!r} 绑定的读回 "
                        f"{conf.bound_readback_id!r} 不存在，确认无法生效"
                    ),
                    event_kind="ConfirmationReceipt",
                    event_id=conf.receipt_id,
                )
            )
            continue

        reasons = _evaluate_confirmation(
            conf=conf,
            readback=bound,
            group_index=group_index,
            correction_times=correction_times,
            versions=versions,
            principal_required_since=principal_required_since,
            anomalies=anomalies,
        )
        confirmation_statuses.append(
            ConfirmationStatus(
                confirmation=conf,
                status=CONFIRMATION_VOID if reasons else CONFIRMATION_VALID,
                reasons=tuple(reasons),
                bound_readback=bound,
                terminal_id=conf.terminal_id,
                observed_at=conf.observed_at,
            )
        )

    # 按组汇总证据与缺失签认。
    report_groups: dict[str, GroupVerification] = {}
    statuses_by_readback: dict[str, list[ConfirmationStatus]] = {}
    for status in confirmation_statuses:
        if status.bound_readback is not None:
            statuses_by_readback.setdefault(
                status.bound_readback.receipt_id, []
            ).append(status)

    for group in groups:
        group_readbacks = [
            rb for rb in sorted(readbacks, key=_event_key)
            if rb.group_id == group.group_id
        ]
        evidence_items: list[ReadbackEvidence] = []
        covered_fields: set[str] = set()

        for rb in group_readbacks:
            evidence_status = _evaluate_readback(
                rb, group, versions, correction_times, anomalies
            )
            attached = tuple(
                sorted(
                    statuses_by_readback.get(rb.receipt_id, ()),
                    key=lambda item: _event_key(item.confirmation),
                )
            )
            evidence_items.append(
                ReadbackEvidence(
                    readback=rb,
                    status=evidence_status,
                    confirmations=attached,
                )
            )
            if any(item.is_valid for item in attached):
                if group.spec(rb.field_id) is not None:
                    covered_fields.add(rb.field_id)

        missing = tuple(
            field_id
            for field_id in group.field_ids
            if field_id not in covered_fields
        )
        group_corrections = tuple(
            sorted(
                (
                    correction
                    for correction in corrections
                    if correction.group_id == group.group_id
                    and group.spec(correction.field_id) is not None
                ),
                key=_event_key,
            )
        )
        group_anomalies = tuple(
            anomaly
            for anomaly in anomalies
            if anomaly.group_id == group.group_id
        )
        report_groups[group.group_id] = GroupVerification(
            group=group,
            missing_attestations=missing,
            evidence=tuple(evidence_items),
            corrections=group_corrections,
            principal_required_since=principal_required_since.get(group.group_id),
            anomalies=group_anomalies,
        )

    # 读回引用了未声明的组：单独成异常（无法挂到任何组的证据里）。
    for rb in sorted(readbacks, key=_event_key):
        if rb.group_id not in group_index:
            anomalies.append(
                Anomaly(
                    code="readback_unknown_group",
                    message=(
                        f"读回 {rb.receipt_id!r} 引用了未知字段组 "
                        f"{rb.group_id!r}，不计入任何组的证据"
                    ),
                    event_kind="ReadbackReceipt",
                    event_id=rb.receipt_id,
                    group_id=rb.group_id,
                    field_id=rb.field_id,
                )
            )

    return VerificationReport(
        groups=MappingProxyType(report_groups),
        orphan_confirmations=tuple(
            sorted(orphan_statuses, key=lambda item: _event_key(item.confirmation))
        ),
        anomalies=tuple(anomalies),
        effective_versions=MappingProxyType(dict(versions)),
    )


def verify_events(
    groups: Sequence[FieldGroup],
    effective_versions: int | Mapping[str, int],
    events: Sequence[object],
    reconfirmation_policy: (
        ReconfirmationPolicy | Callable[[str, AgentChange], bool] | None
    ) = None,
) -> VerificationReport:
    """混合事件流入口：把交错到达的各类事件放在同一个序列里传入。

    引擎内部按事件类型拆分后交给 :func:`verify`，因此两个入口的判定
    规则完全一致。
    """

    readbacks: list[ReadbackReceipt] = []
    confirmations: list[ConfirmationReceipt] = []
    corrections: list[FieldCorrection] = []
    agent_changes: list[AgentChange] = []
    for event in events:
        if isinstance(event, ReadbackReceipt):
            readbacks.append(event)
        elif isinstance(event, ConfirmationReceipt):
            confirmations.append(event)
        elif isinstance(event, FieldCorrection):
            corrections.append(event)
        elif isinstance(event, AgentChange):
            agent_changes.append(event)
        else:
            raise TypeError(f"不支持的事件类型: {type(event).__name__}")
    return verify(
        groups=groups,
        effective_versions=effective_versions,
        readbacks=readbacks,
        confirmations=confirmations,
        corrections=corrections,
        agent_changes=agent_changes,
        reconfirmation_policy=reconfirmation_policy,
    )


# ---------------------------------------------------------------------------
# 判定细节
# ---------------------------------------------------------------------------


def _evaluate_readback(
    rb: ReadbackReceipt,
    group: FieldGroup,
    versions: Mapping[str, int],
    correction_times: Mapping[tuple[str, str], list[int]],
    anomalies: list[Anomaly],
) -> str:
    """返回读回证据的单一主状态（优先级从严到宽）。"""

    spec = group.spec(rb.field_id)
    if spec is None:
        anomalies.append(
            Anomaly(
                code="readback_unknown_field",
                message=(
                    f"读回 {rb.receipt_id!r} 引用了组 {group.group_id!r} "
                    f"中不存在的字段 {rb.field_id!r}"
                ),
                event_kind="ReadbackReceipt",
                event_id=rb.receipt_id,
                group_id=group.group_id,
                field_id=rb.field_id,
            )
        )
        return EVIDENCE_UNKNOWN_FIELD

    # 更正发生在读回之后：这张读回念的是旧值，已被更正取代。
    later_corrections = [
        moment
        for moment in correction_times.get((group.group_id, rb.field_id), ())
        if moment >= rb.observed_at
    ]
    if later_corrections:
        return EVIDENCE_SUPERSEDED_BY_CORRECTION

    if rb.version != versions[group.group_id]:
        return EVIDENCE_STALE_VERSION

    if rb.readback_value != spec.expected_value:
        return EVIDENCE_CONTENT_MISMATCH

    return EVIDENCE_CURRENT


def _evaluate_confirmation(
    *,
    conf: ConfirmationReceipt,
    readback: ReadbackReceipt,
    group_index: Mapping[str, FieldGroup],
    correction_times: Mapping[tuple[str, str], list[int]],
    versions: Mapping[str, int],
    principal_required_since: Mapping[str, int],
    anomalies: list[Anomaly],
) -> list[str]:
    """收集确认的全部失效原因；空列表表示确认有效。原因可叠加。"""

    reasons: list[str] = []
    group = group_index.get(readback.group_id)

    # 规则零：确认在其绑定读回发生之前就到达（终端交错乱序），
    # 一次确认只能确认已经念出的读回内容，乱序件不生效。
    if conf.observed_at < readback.observed_at:
        reasons.append(REASON_CONFIRMATION_BEFORE_READBACK)

    # 规则一：读回本身不可复核（未知组/未知字段），确认无法成立。
    if group is None:
        reasons.append(REASON_BOUND_EVIDENCE_UNUSABLE)
    elif group.spec(readback.field_id) is None:
        reasons.append(REASON_BOUND_EVIDENCE_UNUSABLE)

    # 规则二：同组同字段在读回之后发生过更正 -> 旧确认作废。
    # 仅同组命中；其他字段组的更正与本确认无关。
    if group is not None:
        later_corrections = [
            moment
            for moment in correction_times.get(
                (readback.group_id, readback.field_id), ()
            )
            if moment >= readback.observed_at
        ]
        if later_corrections:
            reasons.append(REASON_CORRECTION)

        # 规则三：读回版本与生效版本不一致。
        if readback.version != versions[readback.group_id]:
            reasons.append(REASON_STALE_VERSION)

        # 规则四：读回内容与字段期望值不一致。
        spec = group.spec(readback.field_id)
        if spec is not None and readback.readback_value != spec.expected_value:
            reasons.append(REASON_CONTENT_MISMATCH)

    # 规则五：代理更换后策略要求本人重新确认。
    # 门槛（最近一次适用的代理更换时间）之后：
    #   * 本人确认 -> 仍然有效，满足重新签认要求；
    #   * 代办人/代理确认 -> 失效（not_principal）。
    # 门槛之前的确认不受此规则影响；组级 principal_required_since
    # 仍会提示该组在更换后需要重新签认。
    threshold = principal_required_since.get(readback.group_id)
    if (
        threshold is not None
        and conf.observed_at >= threshold
        and (group is None or conf.principal != group.principal_id)
    ):
        reasons.append(REASON_NOT_PRINCIPAL)

    return reasons
