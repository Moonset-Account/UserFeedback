"""嵌套审批条件（任一 / 全部 / 至少 k 方到场）。

条件可以是 Python 对象（:class:`Party` / :class:`AnyOf` /
:class:`AllOf` / :class:`Threshold`），也可以是 JSON 友好的 dict / 字符串：

* 参与方叶子：``"alice"`` 或 ``{"op": "party", "party": "alice"}``
* 任一（OR）：``{"op": "any", "children": [...]}``
* 全部（AND）：``{"op": "all", "children": [...]}``
* 至少 k 方到场：``{"op": "threshold", "k": 2, "children": [...]}``
  也可用 ``{"op": "threshold", "k": 2, "parties": ["a", "b", "c"]}``
* 裸列表等价于 ``all``；dict 也支持中文操作名 ``"任一" / "全部" / "至少"``
  以及简写键 ``{"any": [...]}``、``{"all": [...]}``、
  ``{"threshold": 2, "children": [...]}``。

阈值节点按“有多少个子条件成立”计数；当子节点都是参与方叶子时，
它就严格表示“列明的参与方中至少 k 人在场”。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, FrozenSet, Iterable, List, Optional, Sequence, Tuple, Union

__all__ = [
    "Cond",
    "Party",
    "AnyOf",
    "AllOf",
    "Threshold",
    "Condition",
    "parse_condition",
    "evaluate_condition",
    "condition_party_names",
    "condition_to_dict",
    "describe_condition",
]


@dataclass(frozen=True)
class Cond:
    """条件节点基类（仅用于类型标注与 isinstance 区分）。"""


@dataclass(frozen=True)
class Party(Cond):
    """参与方叶子。"""

    name: str


@dataclass(frozen=True)
class AnyOf(Cond):
    """任一子条件成立即可（OR）。"""

    children: Tuple["Condition", ...]


@dataclass(frozen=True)
class AllOf(Cond):
    """全部子条件都成立（AND）；空列表恒为真。"""

    children: Tuple["Condition", ...]


@dataclass(frozen=True)
class Threshold(Cond):
    """至少 ``k`` 个子条件成立；叶子均为参与方时即“至少 k 方到场”。"""

    k: int
    children: Tuple["Condition", ...]


Condition = Union[Party, AnyOf, AllOf, Threshold]

_OP_ALIASES = {
    "party": "party",
    "leaf": "party",
    "participant": "party",
    "任一": "any",
    "任意": "any",
    "或": "any",
    "any": "any",
    "or": "any",
    "any_of": "any",
    "all": "all",
    "and": "all",
    "all_of": "all",
    "全部": "all",
    "所有": "all",
    "与": "all",
    "threshold": "threshold",
    "at_least": "threshold",
    "at-least": "threshold",
    "quorum": "threshold",
    "k_of": "threshold",
    "至少": "threshold",
    "门限": "threshold",
}

_CHILD_KEYS = ("children", "items", "conditions", "of")
_PARTY_KEYS = ("parties", "members", "participants", "names")
_K_KEYS = ("k", "threshold", "quorum", "count", "at_least")


def _clean_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(f"参与方名称必须是字符串，收到 {type(value).__name__}: {value!r}")
    name = value.strip()
    if not name:
        raise ValueError("参与方名称不能为空字符串")
    return name


def _as_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} 必须是整数，收到 {value!r}")
    return value


def parse_condition(spec: Any) -> Condition:
    """把 JSON 友好的条件描述解析为条件树；已经是节点对象时原样返回。"""
    if isinstance(spec, Cond):
        return spec
    if isinstance(spec, str):
        return Party(_clean_name(spec))
    if isinstance(spec, (list, tuple)):
        return AllOf(tuple(parse_condition(item) for item in spec))
    if not isinstance(spec, dict):
        raise ValueError(
            f"审批条件必须是字符串、列表或 dict，收到 {type(spec).__name__}"
        )

    op_raw: Any = None
    shortcut_key: Optional[str] = None
    for key in ("op", "type", "kind", "operator"):
        if key in spec:
            op_raw = spec[key]
            break
    if op_raw is None:
        for key in ("any", "all", "threshold", "at_least", "任一", "全部", "至少"):
            if key in spec:
                op_raw = key
                shortcut_key = key
                break
    if op_raw is None:
        if "party" in spec or "name" in spec:
            return Party(_clean_name(spec.get("party", spec.get("name"))))
        raise ValueError(f"无法识别的审批条件 dict（缺少 op）: {spec!r}")

    op_key = str(op_raw).strip()
    canonical = _OP_ALIASES.get(op_key) or _OP_ALIASES.get(op_key.lower())
    if canonical is None:
        raise ValueError(f"未知的审批操作 {op_raw!r}；支持 any/all/threshold 及中文别名")

    if canonical == "party":
        return Party(_clean_name(spec.get("party", spec.get("name", op_raw))))

    if canonical == "threshold":
        k_value = None
        for key in _K_KEYS:
            if key in spec:
                k_value = spec[key]
                break
        # 简写 {"至少": 2, "parties": [...]} / {"threshold": 2, ...}：
        # 操作别名键自身的整数值就是 k
        if k_value is None and shortcut_key is not None:
            candidate = spec.get(shortcut_key)
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                k_value = candidate
        if k_value is None:
            raise ValueError("threshold 条件必须提供整数 k（至少几方）")
        k = _as_int(k_value, "threshold.k")
        if k < 0:
            raise ValueError(f"threshold.k 不能为负数，收到 {k}")
        child_specs = _extract_child_specs(spec)
        children = tuple(parse_condition(item) for item in child_specs)
        return Threshold(k=k, children=children)

    child_specs = _extract_child_specs(spec)
    children = tuple(parse_condition(item) for item in child_specs)
    if canonical == "any":
        return AnyOf(children)
    return AllOf(children)


def _extract_child_specs(spec: dict) -> List[Any]:
    for key in _CHILD_KEYS:
        if key in spec:
            value = spec[key]
            if isinstance(value, (list, tuple)):
                return list(value)
            raise ValueError(f"条件字段 {key!r} 必须是列表")
    for key in _PARTY_KEYS:
        if key in spec:
            value = spec[key]
            if isinstance(value, (list, tuple)):
                return list(value)
            raise ValueError(f"条件字段 {key!r} 必须是列表")
    # 简写形式：任何操作别名键直接挂子节点列表，例如
    # {"任一": ["甲", {"全部": ["乙", "丙"]}]}、{"any": [...]}、{"threshold": [...]}
    for key, value in spec.items():
        canonical = _OP_ALIASES.get(str(key).strip())
        if canonical in ("any", "all", "threshold") and isinstance(value, (list, tuple)):
            return list(value)
    raise ValueError(f"条件节点缺少 children/parties 列表: {spec!r}")


def evaluate_condition(condition: Condition, present: Iterable[str]) -> bool:
    """判断条件在给定到场参与方集合下是否成立。"""
    if isinstance(present, frozenset):
        present_set = present
    else:
        present_set = frozenset(present)
    return _evaluate(condition, present_set)


def _evaluate(node: Condition, present: FrozenSet[str]) -> bool:
    if isinstance(node, Party):
        return node.name in present
    if isinstance(node, AnyOf):
        return any(_evaluate(child, present) for child in node.children)
    if isinstance(node, AllOf):
        return all(_evaluate(child, present) for child in node.children)
    if isinstance(node, Threshold):
        satisfied = sum(1 for child in node.children if _evaluate(child, present))
        return satisfied >= node.k
    raise TypeError(f"未知条件节点: {type(node)!r}")


def condition_party_names(condition: Condition) -> Tuple[str, ...]:
    """按出现顺序返回条件树中引用的全部参与方名称（去重）。"""
    seen = set()
    result: List[str] = []

    def walk(node: Cond) -> None:
        if isinstance(node, Party):
            if node.name not in seen:
                seen.add(node.name)
                result.append(node.name)
        elif isinstance(node, (AnyOf, AllOf, Threshold)):
            for child in node.children:
                walk(child)

    walk(condition)
    return tuple(result)


def condition_to_dict(condition: Condition) -> dict:
    """把条件树转回 JSON 友好的 dict。"""
    if isinstance(condition, Party):
        return {"op": "party", "party": condition.name}
    if isinstance(condition, AnyOf):
        return {"op": "any", "children": [condition_to_dict(c) for c in condition.children]}
    if isinstance(condition, AllOf):
        return {"op": "all", "children": [condition_to_dict(c) for c in condition.children]}
    if isinstance(condition, Threshold):
        return {
            "op": "threshold",
            "k": condition.k,
            "children": [condition_to_dict(c) for c in condition.children],
        }
    raise TypeError(f"未知条件节点: {type(condition)!r}")


def describe_condition(condition: Condition) -> str:
    """生成给保管员看的中文条件表达式。"""
    if isinstance(condition, Party):
        return condition.name
    if isinstance(condition, AnyOf):
        return "任一(" + "、".join(describe_condition(c) for c in condition.children) + ")"
    if isinstance(condition, AllOf):
        return "全部(" + "、".join(describe_condition(c) for c in condition.children) + ")"
    if isinstance(condition, Threshold):
        return (
            f"至少{condition.k}方("
            + "、".join(describe_condition(c) for c in condition.children)
            + ")"
        )
    raise TypeError(f"未知条件节点: {type(condition)!r}")
