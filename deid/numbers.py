"""号码结构校验与合法候选枚举。

候选号码的结构为：号段前缀（固定）+ 保留位（固定）+ 自由位（枚举）
+ 校验位（由两组带权规则按依赖顺序计算）。所有枚举均为惰性生成，并
通过 :class:`CandidateSpaceOverflow` 限制组合规模。
"""

from __future__ import annotations

from itertools import product
from typing import Iterator

from .models import ChecksumRule, NumberPlan, Segment


class CandidateSpaceOverflow(RuntimeError):
    """自由位组合数超过调用方允许的上限。"""

    def __init__(self, segment_code: str, combinations: int, cap: int) -> None:
        super().__init__(
            f"号段 {segment_code!r} 的候选组合数 {combinations} 超过上限 {cap}；"
            "请收窄号段/保留位或调大 candidate_cap"
        )
        self.segment_code = segment_code
        self.combinations = combinations
        self.cap = cap


def _char_value(rule: ChecksumRule, ch: str) -> int:
    try:
        return rule.alphabet.index(ch)
    except ValueError as exc:
        raise ValueError(
            f"字符 {ch!r} 不在校验规则 {rule.name!r} 的字符表 {rule.alphabet!r} 中"
        ) from exc


def compute_check_digit(rule: ChecksumRule, chars: list[str]) -> str:
    """按规则计算单个校验位（要求被引用位置已填好）。"""
    total = 0
    for weight, pos in zip(rule.weights, rule.positions):
        total += weight * _char_value(rule, chars[pos])
    return rule.alphabet[total % rule.modulus]


def is_structurally_valid(number: str, plan: NumberPlan) -> bool:
    """判断号码是否满足长度、号段前缀、保留位与两组校验规则。"""
    if len(number) != plan.length or not number.isalnum():
        return False
    segment = plan.segment_of(number)
    if segment is None:
        return False
    chars = list(number)
    for pos, digit in plan.reserved_map.items():
        if chars[pos] != digit:
            return False
    for rule in plan.rule_order:
        expected = compute_check_digit(rule, chars)
        if chars[rule.check_position] != expected:
            return False
    return True


def _free_positions(plan: NumberPlan, segment: Segment) -> list[int]:
    fixed = set(range(len(segment.prefix)))
    fixed.update(plan.reserved_map.keys())
    fixed.update(plan.check_positions)
    return [p for p in range(plan.length) if p not in fixed]


def candidates_for_segment(
    plan: NumberPlan, segment: Segment, cap: int
) -> Iterator[str]:
    """惰性枚举单个号段下全部结构合法的号码（已含前缀/保留位/校验位）。"""
    free = _free_positions(plan, segment)
    combinations = 10 ** len(free)
    if combinations > cap:
        raise CandidateSpaceOverflow(segment.code, combinations, cap)

    reserved = plan.reserved_map
    rules = plan.rule_order
    for values in product("0123456789", repeat=len(free)):
        chars = [""] * plan.length
        for i, ch in enumerate(segment.prefix):
            chars[i] = ch
        for pos, digit in reserved.items():
            chars[pos] = digit
        for pos, ch in zip(free, values):
            chars[pos] = ch
        for rule in rules:  # 拓扑序：被依赖的校验位先写出
            chars[rule.check_position] = compute_check_digit(rule, chars)
        yield "".join(chars)


def build_candidate_pool(
    plan: NumberPlan,
    segments: tuple[Segment, ...],
    blocked: frozenset[str],
    cap: int,
) -> list[str]:
    """汇总多个号段的合法候选，剔除被阻塞号码并按字典序去重排序。"""
    pool: set[str] = set()
    for segment in segments:
        for number in candidates_for_segment(plan, segment, cap):
            if number not in blocked:
                pool.add(number)
    return sorted(pool)
