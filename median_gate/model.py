"""中位数准入库（Median Gate）。

数据室只公布排序位置上的值（子群中位数；偶数人数取较低中位数）。
本库在“有限值域 + 公开组成员关系 + 已答复问题 + 候选新答复”的条件下：

1. 判定候选答复是否与已有答复自洽（存在满足全部中位数约束的赋值）；
2. 逐人计算发布前 / 发布后仍可能的取值集合；
3. 若候选答复会把某个“原本有歧义（发布前可能值不止一个）的受保护者”
   锁定为单一值，则拒绝该答复并保持既有状态；
4. 拒绝时给出发布前的可行赋值证据（规范顺序的前两个，以及针对被锁定
   受保护者的一对见证赋值）。

仅使用本地合成输入，不涉及任何网络或真实系统。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "MedianGateError",
    "Domain",
    "MedianQuery",
    "coerce_domain",
    "coerce_query",
    "normalize_groups",
    "normalize_persons",
    "lower_median_index",
]


class MedianGateError(ValueError):
    """输入结构违反题面契约（未知子群 / 未知人员 / 空值域等）。

    候选答复“语义上不自洽”不属于此类，而是返回
    :class:`median_gate.gate.Decision` 且状态为 ``inconsistent``。
    """


def lower_median_index(size: int) -> int:
    """偶数人数取较低中位数时，排序后 0-based 的位次 k = (n-1)//2。

    n=2 -> 0（两个数中较小者）；n=3 -> 1；n=4 -> 1（两个中间值中较低者）；
    n=5 -> 2。
    """
    if not isinstance(size, int) or size < 1:
        raise MedianGateError(f"子群人数必须为正整数，得到 {size!r}")
    return (size - 1) // 2


@dataclass(frozen=True)
class Domain:
    """有限有序值域。

    ``values`` 必须按从低到高的顺序给出（例如 ``[0, 1, 2, 3]`` 或
    ``["low", "mid", "high"]``）。内部一律用位次（rank，0..D-1）参与
    约束求解，因此不要求值域元素之间可比较大小，只要求可哈希且互不相同。
    """

    values: tuple[Any, ...]
    rank_of_value: dict[Any, int]

    def __init__(self, values: Sequence[Any]):
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise MedianGateError("值域必须是有序序列（list/tuple/range）")
        vals = tuple(values)
        if len(vals) == 0:
            raise MedianGateError("有限值域不能为空")
        rank_map: dict[Any, int] = {}
        for i, value in enumerate(vals):
            try:
                hash(value)
            except TypeError as exc:  # pragma: no cover - 防御性分支
                raise MedianGateError(f"值域元素必须可哈希：{value!r}") from exc
            if value in rank_map:
                raise MedianGateError(f"值域中存在重复值：{value!r}")
            rank_map[value] = i
        object.__setattr__(self, "values", vals)
        object.__setattr__(self, "rank_of_value", rank_map)

    @property
    def size(self) -> int:
        return len(self.values)

    @property
    def full_mask(self) -> int:
        return (1 << len(self.values)) - 1

    def rank(self, value: Any) -> int:
        try:
            return self.rank_of_value[value]
        except KeyError:
            raise MedianGateError(f"值 {value!r} 不在有限值域 {self.values!r} 中") from None

    def value(self, rank: int) -> Any:
        return self.values[rank]

    def values_of_ranks(self, ranks: frozenset[int] | set[int] | tuple[int, ...]) -> tuple[Any, ...]:
        return tuple(self.values[r] for r in sorted(ranks))


@dataclass(frozen=True)
class MedianQuery:
    """一个已答复 / 待准入的中位数问题：询问子群 ``group`` 的中位数答复 ``value``。"""

    group: Any
    value: Any

    @classmethod
    def parse(cls, obj: Any) -> "MedianQuery":
        if isinstance(obj, MedianQuery):
            return obj
        if isinstance(obj, Mapping):
            if "group" not in obj or "value" not in obj:
                raise MedianGateError("查询映射必须包含 'group' 与 'value' 键")
            return cls(group=obj["group"], value=obj["value"])
        if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)) and len(obj) == 2:
            return cls(group=obj[0], value=obj[1])
        raise MedianGateError(
            "查询必须是 MedianQuery、(group, value) 二元组或 {'group':..,'value':..} 映射"
        )


def coerce_domain(domain: Domain | Sequence[Any]) -> Domain:
    if isinstance(domain, Domain):
        return domain
    return Domain(domain)


def coerce_query(obj: Any) -> MedianQuery:
    return MedianQuery.parse(obj)


def normalize_persons(persons: Sequence[Any]) -> tuple[Any, ...]:
    if isinstance(persons, (str, bytes)) or not isinstance(persons, Sequence):
        raise MedianGateError("人员集合必须是序列（list/tuple）")
    people = tuple(persons)
    if len(people) == 0:
        raise MedianGateError("人员集合不能为空")
    if len(set(people)) != len(people):
        raise MedianGateError("人员 ID 存在重复")
    return people


def normalize_groups(
    groups: Mapping[Any, Sequence[Any]], persons: Sequence[Any]
) -> dict[Any, tuple[Any, ...]]:
    """把公开组成员关系规范化为 ``{group_id: (person_id, ...)}``。

    成员关系按集合处理：重复出现的成员去重并保留首次出现顺序；
    不允许空组（空组没有中位数）；所有成员必须属于人员全集。
    """
    if not isinstance(groups, Mapping):
        raise MedianGateError("组成员关系必须是 {group_id: [person_id, ...]} 映射")
    person_set = set(persons)
    normalized: dict[Any, tuple[Any, ...]] = {}
    for gid, members in groups.items():
        if isinstance(members, (str, bytes)) or not isinstance(members, Sequence):
            raise MedianGateError(f"子群 {gid!r} 的成员必须是人员 ID 序列")
        seen: set[Any] = set()
        unique: list[Any] = []
        for p in members:
            if p not in person_set:
                raise MedianGateError(f"子群 {gid!r} 包含未知人员 {p!r}")
            if p not in seen:
                seen.add(p)
                unique.append(p)
        if not unique:
            raise MedianGateError(f"子群 {gid!r} 为空，空组没有中位数")
        normalized[gid] = tuple(unique)
    if not normalized:
        raise MedianGateError("至少需要公开一个子群")
    return normalized


def normalize_protected(
    protected: Sequence[Any] | None, persons: Sequence[Any]
) -> tuple[Any, ...]:
    people = tuple(persons)
    if protected is None:
        return people
    if isinstance(protected, (str, bytes)) or not isinstance(protected, Sequence):
        raise MedianGateError("受保护者集合必须是人员 ID 序列，或 None（表示全体人员）")
    person_set = set(people)
    result: list[Any] = []
    seen: set[Any] = set()
    for p in protected:
        if p not in person_set:
            raise MedianGateError(f"受保护者 {p!r} 不在人员集合中")
        if p not in seen:
            seen.add(p)
            result.append(p)
    return tuple(result)
