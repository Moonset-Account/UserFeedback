"""离散机制隐私验收库。

对相邻数据集对 (data0, data1) 上的离散随机机制做验收：每个数据集下给出带
*有理数*概率的内部路径分布，再给出内部路径到客户端可见公开回执的映射。
验收对两个方向分别求所有公开事件（回执集合）中最大的超额概率，并返回达到
该最大值的回执集合。

本库是防御性的合规判定工具：只做精确的算术比较，不生成、不执行任何利用、
入侵或规避载荷；所有输入均由调用方在本地离线提供。

公开 API
--------
- audit_mechanism        主入口，对两个方向做完整验收
- aggregate_receipts     把一侧的路径分布按回执聚合成回执概率
- ReceiptMass / DirectionAudit / MechanismAuditReport  结果数据结构
- MechanismSpecError     输入规格非法时抛出

精确性约定
----------
所有概率、放大倍数 m、允许概率差 delta 都以 :class:`fractions.Fraction`
参与运算。int / Fraction / 形如 ``"p/q"`` 或 ``"n"`` 的有理数字符串，以及
``(numerator, denominator)`` 二元组都可作为输入；float 一律拒绝，因为二进
制浮点无法保证验收阈值比较的精确性。

验收口径
--------
对方向 A -> B 与公开事件 S（任意回执集合），超额概率定义为::

    excess_A->B(S) = P_A(S) - m * P_B(S)

由于该式对回执可加，单项超额 ``P_A(r) - m*P_B(r)`` 为正的回执全部纳入、
其余全部排除，即得到唯一的最大超额事件；单项恰为 0 的回执任选不改变最大
值，作为 ``tied_zero_receipts`` 单列。空事件恒给出超额 0，故最大超额恒非负。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Collection, Hashable, Mapping, Union

__all__ = [
    "MechanismSpecError",
    "ReceiptMass",
    "DirectionAudit",
    "MechanismAuditReport",
    "audit_mechanism",
    "aggregate_receipts",
]

# 可被精确转换为 Fraction 的输入类型：int / Fraction / 有理数字符串 / (分子, 分母)
RationalInput = Union[int, Fraction, str, tuple[int, int]]
# 路径分布：内部路径标识 -> 有理数概率
PathDistribution = Mapping[Hashable, RationalInput]
# 路径 -> 公开回执（回执必须可哈希，从而可以放进集合）
ReceiptMap = Mapping[Hashable, Hashable]


class MechanismSpecError(ValueError):
    """输入规格非法（概率不归一、回执映射缺项、参数非法等）。"""


@dataclass(frozen=True)
class ReceiptMass:
    """单个公开回执在某一方向比较中的两侧质量与单项超额。

    Attributes:
        receipt: 公开回执。
        mass_from: 该回执在方向起点数据集（from 侧）的聚合概率。
        mass_to: 该回执在方向终点数据集（to 侧）的聚合概率。
        per_receipt_excess: 单项超额 ``mass_from - m * mass_to``。
    """

    receipt: Hashable
    mass_from: Fraction
    mass_to: Fraction
    per_receipt_excess: Fraction


@dataclass(frozen=True)
class DirectionAudit:
    """一个方向上的验收结果。

    方向 ``("0", "1")`` 表示比较 data0 相对 data1 的超额
    ``P0(S) - m * P1(S)``；方向 ``("1", "0")`` 对称。使用自定义
    ``names`` 时方向元组相应替换为数据集名字。

    Attributes:
        direction: 二元组 ``(from_name, to_name)``，标明超额方向。
        max_excess: 所有公开事件（回执集合）中的最大超额概率，恒为非负
            （空事件给出 0，故最大值不可能小于 0）。
        attaining_receipts: 达到 ``max_excess`` 的规范回执集合，即所有单项
            超额严格为正的回执。空集合本身始终是超额 0 的达标事件。
        tied_zero_receipts: 单项超额恰为 0 的回执；它们可任意加入达标事件
            而不改变超额值，故不放入规范的 attaining_receipts。
        receipt_masses: 比较中出现过的每个回执两侧的聚合概率与单项超额。
        allowed_delta: 本方向允许的概率差（两个方向使用同一个 delta）。
    """

    direction: tuple[str, str]
    max_excess: Fraction
    attaining_receipts: frozenset[Hashable]
    tied_zero_receipts: frozenset[Hashable]
    receipt_masses: tuple[ReceiptMass, ...]
    allowed_delta: Fraction

    @property
    def accepted(self) -> bool:
        """最大超额概率不超过允许概率差即验收通过。"""
        return self.max_excess <= self.allowed_delta

    def event_excess(self, event: Collection[Hashable]) -> Fraction:
        """计算给定公开事件（回执的可迭代集合）在本方向上的超额概率。

        未知回执按两侧质量均为 0 处理（它们不属于本机制的输出空间）。
        """
        lookup = {rm.receipt: rm.per_receipt_excess for rm in self.receipt_masses}
        return sum((lookup[r] for r in event if r in lookup), Fraction(0))


@dataclass(frozen=True)
class MechanismAuditReport:
    """两个方向的完整验收报告。"""

    multiplier: Fraction
    allowed_delta: Fraction
    forward: DirectionAudit
    backward: DirectionAudit

    @property
    def accepted(self) -> bool:
        """两个方向同时满足阈值才整体验收通过。"""
        return self.forward.accepted and self.backward.accepted

    def direction(self, from_name: str, to_name: str) -> DirectionAudit:
        """按方向名取结果，名字在构造时由调用方指定（默认 "0"/"1"）。"""
        target = (str(from_name), str(to_name))
        if self.forward.direction == target:
            return self.forward
        if self.backward.direction == target:
            return self.backward
        raise KeyError(f"unknown direction {target!r}")


def _coerce_fraction(value: RationalInput, what: str) -> Fraction:
    """把允许的有理数输入精确转换为 Fraction，拒绝 float 等不精确类型。"""
    if isinstance(value, bool):
        # bool 是 int 的子类，但把 True/False 当概率属于可疑输入，明确拒绝。
        raise MechanismSpecError(f"{what} 不能是布尔值: {value!r}")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, tuple) and len(value) == 2:
        numerator, denominator = value
        if isinstance(numerator, bool) or isinstance(denominator, bool):
            raise MechanismSpecError(f"{what} 的分子/分母不能是布尔值")
        if not isinstance(numerator, int) or not isinstance(denominator, int):
            raise MechanismSpecError(
                f"{what} 的 (分子, 分母) 必须都是整数，得到 {value!r}"
            )
        if denominator == 0:
            raise MechanismSpecError(f"{what} 的分母不能为 0")
        return Fraction(numerator, denominator)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise MechanismSpecError(f"{what} 不能是空字符串")
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise MechanismSpecError(f"{what} 不是合法有理数: {value!r}") from exc
    raise MechanismSpecError(
        f"{what} 必须是 int / Fraction / 有理数字符串 / (分子, 分母)，"
        f"拒绝不精确的 float，得到 {type(value).__name__}: {value!r}"
    )


def _normalize_distribution(
    distribution: PathDistribution, side: str
) -> dict[Hashable, Fraction]:
    """校验并归一化一侧的内部路径概率分布。

    概率必须非负，且全体之和恰为 1；零概率路径允许保留（它们不贡献质量）。
    """
    if not isinstance(distribution, Mapping):
        raise MechanismSpecError(
            f"{side} 侧的路径分布必须是映射（路径 -> 概率），"
            f"得到 {type(distribution).__name__}"
        )
    normalized: dict[Hashable, Fraction] = {}
    total = Fraction(0)
    for path, raw_prob in distribution.items():
        prob = _coerce_fraction(raw_prob, f"{side} 侧路径 {path!r} 的概率")
        if prob < 0:
            raise MechanismSpecError(
                f"{side} 侧路径 {path!r} 的概率不能为负: {prob}"
            )
        normalized[path] = prob
        total += prob
    if total != 1:
        raise MechanismSpecError(
            f"{side} 侧路径概率之和必须恰为 1，实际为 {total} "
            f"({total.numerator}/{total.denominator})"
        )
    return normalized


def _check_receipt_map(
    receipt_map: ReceiptMap,
    dist0: Mapping[Hashable, Fraction],
    dist1: Mapping[Hashable, Fraction],
) -> None:
    """校验回执映射：两个分布中的每条路径都必须恰好映射到一个可哈希回执。"""
    if not isinstance(receipt_map, Mapping):
        raise MechanismSpecError(
            f"回执映射必须是映射（路径 -> 回执），"
            f"得到 {type(receipt_map).__name__}"
        )
    known = set(dist0) | set(dist1)
    missing = [repr(p) for p in known if p not in receipt_map]
    if missing:
        raise MechanismSpecError(
            "以下内部路径缺少公开回执映射: " + ", ".join(sorted(missing))
        )
    extra = [repr(p) for p in receipt_map if p not in known]
    if extra:
        raise MechanismSpecError(
            "回执映射包含两侧分布中都不存在的路径: " + ", ".join(sorted(extra))
        )
    for path in known:
        try:
            hash(receipt_map[path])
        except TypeError as exc:
            raise MechanismSpecError(
                f"路径 {path!r} 的回执不可哈希，无法作为公开事件元素: "
                f"{receipt_map[path]!r}"
            ) from exc


def aggregate_receipts(
    distribution: PathDistribution, receipt_map: ReceiptMap
) -> dict[Hashable, Fraction]:
    """把一侧的路径分布按公开回执聚合：同一回执的多条路径概率相加。

    零概率路径不贡献质量；若某回执只由零概率路径支撑，则不会出现在结果中。
    本函数只校验分布自身与回执可哈希性；路径是否在映射中齐全，由
    :func:`audit_mechanism` 在掌握两侧完整路径集合时统一校验。
    """
    normalized = _normalize_distribution(distribution, "aggregate")
    masses: dict[Hashable, Fraction] = {}
    for path, prob in normalized.items():
        if prob == 0:
            continue
        if path not in receipt_map:
            raise MechanismSpecError(
                f"内部路径 {path!r} 缺少公开回执映射"
            )
        receipt = receipt_map[path]
        try:
            hash(receipt)
        except TypeError as exc:
            raise MechanismSpecError(
                f"路径 {path!r} 的回执不可哈希，无法作为公开事件元素: "
                f"{receipt!r}"
            ) from exc
        masses[receipt] = masses.get(receipt, Fraction(0)) + prob
    return masses


def _audit_direction(
    direction: tuple[str, str],
    masses_from: Mapping[Hashable, Fraction],
    masses_to: Mapping[Hashable, Fraction],
    multiplier: Fraction,
    allowed_delta: Fraction,
) -> DirectionAudit:
    """计算单一方向上每个回执的单项超额与最大超额事件。

    对方向 (A -> B)，回执 r 的单项超额为 ``P_A(r) - m * P_B(r)``。
    由于事件超额对回执可加，取所有单项超额为正的回执即得到最大超额事件
    （单项为 0 的回执任选，不改变最大值）。
    """
    all_receipts = set(masses_from) | set(masses_to)
    attaining: set[Hashable] = set()
    tied_zero: set[Hashable] = set()
    receipt_masses: list[ReceiptMass] = []
    max_excess = Fraction(0)

    # 排序仅为让报告内容确定、可读；回执可能是不可互相比较的异构类型
    # （如 int 与 str 混用），故按 (类型名, repr) 排序，集合语义与顺序无关。
    ordered = sorted(all_receipts, key=lambda r: (type(r).__name__, repr(r)))
    for receipt in ordered:
        p_from = masses_from.get(receipt, Fraction(0))
        p_to = masses_to.get(receipt, Fraction(0))
        per_receipt = p_from - multiplier * p_to
        receipt_masses.append(
            ReceiptMass(
                receipt=receipt,
                mass_from=p_from,
                mass_to=p_to,
                per_receipt_excess=per_receipt,
            )
        )
        if per_receipt > 0:
            attaining.add(receipt)
            max_excess += per_receipt
        elif per_receipt == 0:
            tied_zero.add(receipt)

    return DirectionAudit(
        direction=direction,
        max_excess=max_excess,
        attaining_receipts=frozenset(attaining),
        tied_zero_receipts=frozenset(tied_zero),
        receipt_masses=tuple(receipt_masses),
        allowed_delta=allowed_delta,
    )


def audit_mechanism(
    dist0: PathDistribution,
    dist1: PathDistribution,
    receipt_map: ReceiptMap,
    multiplier: RationalInput,
    allowed_delta: RationalInput = 0,
    names: tuple[str, str] = ("0", "1"),
) -> MechanismAuditReport:
    """离散机制验收主入口。

    Args:
        dist0: 相邻数据集 data0 下内部路径的有理数概率分布。
        dist1: 相邻数据集 data1 下内部路径的有理数概率分布。
        receipt_map: 内部路径 -> 客户端可见公开回执的映射，须覆盖两个分布
            中的全部路径。多条路径可映射到同一回执（客户端无法区分）。
        multiplier: 放大倍数 m（正数）。验收比较 ``P_from(S) - m*P_to(S)``。
        allowed_delta: 允许的概率差 delta（非负，默认 0 即纯乘法口径）。
        names: 两个数据集在报告中的名字，默认 ``("0", "1")``。

    Returns:
        MechanismAuditReport，含两个方向各自的最大超额、达标回执集合与
        逐回执两侧质量；``report.accepted`` 给出整体验收结论。

    Raises:
        MechanismSpecError: 概率不归一/为负、映射缺项或多出未知路径、
            m 非正、delta 为负、回执不可哈希，或输入使用了 float。
    """
    if (
        not isinstance(names, tuple)
        or len(names) != 2
        or not all(isinstance(n, str) and n for n in names)
    ):
        raise MechanismSpecError(
            f"names 必须是两个非空字符串组成的元组: {names!r}"
        )
    if names[0] == names[1]:
        raise MechanismSpecError(f"两个数据集名字不能相同: {names!r}")

    m = _coerce_fraction(multiplier, "放大倍数 multiplier")
    if m <= 0:
        raise MechanismSpecError(f"放大倍数 multiplier 必须为正数，得到 {m}")
    delta = _coerce_fraction(allowed_delta, "允许概率差 allowed_delta")
    if delta < 0:
        raise MechanismSpecError(
            f"允许概率差 allowed_delta 不能为负，得到 {delta}"
        )

    name0, name1 = names
    normalized0 = _normalize_distribution(dist0, f"data{name0}")
    normalized1 = _normalize_distribution(dist1, f"data{name1}")
    _check_receipt_map(receipt_map, normalized0, normalized1)

    masses0 = aggregate_receipts(normalized0, receipt_map)
    masses1 = aggregate_receipts(normalized1, receipt_map)

    forward = _audit_direction((name0, name1), masses0, masses1, m, delta)
    backward = _audit_direction((name1, name0), masses1, masses0, m, delta)
    return MechanismAuditReport(
        multiplier=m,
        allowed_delta=delta,
        forward=forward,
        backward=backward,
    )
