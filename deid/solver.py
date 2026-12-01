"""分配求解器。

优化目标（按优先级）：

1. 最小化换号人数：保留仍然合法的旧映射；同批换号组通过并查集合并，
   组内要么全部保留、要么全部换号。
2. 在换号人数相同的所有合法方案中，按内部稳定编号顺序选择字典序最小
   的假名序列。

候选不足时抛出 :class:`InsufficientCandidatesError`，携带一组互相挤占
的人员（Hall 定理违例子集）及其可用外发号，不产生任何半批映射。
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import (
    AssignmentRequest,
    Checkout,
    NumberPlan,
    Segment,
    TableRecord,
)
from .numbers import build_candidate_pool, is_structurally_valid

MAX_PERSONS = 12


class InsufficientCandidatesError(RuntimeError):
    """无法完成全批分配：候选假名不足以让所有人员互异。"""

    def __init__(
        self,
        blocking_persons: list[str],
        available_pseudonyms: list[str],
        message: str,
    ) -> None:
        super().__init__(message)
        self.blocking_persons = blocking_persons
        self.available_pseudonyms = available_pseudonyms

    def __str__(self) -> str:
        return (
            f"{super().__str__()}；相互挤占人员={self.blocking_persons}，"
            f"其可用外发号={self.available_pseudonyms}"
        )


@dataclass(frozen=True)
class AssignmentResult:
    """分配结果。

    - ``mapping``：内部稳定编号 -> 假名，覆盖全部人员且互异。
    - ``changed``：相对历史旧映射发生换号的人员集合。
    - ``retained``：成功保留旧映射的人员集合。
    - ``changed_count``：换号人数（首要优化目标）。
    """

    mapping: dict[str, str]
    changed: frozenset[str]
    retained: frozenset[str]

    @property
    def changed_count(self) -> int:
        return len(self.changed)


# --------------------------------------------------------------------------- #
# 并查集
# --------------------------------------------------------------------------- #
class _DSU:
    def __init__(self, items: list[str]) -> None:
        self._parent = {x: x for x in items}

    def find(self, x: str) -> str:
        root = x
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[x] != root:
            self._parent[x], self._parent[x] = root, self._parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[rb] = ra

    def components(self) -> list[list[str]]:
        groups: dict[str, list[str]] = {}
        for x in self._parent:
            groups.setdefault(self.find(x), []).append(x)
        return [sorted(members) for members in groups.values()]


# --------------------------------------------------------------------------- #
# 二分图匹配
# --------------------------------------------------------------------------- #
def _has_perfect_matching(
    persons: list[str], edges: dict[str, list[str]]
) -> bool:
    match: dict[str, str] = {}

    def augment(person: str, seen: set[str]) -> bool:
        for number in edges[person]:
            if number in seen:
                continue
            seen.add(number)
            if number not in match or augment(match[number], seen):
                match[number] = person
                return True
        return False

    for person in persons:
        if not augment(person, set()):
            return False
    return True


def _lex_min_perfect_matching(
    persons: list[str], edges: dict[str, list[str]]
) -> dict[str, str] | None:
    """按人员顺序贪心选择最小号码，每步用增广路保证仍可完美匹配。"""
    match: dict[str, str] = {}

    def augment(person: str, seen: set[str]) -> bool:
        for number in edges[person]:
            if number in seen:
                continue
            seen.add(number)
            if number not in match or augment(match[number], seen):
                match[number] = person
                return True
        return False

    for person in persons:
        chosen = False
        for number in edges[person]:  # edges 已按字典序排列
            if number in match:
                continue
            match[number] = person
            # 固定当前选择后，剩余人员是否仍存在完美匹配。
            remaining = [p for p in persons if p not in match.values()]
            rest_edges = {
                p: [n for n in edges[p] if n not in match] for p in remaining
            }
            if _has_perfect_matching(remaining, rest_edges):
                chosen = True
                break
            del match[number]
        if not chosen:
            return None
    return {person: number for number, person in match.items()}


def _hall_violation(
    persons: list[str], edges: dict[str, list[str]]
) -> tuple[list[str], list[str]]:
    """返回一个 Hall 违例子集 S 及其邻域 N(S)（|N(S)| < |S|）。"""
    match: dict[str, str] = {}

    def augment(person: str, seen: set[str]) -> bool:
        for number in edges[person]:
            if number in seen:
                continue
            seen.add(number)
            if number not in match or augment(match[number], seen):
                match[number] = person
                return True
        return False

    unmatched: str | None = None
    for person in persons:
        if not augment(person, set()):
            unmatched = person
            break
    if unmatched is None:
        return [], []

    # 从无法增广的人员出发，收集所有可达人员；其邻域即受挤占的号码集合。
    reachable_persons: set[str] = set()
    stack = [unmatched]
    while stack:
        person = stack.pop()
        if person in reachable_persons:
            continue
        reachable_persons.add(person)
        for number in edges[person]:
            owner = match.get(number)
            if owner is not None and owner not in reachable_persons:
                stack.append(owner)
    neighborhood = {
        number for person in reachable_persons for number in edges[person]
    }
    return sorted(reachable_persons), sorted(neighborhood)


# --------------------------------------------------------------------------- #
# 输入整理与校验
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _Prepared:
    persons: list[str]
    person_segments: dict[str, tuple[Segment, ...]]
    person_candidates: dict[str, list[str]]
    retainable: dict[str, str]
    components: list[list[str]]


def _prepare(request: AssignmentRequest) -> _Prepared:
    plan = request.plan
    records: tuple[TableRecord, ...] = request.records
    if not isinstance(records, tuple):
        raise ValueError("records 必须是 TableRecord 元组")

    person_tables: dict[str, set[str]] = {}
    for record in records:
        if not record.person_id or not record.table:
            raise ValueError("TableRecord 的 table 与 person_id 均不可为空")
        person_tables.setdefault(record.person_id, set()).add(record.table)

    persons = sorted(person_tables)
    if len(persons) > MAX_PERSONS:
        raise ValueError(f"虚构人员数量 {len(persons)} 超过上限 {MAX_PERSONS}")

    segments_by_code = {s.code: s for s in plan.segments}
    routing = request.allowed_segments or {}
    known_tables = {r.table for r in records}
    unknown_tables = set(routing) - known_tables
    if unknown_tables:
        raise ValueError(
            f"allowed_segments 引用了不存在的表: {sorted(unknown_tables)}"
        )
    for table, codes in routing.items():
        missing = [code for code in codes if code not in segments_by_code]
        if missing:
            raise ValueError(f"表 {table!r} 允许了不存在的号段: {missing}")

    # 每人可使用的号段 = 其出现的所有表允许号段的交集；表未列出即不限制。
    person_segments: dict[str, tuple[Segment, ...]] = {}
    for person in persons:
        allowed: set[str] | None = None
        for table in person_tables[person]:
            codes = routing.get(table)
            if codes:
                allowed = set(codes) if allowed is None else allowed & set(codes)
        if allowed is None:
            person_segments[person] = plan.segments
        else:
            person_segments[person] = tuple(
                seg for seg in plan.segments if seg.code in allowed
            )

    # 活动签出的假名全局阻塞；同一假名不可被重复签出。
    checkouts: tuple[Checkout, ...] = request.checkouts
    active_numbers: set[str] = set()
    for checkout in checkouts:
        if checkout.active:
            if checkout.pseudonym in active_numbers:
                raise ValueError(
                    f"假名 {checkout.pseudonym!r} 存在重复的活动签出记录"
                )
            active_numbers.add(checkout.pseudonym)

    samples = frozenset(request.internal_samples)
    blocked = frozenset(active_numbers | set(samples))

    person_candidates: dict[str, list[str]] = {}
    for person in persons:
        pool = build_candidate_pool(
            plan, person_segments[person], blocked, request.candidate_cap
        )
        person_candidates[person] = pool

    # 可保留的旧映射：本人活动签出、结构合法、号段仍在允许范围内、
    # 且不与内部样本标识重合。
    retainable: dict[str, str] = {}
    for checkout in checkouts:
        person = checkout.person_id
        if (
            checkout.active
            and person in person_tables
            and checkout.pseudonym not in samples
            and is_structurally_valid(checkout.pseudonym, plan)
            and plan.segment_of(checkout.pseudonym) in person_segments[person]
        ):
            retainable[person] = checkout.pseudonym

    # 同批换号组 -> 并查集组件。
    dsu = _DSU(persons)
    for group in request.cochange_groups:
        members = sorted(group)
        unknown = [m for m in members if m not in person_tables]
        if unknown:
            raise ValueError(f"同批换号组引用了不存在的人员: {unknown}")
        for other in members[1:]:
            dsu.union(members[0], other)
    components = dsu.components()

    return _Prepared(
        persons=persons,
        person_segments=person_segments,
        person_candidates=person_candidates,
        retainable=retainable,
        components=components,
    )


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def assign_pseudonyms(request: AssignmentRequest) -> AssignmentResult:
    """执行全批假名分配；失败时抛出 :class:`InsufficientCandidatesError`。"""
    prepared = _prepare(request)
    persons = prepared.persons
    if not persons:
        return AssignmentResult({}, frozenset(), frozenset())

    candidates = prepared.person_candidates
    retainable = prepared.retainable

    # 仅当组件内每个成员都可保留时，该组件才可整体保留。
    retainable_components = [
        component
        for component in prepared.components
        if all(person in retainable for person in component)
    ]
    bit_components = [tuple(c) for c in retainable_components]
    k = len(bit_components)

    # 掩码按“保留人数降序”（即换号人数升序）排序，满足首要优化目标。
    def retained_count(mask: int) -> int:
        return sum(
            len(bit_components[i])
            for i in range(k)
            if mask & (1 << i)
        )

    masks = sorted(range(2**k), key=lambda m: (-retained_count(m), m))

    best_mapping: dict[str, str] | None = None
    best_key: tuple[str, ...] | None = None
    best_retained: frozenset[str] = frozenset()
    best_changed_count = len(persons) + 1
    failure_report: tuple[list[str], list[str]] | None = None

    for mask in masks:
        retained_persons = {
            person
            for i in range(k)
            if mask & (1 << i)
            for person in bit_components[i]
        }
        retained_numbers = {retainable[person] for person in retained_persons}
        changed_count = len(persons) - len(retained_persons)

        if best_mapping is not None and changed_count > best_changed_count:
            break  # 后续掩码换号人数只会更多，无需再试。

        edges: dict[str, list[str]] = {}
        for person in persons:
            if person in retained_persons:
                continue
            old = retainable.get(person)
            edges[person] = [
                number
                for number in candidates[person]
                if number not in retained_numbers and number != old
            ]

        if failure_report is None:
            failure_report = _hall_violation(
                [p for p in persons if p not in retained_persons], edges
            )

        result = _lex_min_perfect_matching(
            [p for p in persons if p not in retained_persons], edges
        )
        if result is None:
            continue

        for person in retained_persons:
            result[person] = retainable[person]
        key = tuple(result[person] for person in persons)
        if best_mapping is None or key < best_key:
            best_mapping = dict(result)
            best_key = key
            best_retained = frozenset(retained_persons)
            best_changed_count = changed_count

    if best_mapping is None:
        blocking, available = failure_report or ([], [])
        if not blocking:  # 理论兜底：零候选等极端情况。
            blocking, available = _hall_violation(persons, candidates)
        raise InsufficientCandidatesError(
            blocking_persons=blocking,
            available_pseudonyms=available,
            message=(
                "候选假名不足，无法为全部人员分配互异假名；"
                "下列人员的可选外发号相互挤占"
            ),
        )

    changed = frozenset(p for p in persons if p not in best_retained)
    return AssignmentResult(
        mapping=best_mapping,
        changed=changed,
        retained=best_retained,
    )


__all__ = [
    "MAX_PERSONS",
    "AssignmentResult",
    "InsufficientCandidatesError",
    "assign_pseudonyms",
]
