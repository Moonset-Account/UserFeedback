"""可短路的订阅表达式辅助工具。

本模块把"订阅表达式 -> 事件收件组"这一步显式建模为**带短路的谓词**：
谓词是普通 Python 可调用对象，在其内部按顺序读取事件属性，配合
:func:`short_circuit` / :func:`all_of` / :func:`any_of` 等组合子，
属性只会在真正需要时被求值一次。核心决策树模块负责的是给定收件组
标签之后的最优取值顺序，本模块负责从订阅得到这些标签，并让短路
语义可被测试直接观测。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

Predicate = Callable[[Mapping[str, Any]], bool]


@dataclass
class AccessRecorder:
    """记录事件属性被读取的顺序与次数，用于验证短路与复用。"""

    event: Mapping[str, Any]
    reads: list[str]

    def __getitem__(self, key: str) -> Any:
        self.reads.append(key)
        return self.event[key]

    def get(self, key: str, default: Any = None) -> Any:
        self.reads.append(key)
        return self.event.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self.event


def attribute_equals(attribute: str, expected: Any) -> Predicate:
    """谓词：``event[attribute] == expected``。"""

    def predicate(event: Mapping[str, Any]) -> bool:
        return event[attribute] == expected

    predicate.__name__ = f"{attribute}=={expected!r}"
    return predicate


def attribute_in(attribute: str, allowed: Sequence[Any]) -> Predicate:
    """谓词：``event[attribute] in allowed``。"""

    allowed_tuple = tuple(allowed)

    def predicate(event: Mapping[str, Any]) -> bool:
        return event[attribute] in allowed_tuple

    predicate.__name__ = f"{attribute} in {list(allowed_tuple)!r}"
    return predicate


def all_of(*predicates: Predicate) -> Predicate:
    """逻辑与，按顺序短路：任一谓词为假后不再读取后续属性。"""

    def predicate(event: Mapping[str, Any]) -> bool:
        for inner in predicates:
            if not inner(event):
                return False
        return True

    predicate.__name__ = " AND ".join(getattr(p, "__name__", repr(p)) for p in predicates)
    return predicate


def any_of(*predicates: Predicate) -> Predicate:
    """逻辑或，按顺序短路：任一谓词为真后不再读取后续属性。"""

    def predicate(event: Mapping[str, Any]) -> bool:
        for inner in predicates:
            if inner(event):
                return True
        return False

    predicate.__name__ = " OR ".join(getattr(p, "__name__", repr(p)) for p in predicates)
    return predicate


def negate(predicate: Predicate) -> Predicate:
    """逻辑非。"""

    def negated(event: Mapping[str, Any]) -> bool:
        return not predicate(event)

    negated.__name__ = f"NOT {getattr(predicate, '__name__', repr(predicate))}"
    return negated


def labels_for_events(
    events: Sequence[Mapping[str, Any]],
    subscriptions: Mapping[Any, Predicate],
) -> list[frozenset[Any]]:
    """对每个可行事件求值全部订阅，返回收件组标签序列。

    :param events: 可行事件序列。
    :param subscriptions: 订阅 id 到短路谓词的映射，谓词为真表示该事件
        应投递给这个订阅。
    :returns: 与 ``events`` 等长的 ``frozenset`` 标签列表，空 frozenset
        表示没有任何订阅命中（仍是合法的确定收件组）。
    """
    labels: list[frozenset[Any]] = []
    for event in events:
        matched = {sub_id for sub_id, predicate in subscriptions.items() if predicate(event)}
        labels.append(frozenset(matched))
    return labels
