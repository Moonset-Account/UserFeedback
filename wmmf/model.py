"""精确加权最大最小公平（Weighted Max-Min Fairness, WMMF）分配库。

领域模型
--------
* :class:`Link`（链路 / 端口）：有一个有限容量 ``capacity``。
* :class:`Flow`（流）：有固定路径 ``path``（链路 id 的有序序列）、
  正权重 ``weight``、最低保证 ``min_rate`` 与可选上限 ``max_rate``。

所有速率、容量、权重在内部都转换为 :class:`fractions.Fraction`，
因此分配结果是**精确有理数**，不存在浮点误差。

公开入口见 :mod:`wmmf` 包的 ``__init__``。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Mapping, Optional, Union

__all__ = [
    "NumberLike",
    "to_fraction",
    "Link",
    "Flow",
    "MinContribution",
    "MinViolation",
    "FeasibilityReport",
    "MinimumGuaranteeError",
    "FreezeConstraint",
    "FlowAllocation",
    "AllocationResult",
]

#: 可被精确转换为 :class:`~fractions.Fraction` 的输入类型。
#: int / Fraction / 十进制字符串（如 ``"1/3"``、``"0.25"``）是精确的；
#: float 按其最短十进制表示转换（例如 ``0.1 -> 1/10``）。
NumberLike = Union[int, Fraction, str, Decimal, float]


def to_fraction(value: NumberLike, field_name: str = "value") -> Fraction:
    """把多种数值输入精确转换为 :class:`Fraction`。

    字符串支持 ``"3"``、``"1/3"``、``"0.5"`` 等 :class:`Fraction`
    原生接受的写法。无法转换时抛出 :class:`ValueError` 或 :class:`TypeError`。
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # bool 是 int 的子类，先处理
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Decimal):
        return Fraction(value)
    if isinstance(value, float):
        # 按用户写下的最短十进制形式解释，避免 0.1 -> 3602879701896397/...
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{field_name} 是空字符串，无法转换为有理数")
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(
                f"{field_name}={value!r} 不是合法的有理数（可使用整数、'1/3' 或 '0.25'）"
            ) from exc
    raise TypeError(
        f"{field_name} 的类型 {type(value).__name__} 不受支持；"
        "请使用 int、Fraction、str、Decimal 或 float"
    )


@dataclass(frozen=True)
class Link:
    """一条共享链路（对应网络中的一个端口 / 链路）。

    :param id: 链路唯一标识（非空字符串）。
    :param capacity: 链路容量，必须 ``>= 0``。
    """

    id: str
    capacity: Any

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Link.id 必须是非空字符串")
        cap = to_fraction(self.capacity, f"链路 {self.id!r} 的 capacity")
        if cap < 0:
            raise ValueError(f"链路 {self.id!r} 的 capacity 不能为负：{cap}")
        object.__setattr__(self, "capacity", cap)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Link(id={self.id!r}, capacity={self.capacity})"


@dataclass(frozen=True)
class Flow:
    """一条端到端流。

    :param id: 流唯一标识。
    :param path: 固定路径上的链路 id 序列；至少包含一条链路，且所有 id
        必须在链路集合中存在（由引擎校验）。若同一链路在路径中重复出现，
        则按经过次数累计该流对链路容量的占用。
    :param weight: 正权重 ``w_i``；公平水位定义为
        ``lambda_i = (rate_i - min_rate_i) / weight_i``。
    :param min_rate: 最低保证速率，``>= 0``，默认 0。
    :param max_rate: 速率上限，必须 ``>= min_rate``；``None`` 表示无上限
        （此时流仍会被路径上的瓶颈链路约束）。题面场景均给出上限。
    """

    id: str
    path: Any
    weight: Any
    min_rate: Any = 0
    max_rate: Any = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Flow.id 必须是非空字符串")

        if isinstance(self.path, str):
            path: tuple[str, ...] = (self.path,)
        else:
            try:
                path = tuple(self.path)
            except TypeError as exc:
                raise TypeError(f"流 {self.id!r} 的 path 必须是链路 id 的可迭代序列") from exc
        if not path:
            raise ValueError(f"流 {self.id!r} 的 path 至少要包含一条链路")
        for lid in path:
            if not isinstance(lid, str) or not lid.strip():
                raise ValueError(f"流 {self.id!r} 的 path 中存在非法链路 id：{lid!r}")
        object.__setattr__(self, "path", path)

        w = to_fraction(self.weight, f"流 {self.id!r} 的 weight")
        if w <= 0:
            raise ValueError(f"流 {self.id!r} 的 weight 必须为正数，得到 {w}")
        object.__setattr__(self, "weight", w)

        m = to_fraction(self.min_rate, f"流 {self.id!r} 的 min_rate")
        if m < 0:
            raise ValueError(f"流 {self.id!r} 的 min_rate 不能为负：{m}")
        object.__setattr__(self, "min_rate", m)

        if self.max_rate is None:
            object.__setattr__(self, "max_rate", None)
        else:
            mcap = to_fraction(self.max_rate, f"流 {self.id!r} 的 max_rate")
            if mcap < m:
                raise ValueError(
                    f"流 {self.id!r} 的 max_rate={mcap} 小于 min_rate={m}"
                )
            object.__setattr__(self, "max_rate", mcap)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        cap = "None" if self.max_rate is None else str(self.max_rate)
        return (
            f"Flow(id={self.id!r}, path={list(self.path)!r}, "
            f"weight={self.weight}, min={self.min_rate}, max={cap})"
        )


@dataclass(frozen=True)
class MinContribution:
    """最低保证可行性检查中，某条超额链路的一个贡献流。"""

    flow_id: str
    min_rate: Fraction


@dataclass(frozen=True)
class MinViolation:
    """一条无法满足全部最低保证的链路（超额端口）。

    :param link_id: 超额链路 / 端口 id。
    :param capacity: 链路容量 ``C_l``。
    :param required_minimum: 经过该链路的所有流最低保证之和
        ``S_l = sum_i min_rate_i``（重复经过按次数累计）。
    :param excess: 超额量 ``S_l - C_l > 0``。
    :param contributions: 贡献最低保证负载的流及其 min_rate。
    """

    link_id: str
    capacity: Fraction
    required_minimum: Fraction
    excess: Fraction
    contributions: tuple[MinContribution, ...]


@dataclass(frozen=True)
class FeasibilityReport:
    """全部最低保证能否成立的检查报告。"""

    feasible: bool
    violations: tuple[MinViolation, ...]
    #: 每条链路的最低保证负载之和（无论是否超额）。
    min_loads: Mapping[str, Fraction]

    @property
    def overloaded_links(self) -> tuple[str, ...]:
        """所有超额链路 id（保持链路输入顺序）。"""
        return tuple(v.link_id for v in self.violations)

    def assert_feasible(self) -> None:
        """若最低保证不可行则抛出 :class:`MinimumGuaranteeError`。"""
        if not self.feasible:
            raise MinimumGuaranteeError(self)


class MinimumGuaranteeError(RuntimeError):
    """最低保证无法满足时抛出，携带完整的 :class:`FeasibilityReport`。"""

    def __init__(self, report: FeasibilityReport):
        self.report = report
        lines = ["最低保证无法全部满足，以下端口超额："]
        for v in report.violations:
            contrib = ", ".join(
                f"{c.flow_id}={c.min_rate}" for c in v.contributions
            )
            lines.append(
                f"  - 链路/端口 {v.link_id}: 容量 C={v.capacity}，"
                f"最低保证需求 S={v.required_minimum}，超额 {v.excess}；"
                f"贡献流: {contrib}"
            )
        super().__init__("\n".join(lines))


@dataclass(frozen=True)
class FreezeConstraint:
    """导致一条流在水填充过程中被“冻结”的约束。

    :param kind: ``"cap"`` 表示命中流自身上限；``"link"`` 表示命中瓶颈链路。
    :param level: 冻结时的公平水位 ``lambda = surplus / weight``（有理数）。
    :param target: ``kind=="cap"`` 时为上限总速率（Fraction）；
        ``kind=="link"`` 时为瓶颈链路 id（str）。
    """

    kind: str
    level: Fraction
    target: Any = None

    @property
    def is_cap(self) -> bool:
        return self.kind == "cap"

    @property
    def is_link(self) -> bool:
        return self.kind == "link"

    def describe(self) -> str:
        if self.is_cap:
            return f"上限 max_rate={self.target}（水位 λ={self.level}）"
        return f"瓶颈链路 {self.target}（水位 λ={self.level}）"


@dataclass(frozen=True)
class FlowAllocation:
    """单条流的精确分配结果。"""

    flow_id: str
    #: 最终总速率 ``r_i = min_rate_i + surplus_i``（精确 Fraction）。
    rate: Fraction
    min_rate: Fraction
    #: 超过最低保证的部分 ``x_i = r_i - min_rate_i``。
    surplus: Fraction
    weight: Fraction
    #: 公平量 / 水位 ``lambda_i = surplus_i / weight_i``。
    water_level: Fraction
    #: 上限总速率；无上限时为 ``None``。
    cap_rate: Optional[Fraction]
    #: 冻结该流的全部并列约束（上限与一个或多个同时饱和的瓶颈链路）。
    constraints: tuple[FreezeConstraint, ...]

    @property
    def frozen_by(self) -> FreezeConstraint:
        """首要冻结约束：若命中上限则为上限，否则为第一个瓶颈链路。"""
        for constraint in self.constraints:
            if constraint.is_cap:
                return constraint
        return self.constraints[0]

    @property
    def bottleneck_links(self) -> tuple[str, ...]:
        """在冻结水位上同时饱和、并限制该流的所有链路 id。"""
        return tuple(c.target for c in self.constraints if c.is_link)

    @property
    def at_cap(self) -> bool:
        """是否正好运行在上限。"""
        return self.cap_rate is not None and self.rate == self.cap_rate

    def as_dict(self) -> dict[str, Any]:
        """转为 JSON 友好的字典（有理数以精确字符串表示）。"""
        return {
            "flow_id": self.flow_id,
            "rate": str(self.rate),
            "min_rate": str(self.min_rate),
            "surplus": str(self.surplus),
            "weight": str(self.weight),
            "water_level": str(self.water_level),
            "cap_rate": None if self.cap_rate is None else str(self.cap_rate),
            "at_cap": self.at_cap,
            "frozen_by": f"{self.frozen_by.kind}:{self.frozen_by.target}",
            "bottleneck_links": list(self.bottleneck_links),
            "constraints": [
                {
                    "kind": c.kind,
                    "level": str(c.level),
                    "target": str(c.target),
                }
                for c in self.constraints
            ],
        }


@dataclass(frozen=True)
class AllocationResult:
    """一次完整求解的结果。

    当 ``feasible is False`` 时，``allocations`` 为空，
    ``report.violations`` 给出全部超额端口；此时 ``link_loads``
    存放各链路的最低保证需求（可能超过容量）。
    """

    feasible: bool
    allocations: Mapping[str, FlowAllocation]
    #: 每条链路的最终（或最低保证）负载，键为链路 id。
    link_loads: Mapping[str, Fraction]
    #: 每条链路的剩余容量 ``capacity - link_load``（精确）。
    residual_capacity: Mapping[str, Fraction]
    report: Optional[FeasibilityReport] = None
    algorithm: str = "weighted-max-min-water-filling-exact"

    @property
    def violations(self) -> tuple[MinViolation, ...]:
        return self.report.violations if self.report is not None else ()

    @property
    def overloaded_links(self) -> tuple[str, ...]:
        return tuple(v.link_id for v in self.violations)

    @property
    def saturated_links(self) -> tuple[str, ...]:
        """负载恰好等于容量的链路 id。"""
        return tuple(
            lid
            for lid, residual in self.residual_capacity.items()
            if residual == 0
        )

    def rate_of(self, flow_id: str) -> Fraction:
        """取某条流的有理数速率；流不存在时抛出 KeyError。"""
        return self.allocations[flow_id].rate

    def allocation_of(self, flow_id: str) -> FlowAllocation:
        return self.allocations[flow_id]

    def as_dict(self) -> dict[str, Any]:
        """转为 JSON 友好的可序列化字典（所有有理数为精确字符串）。"""
        links: dict[str, Any] = {}
        for lid, load in self.link_loads.items():
            residual = self.residual_capacity.get(lid)
            links[lid] = {
                "load": str(load),
                "residual": None if residual is None else str(residual),
                "saturated": residual == 0 if residual is not None else None,
            }
        return {
            "feasible": self.feasible,
            "algorithm": self.algorithm,
            "overloaded_links": list(self.overloaded_links),
            "violations": [
                {
                    "link_id": v.link_id,
                    "capacity": str(v.capacity),
                    "required_minimum": str(v.required_minimum),
                    "excess": str(v.excess),
                    "contributions": [
                        {"flow_id": c.flow_id, "min_rate": str(c.min_rate)}
                        for c in v.contributions
                    ],
                }
                for v in self.violations
            ],
            "links": links,
            "flows": {fid: a.as_dict() for fid, a in self.allocations.items()},
        }
