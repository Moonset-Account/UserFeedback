"""准入库的判定与状态管理。

公开主入口：

* :func:`evaluate` —— 纯函数：给定值域 / 人员 / 子群 / 已答复历史 / 候选答复 /
  受保护者，返回 :class:`Decision`（接受 / 隐私拒绝 / 候选不自洽）；
* :class:`DataRoom` —— 有状态数据室：``submit`` 一个候选答复，仅在
  ``accepted`` 时把它追加进已答复历史；拒绝与不自洽都保持原状态。

判定规则（严格按题面）：

* 先求“历史 + 候选”是否存在可行赋值；不存在 -> ``inconsistent``，单独说明；
* 否则逐人求发布前 / 发布后可能值集合；
* 对每个受保护者，若发布前可能值多于一个（原本有歧义）而发布后只剩一个
  （被锁定为单一值）-> ``rejected_privacy``，状态不变，并附发布前可行赋值证据；
* 其余情况 -> ``accepted``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from .model import (
    Domain,
    MedianGateError,
    MedianQuery,
    coerce_domain,
    coerce_query,
    normalize_groups,
    normalize_persons,
    normalize_protected,
)
from .solver import (
    CardConstraint,
    assignments_to_values,
    find_assignments,
    initial_domains,
    median_constraints,
    possible_ranks,
)

__all__ = [
    "Status",
    "LockInfo",
    "Decision",
    "evaluate",
    "possible_sets",
    "DataRoom",
    "AdmissionGate",
    "admit",
]


class Status(str, Enum):
    """候选答复的准入结论。"""

    ACCEPTED = "accepted"
    """通过：不会锁定任何原本有歧义的受保护者，答复可发布并记入历史。"""

    REJECTED_PRIVACY = "rejected_privacy"
    """隐私拒绝：新答复会把原本有歧义的受保护者锁定为单一值；状态保持不变。"""

    INCONSISTENT = "inconsistent"
    """候选答复本身不自洽：与已有答复合在一起不存在可行赋值；单独说明。"""


@dataclass(frozen=True)
class LockInfo:
    """单个被候选答复锁定的受保护者的证据。"""

    person: Any
    before_values: tuple[Any, ...]
    """发布前该受保护者仍可能取到的全部值（长度 > 1）。"""

    after_value: Any
    """假设发布候选后，该受保护者被锁定到的唯一值。"""

    witness_assignments: tuple[dict[Any, Any], ...]
    """两条发布前可行赋值，分别令该受保护者取 ``before_values`` 中两个不同值
    （取最小 / 最大可能值各一条），用于展示被消除的歧义。"""


@dataclass(frozen=True)
class Decision:
    """一次候选答复评估的完整结果。"""

    status: Status
    candidate: MedianQuery
    history: tuple[MedianQuery, ...]
    """评估时所依据的发布前历史（不随评估改变）。"""

    before_possible: dict[Any, tuple[Any, ...]]
    """逐人：发布前（仅历史约束）仍可能的取值集合，按值域顺序。"""

    after_possible: dict[Any, tuple[Any, ...]] | None
    """逐人：假设发布候选后仍可能的取值集合；候选不自洽时为 ``None``。"""

    locked: tuple[LockInfo, ...] = field(default_factory=tuple)
    """触发隐私拒绝的受保护者及其证据（按受保护者给定顺序）。"""

    before_assignments: tuple[dict[Any, Any], ...] = field(default_factory=tuple)
    """发布前规范枚举顺序的前两个可行赋值（不足两个则按实际数量）。"""

    reason_code: str | None = None
    """机器可读原因码；接受时为 ``None``。"""

    message: str = ""
    """面向人的中文说明。"""

    @property
    def accepted(self) -> bool:
        return self.status is Status.ACCEPTED

    @property
    def rejected(self) -> bool:
        return self.status is Status.REJECTED_PRIVACY

    @property
    def inconsistent(self) -> bool:
        return self.status is Status.INCONSISTENT

    @property
    def locked_protected(self) -> tuple[Any, ...]:
        return tuple(info.person for info in self.locked)

    def to_dict(self) -> dict[str, Any]:
        """转换为 JSON 友好的普通字典（值均为合成数据中的可 JSON 化标量）。"""
        return {
            "status": self.status.value,
            "candidate": {"group": self.candidate.group, "value": self.candidate.value},
            "history": [
                {"group": q.group, "value": q.value} for q in self.history
            ],
            "reason_code": self.reason_code,
            "message": self.message,
            "before_possible": {
                str(p): list(vals) for p, vals in self.before_possible.items()
            },
            "after_possible": (
                None
                if self.after_possible is None
                else {str(p): list(vals) for p, vals in self.after_possible.items()}
            ),
            "locked": [
                {
                    "person": info.person,
                    "before_values": list(info.before_values),
                    "after_value": info.after_value,
                    "witness_assignments": list(info.witness_assignments),
                }
                for info in self.locked
            ],
            "before_assignments": list(self.before_assignments),
            "locked_protected": list(self.locked_protected),
        }


def _query_constraints(
    query: MedianQuery, groups: Mapping[Any, Sequence[Any]], domain: Domain
) -> list[CardConstraint]:
    if query.group not in groups:
        raise MedianGateError(f"问题引用了未公开的子群 {query.group!r}")
    rank = domain.rank(query.value)  # 答案不在值域会抛 MedianGateError
    return list(median_constraints(groups[query.group], rank, domain.size))


def _possible_map(
    persons: Sequence[Any],
    domain: Domain,
    constraints: Sequence[CardConstraint],
) -> dict[Any, tuple[Any, ...]]:
    base = initial_domains(persons, domain.size)
    result: dict[Any, tuple[Any, ...]] = {}
    for person in persons:
        ranks = possible_ranks(person, base, constraints)
        result[person] = domain.values_of_ranks(ranks)
    return result


def _value_assignment(
    rank_solution: Mapping[Any, int], domain: Domain, persons: Sequence[Any]
) -> dict[Any, Any]:
    return {p: domain.value(rank_solution[p]) for p in persons}


def possible_sets(
    domain: Domain | Sequence[Any],
    persons: Sequence[Any],
    groups: Mapping[Any, Sequence[Any]],
    history: Sequence[Any],
) -> dict[Any, tuple[Any, ...]]:
    """计算当前已答复历史下逐人仍可能的取值集合（公开 API）。"""
    dom = coerce_domain(domain)
    people = normalize_persons(persons)
    normalized_groups = normalize_groups(groups, people)
    queries = [coerce_query(q) for q in history]
    constraints: list[CardConstraint] = []
    for q in queries:
        constraints.extend(_query_constraints(q, normalized_groups, dom))
    return _possible_map(people, dom, constraints)


def evaluate(
    domain: Domain | Sequence[Any],
    persons: Sequence[Any],
    groups: Mapping[Any, Sequence[Any]],
    history: Sequence[Any],
    candidate: Any,
    protected: Sequence[Any] | None = None,
) -> Decision:
    """评估候选新答复是否准入库。

    参数含义见模块文档与 README。``history`` / ``candidate`` 的元素可以是
    :class:`MedianQuery`、``(group_id, value)`` 二元组或
    ``{"group": ..., "value": ...}`` 映射。

    结构契约错误（未知子群 / 人员、空组、历史答案越界等）抛
    :class:`MedianGateError`；候选与历史语义矛盾时返回
    :attr:`Decision.status` 为 ``inconsistent`` 的结果。
    """
    dom = coerce_domain(domain)
    people = normalize_persons(persons)
    normalized_groups = normalize_groups(groups, people)
    protected_people = normalize_protected(protected, people)

    history_queries = tuple(coerce_query(q) for q in history)
    candidate_query = coerce_query(candidate)

    # 历史是数据室已经发布的答复，其结构必须合法且彼此自洽。
    before_constraints: list[CardConstraint] = []
    for q in history_queries:
        before_constraints.extend(_query_constraints(q, normalized_groups, dom))

    base_domains = initial_domains(people, dom.size)
    before_canonical = find_assignments(
        base_domains, before_constraints, order=people, limit=2
    )
    if not before_canonical:
        raise MedianGateError(
            "已答复历史本身不存在可行赋值，数据室状态已被破坏；"
            "DataRoom 只会追加经评估 accepted 的答复"
        )

    before_possible = _possible_map(people, dom, before_constraints)
    before_assignments = assignments_to_values(
        before_canonical, dom.values, people
    )

    # 候选答案越出有限值域：候选自身不可能自洽，单独说明。
    if candidate_query.value not in dom.rank_of_value:
        return Decision(
            status=Status.INCONSISTENT,
            candidate=candidate_query,
            history=history_queries,
            before_possible=before_possible,
            after_possible=None,
            before_assignments=before_assignments,
            reason_code="candidate_value_out_of_domain",
            message=(
                f"候选答复值 {candidate_query.value!r} 不在有限值域 "
                f"{list(dom.values)!r} 内，候选答复本身不自洽；已保留发布前状态。"
            ),
        )

    after_constraints = list(before_constraints)
    after_constraints.extend(
        _query_constraints(candidate_query, normalized_groups, dom)
    )

    # 1) 自洽性：历史 + 候选是否存在任何可行赋值。
    after_feasible = find_assignments(
        base_domains, after_constraints, limit=1
    )
    if not after_feasible:
        return Decision(
            status=Status.INCONSISTENT,
            candidate=candidate_query,
            history=history_queries,
            before_possible=before_possible,
            after_possible=None,
            before_assignments=before_assignments,
            reason_code="candidate_contradicts_history",
            message=(
                f"候选答复：子群 {candidate_query.group!r} 的较低中位数为 "
                f"{candidate_query.value!r}；它与 {len(history_queries)} 条已答复"
                "问题的中位数约束合在一起不存在任何赋值，候选答复本身不自洽。"
                "已单独说明并保留之前的状态。"
            ),
        )

    # 2) 发布后逐人可能集。
    after_possible = _possible_map(people, dom, after_constraints)

    # 3) 受保护者锁定判定：原本歧义（>1 值）且发布后唯一。
    locked_infos: list[LockInfo] = []
    for person in protected_people:
        before_values = before_possible[person]
        after_values = after_possible[person]
        if len(before_values) > 1 and len(after_values) == 1:
            after_value = after_values[0]
            witnesses = _lock_witnesses(
                person, before_values, dom, before_constraints, people
            )
            locked_infos.append(
                LockInfo(
                    person=person,
                    before_values=before_values,
                    after_value=after_value,
                    witness_assignments=witnesses,
                )
            )

    if locked_infos:
        description = "；".join(
            f"受保护者 {info.person!r} 的可能值由 {list(info.before_values)!r} "
            f"被锁定为单一值 {info.after_value!r}"
            for info in locked_infos
        )
        return Decision(
            status=Status.REJECTED_PRIVACY,
            candidate=candidate_query,
            history=history_queries,
            before_possible=before_possible,
            after_possible=after_possible,
            locked=tuple(locked_infos),
            before_assignments=before_assignments,
            reason_code="protected_person_locked",
            message=(
                "拒绝发布候选答复：新答复会把原本有歧义的受保护者锁定为单一值"
                f"（{description}）。已保留之前的全部已答复状态；"
                "before_assignments 给出发布前规范顺序的前两个可行赋值，"
                "locked[*].witness_assignments 给出针对被锁定者的一对见证赋值。"
            ),
        )

    return Decision(
        status=Status.ACCEPTED,
        candidate=candidate_query,
        history=history_queries,
        before_possible=before_possible,
        after_possible=after_possible,
        before_assignments=before_assignments,
        reason_code=None,
        message=(
            "候选答复自洽，且不会把任何原本有歧义的受保护者锁定为单一值，"
            "准予发布并记入已答复历史。"
        ),
    )


def _lock_witnesses(
    person: Any,
    before_values: Sequence[Any],
    domain: Domain,
    before_constraints: Sequence[CardConstraint],
    persons: Sequence[Any],
) -> tuple[dict[Any, Any], ...]:
    """为被锁定者取两个发布前可行赋值，分别让其取最小与最大的发布前可能值。"""
    base = initial_domains(persons, domain.size)
    witnesses: list[dict[Any, Any]] = []
    chosen = (before_values[0], before_values[-1])
    seen_worlds: set[frozenset] = set()
    for value in chosen:
        rank = domain.rank(value)
        narrowed = dict(base)
        narrowed[person] = 1 << rank
        solutions = find_assignments(narrowed, before_constraints, limit=1)
        if solutions:
            world = _value_assignment(solutions[0], domain, persons)
            key = frozenset(world.items())
            if key not in seen_worlds:
                seen_worlds.add(key)
                witnesses.append(world)
    # 极端情况下最小==最大不会发生（调用方保证 before_values 长度>1）；
    # 若两条探测恰好返回同一世界（不可能：同一人取值不同），去重后仍至少两条。
    return tuple(witnesses)


class DataRoom:
    """有状态数据室：维护已发布的中位数答复历史。

    用法::

        room = DataRoom(domain=[0,1,2], persons=["a","b"],
                        groups={"g": ("a","b")}, protected=["a"])
        decision = room.submit("g", 1)
        if decision.accepted:
            ...  # room.history 已包含该答复
    """

    def __init__(
        self,
        domain: Domain | Sequence[Any],
        persons: Sequence[Any],
        groups: Mapping[Any, Sequence[Any]],
        protected: Sequence[Any] | None = None,
        history: Sequence[Any] = (),
    ):
        self._domain = coerce_domain(domain)
        self._persons = normalize_persons(persons)
        self._groups = normalize_groups(groups, self._persons)
        self._protected = normalize_protected(protected, self._persons)
        self._history: tuple[MedianQuery, ...] = tuple(coerce_query(q) for q in history)

        # 初始历史必须自洽（与 evaluate 的前置契约一致）。
        constraints: list[CardConstraint] = []
        for q in self._history:
            constraints.extend(_query_constraints(q, self._groups, self._domain))
        if not find_assignments(
            initial_domains(self._persons, self._domain.size), constraints, limit=1
        ):
            raise MedianGateError("初始已答复历史不存在可行赋值")

    @property
    def domain(self) -> Domain:
        return self._domain

    @property
    def persons(self) -> tuple[Any, ...]:
        return self._persons

    @property
    def groups(self) -> Mapping[Any, tuple[Any, ...]]:
        return self._groups

    @property
    def protected(self) -> tuple[Any, ...]:
        return self._protected

    @property
    def history(self) -> tuple[MedianQuery, ...]:
        return self._history

    @property
    def answers(self) -> tuple[tuple[Any, Any], ...]:
        """已答复问题的 ``(group_id, answer_value)`` 序列。"""
        return tuple((q.group, q.value) for q in self._history)

    def possible_values(self) -> dict[Any, tuple[Any, ...]]:
        """当前历史下逐人可能取值集合。"""
        return possible_sets(
            self._domain, self._persons, self._groups, self._history
        )

    def evaluate(self, candidate: Any, protected: Sequence[Any] | None = None) -> Decision:
        """对候选答复做纯评估，不改变状态（便于先看结论）。"""
        return evaluate(
            self._domain,
            self._persons,
            self._groups,
            self._history,
            candidate,
            protected=self._protected if protected is None else protected,
        )

    def submit(self, candidate: Any, protected: Sequence[Any] | None = None) -> Decision:
        """提交候选新答复；仅当结论为 accepted 时追加历史。"""
        decision = self.evaluate(candidate, protected=protected)
        if decision.status is Status.ACCEPTED:
            self._history = self._history + (decision.candidate,)
        return decision

    # 便于以字典方式查看状态。
    def snapshot(self) -> dict[str, Any]:
        return {
            "domain": list(self._domain.values),
            "persons": list(self._persons),
            "groups": {g: list(members) for g, members in self._groups.items()},
            "protected": list(self._protected),
            "history": [
                {"group": q.group, "value": q.value} for q in self._history
            ],
            "possible": {
                str(p): list(vals) for p, vals in self.possible_values().items()
            },
        }


# 语义化别名：准入库的入口函数 / 有状态门禁。
AdmissionGate = DataRoom


def admit(
    domain: Domain | Sequence[Any],
    persons: Sequence[Any],
    groups: Mapping[Any, Sequence[Any]],
    history: Sequence[Any],
    candidate: Any,
    protected: Sequence[Any] | None = None,
) -> Decision:
    """:func:`evaluate` 的语义化别名（“准予/拒绝准入”）。"""
    return evaluate(domain, persons, groups, history, candidate, protected)
