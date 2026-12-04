"""验收编排：枚举名单的全部参与者集合，逐集合核对
“线性方案可还原”与“审批条件允许”是否恰好一致，并定位人数最少的差异。

核心入口：

* :func:`audit`：传入已构造的 :class:`~custody_acceptance.scheme.LinearSharingScheme`
  与审批条件，返回 :class:`AcceptanceReport`；
* :func:`verify_acceptance`：直接传入素数/矩阵/持有人/条件的便捷入口。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .condition import (
    Condition,
    condition_party_names,
    condition_to_dict,
    evaluate_condition,
    parse_condition,
)
from .scheme import (
    Coefficients,
    IndistinguishabilityWitness,
    LinearSharingScheme,
    MAX_PARTIES,
)

__all__ = [
    "Verdict",
    "AcceptanceReport",
    "audit",
    "verify_acceptance",
    "APPROVED_ONLY",
    "SCHEME_ONLY",
]

#: 审批允许、但线性方案不能还原（授权宽于能力，最需要警惕）
APPROVED_ONLY = "approved_without_reconstruction"
#: 线性方案能还原、但审批不允许（能力宽于授权）
SCHEME_ONLY = "reconstruction_without_approval"


@dataclass(frozen=True)
class Verdict:
    """单个参与者集合的核对结论。"""

    subset: Tuple[str, ...]
    size: int
    row_indices: Tuple[int, ...]
    reconstructable: bool
    approved: bool
    discrepancy_kind: Optional[str]
    coefficients: Optional[Coefficients] = None
    witness: Optional[IndistinguishabilityWitness] = None

    @property
    def agrees(self) -> bool:
        return self.reconstructable == self.approved

    def to_dict(self) -> dict:
        return {
            "subset": list(self.subset),
            "size": self.size,
            "row_indices": list(self.row_indices),
            "reconstructable": self.reconstructable,
            "approved": self.approved,
            "agrees": self.agrees,
            "discrepancy_kind": self.discrepancy_kind,
            "coefficients": self.coefficients.to_dict() if self.coefficients else None,
            "witness": self.witness.to_dict() if self.witness else None,
        }


@dataclass(frozen=True)
class AcceptanceReport:
    """整份验收报告。"""

    name: str
    prime: int
    random_layout: str
    parties: Tuple[str, ...]
    condition: Dict[str, Any]
    total_subsets: int
    verdicts: Tuple[Verdict, ...] = field(default_factory=tuple)
    discrepancies: Tuple[Verdict, ...] = field(default_factory=tuple)
    minimum_discrepancy_size: Optional[int] = None
    minimum_discrepancies: Tuple[Verdict, ...] = field(default_factory=tuple)
    counts: Dict[str, int] = field(default_factory=dict)

    @property
    def matches(self) -> bool:
        """两类集合是否恰好相等（无任何差异）。"""
        return len(self.discrepancies) == 0

    def render_text(self, *, max_detail: int = 8) -> str:
        """渲染中文文本报告（见 :mod:`custody_acceptance.report`）。"""
        from .report import render_report

        return render_report(self, max_detail=max_detail)

    @property
    def approved_only(self) -> Tuple[Verdict, ...]:
        return tuple(v for v in self.discrepancies if v.discrepancy_kind == APPROVED_ONLY)

    @property
    def scheme_only(self) -> Tuple[Verdict, ...]:
        return tuple(v for v in self.discrepancies if v.discrepancy_kind == SCHEME_ONLY)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "prime": self.prime,
            "random_layout": self.random_layout,
            "parties": list(self.parties),
            "condition": self.condition,
            "total_subsets": self.total_subsets,
            "families_exactly_equal": self.matches,
            "minimum_discrepancy_size": self.minimum_discrepancy_size,
            "counts": self.counts,
            "minimum_discrepancies": [v.to_dict() for v in self.minimum_discrepancies],
            "discrepancies": [v.to_dict() for v in self.discrepancies],
            "all_verdicts": [v.to_dict() for v in self.verdicts],
        }


def _resolve_parties(
    scheme: LinearSharingScheme,
    condition: Condition,
    parties: Optional[Sequence[str]],
    max_parties: int,
) -> Tuple[str, ...]:
    if parties is not None:
        roster: List[str] = []
        for name in parties:
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"参与方名称必须是非空字符串，收到 {name!r}")
            name = name.strip()
            if name not in roster:
                roster.append(name)
        missing_holders = [h for h in scheme.holders if h not in roster]
        if missing_holders:
            raise ValueError(
                "显式名单缺少矩阵行持有人: "
                + ", ".join(sorted(set(missing_holders)))
            )
        return tuple(roster)
    # 默认名单 = 持有人（按首次出现顺序）∪ 条件中引用的参与方
    roster = list(scheme.parties)
    for name in condition_party_names(condition):
        if name not in roster:
            roster.append(name)
    if len(roster) > max_parties:
        raise ValueError(
            f"参与方名单共 {len(roster)} 方，超过本题上限 {max_parties} 方"
        )
    return tuple(roster)


def audit(
    scheme: LinearSharingScheme,
    condition: Union[Condition, dict, str, list],
    parties: Optional[Sequence[str]] = None,
    *,
    name: str = "保管室验收",
    include_artifacts: bool = True,
    max_parties: int = MAX_PARTIES,
) -> AcceptanceReport:
    """枚举名单的全部子集并完成核对。

    :param scheme: 已构造的线性分片方案
    :param condition: 审批条件（条件树或 JSON 友好描述）
    :param parties: 显式参与方名单；默认取“持有人 ∪ 条件引用方”
    :param include_artifacts: 是否为每个差异集合附上组合系数或双输入见证
    :param max_parties: 名单上限（题面为 12）
    """
    cond = parse_condition(condition)
    roster = _resolve_parties(scheme, cond, parties, max_parties)
    # 名单可能包含条件引用但不持有任何行的参与方：补入方案以便行映射
    scheme.extend_roster(roster)
    n = len(roster)

    verdicts: List[Verdict] = []
    counts = {
        "reconstructable": 0,
        "approved": 0,
        "reconstructable_and_approved": 0,
        "neither": 0,
        APPROVED_ONLY: 0,
        SCHEME_ONLY: 0,
    }

    # 按人数从小到大、同人数按名单顺序枚举（itertools.combinations 保证确定性）
    for size in range(n + 1):
        for index_tuple in combinations(range(n), size):
            subset = tuple(roster[i] for i in index_tuple)
            present = frozenset(subset)
            approved = evaluate_condition(cond, present)

            coeff = scheme.coefficients_for(subset)
            reconstructable = coeff is not None
            rows = scheme.rows_for(subset)

            kind: Optional[str] = None
            witness: Optional[IndistinguishabilityWitness] = None
            if reconstructable != approved:
                kind = APPROVED_ONLY if approved else SCHEME_ONLY
                counts[kind] += 1
                if include_artifacts:
                    if not reconstructable:
                        witness = scheme.witness_for(subset)
            elif reconstructable:
                counts["reconstructable_and_approved"] += 1
            else:
                counts["neither"] += 1

            if reconstructable:
                counts["reconstructable"] += 1
            if approved:
                counts["approved"] += 1

            verdicts.append(
                Verdict(
                    subset=subset,
                    size=size,
                    row_indices=rows,
                    reconstructable=reconstructable,
                    approved=approved,
                    discrepancy_kind=kind,
                    coefficients=coeff,
                    witness=witness,
                )
            )

    discrepancies = tuple(v for v in verdicts if v.discrepancy_kind is not None)
    if discrepancies:
        min_size = min(v.size for v in discrepancies)
        minimum = tuple(v for v in discrepancies if v.size == min_size)
    else:
        min_size = None
        minimum = ()

    counts["total"] = 1 << n
    counts["matching"] = counts["reconstructable_and_approved"] + counts["neither"]
    counts["discrepancies"] = len(discrepancies)
    counts["minimum_discrepancy_size"] = min_size if min_size is not None else -1

    return AcceptanceReport(
        name=name,
        prime=scheme.p,
        random_layout=scheme.random_layout,
        parties=roster,
        condition=condition_to_dict(cond),
        total_subsets=(1 << n),
        verdicts=tuple(verdicts),
        discrepancies=discrepancies,
        minimum_discrepancy_size=min_size,
        minimum_discrepancies=minimum,
        counts=counts,
    )


def verify_acceptance(
    prime: int,
    matrix: Sequence[Sequence[int]],
    holders: Sequence[str],
    condition: Union[Condition, dict, str, list],
    parties: Optional[Sequence[str]] = None,
    random_layout: str = "independent",
    *,
    name: str = "保管室验收",
    include_artifacts: bool = True,
    max_parties: int = MAX_PARTIES,
) -> AcceptanceReport:
    """最常用的一站式入口：从原始输入直接得到验收报告。"""
    scheme = LinearSharingScheme(
        prime=prime,
        matrix=matrix,
        holders=holders,
        parties=parties,
        random_layout=random_layout,
        max_parties=max_parties,
    )
    return audit(
        scheme,
        condition,
        parties=parties,
        name=name,
        include_artifacts=include_artifacts,
        max_parties=max_parties,
    )
