"""核定库核心实现。

模型
----
事件集合最多 8 个。一个“场景”由两部分组成：

1. 实际发生的事件子集 ``occurred``；
2. 发生事件的一个全序排列 ``permutation``，该排列必须满足全部硬性
   设备先后记录（hard_edges）。未发生的事件不参与排序。

来源陈述分为三类（均只引用发生事件；未发生事件视为不满足需要它
“发生/在序列中”的条件）：

* ``exactly_one``：清单中恰有一个事件发生；
* ``at_least_k_before``：``target`` 发生时，在它之前至少有
  ``checklist`` 中的 ``k`` 个（去重后的）事件发生；
* ``order_pair``：两事件都发生时，``earlier`` 严格早于 ``later``。

来源按共同记录介质归组。假设至多一组整体不可靠：一个场景可行，
当且仅当被它违反的陈述所属的组集合大小不超过 1。

事件不超过 8 个，因此可以穷举所有发生子集（2^8=256）与每个 DAG
的全部拓扑序，直接在可行场景集合上做核定，结论完整且无需启发式。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

# 分析状态
OK = "ok"
# 每条陈述单独可成立、硬性记录自洽，但至少要同时排除两组才相容
HYPOTHESIS_CONFLICT = "hypothesis_conflict"
# 硬性记录自相矛盾，或存在任何场景下都无法成立的陈述（证据层面冲突）
EVIDENCE_CONTRADICTION = "evidence_contradiction"

# 陈述类型
EXACTLY_ONE = "exactly_one"
AT_LEAST_K_BEFORE = "at_least_k_before"
ORDER_PAIR = "order_pair"

_MAX_EVENTS = 8

# 结果集合字段的类型别名
FrozenSetLike = FrozenSet[str]


class ForensicsError(ValueError):
    """输入不满足建模约束时抛出。"""


# ---------------------------------------------------------------------------
# 陈述
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Statement:
    """单条来源陈述。

    优先使用三个工厂函数 :func:`exactly_one`、
    :func:`at_least_k_before`、:func:`order_pair` 构造。
    """

    kind: str
    events: Tuple[str, ...]
    k: Optional[int] = None
    target: Optional[str] = None
    description: str = ""

    def satisfied_by(self, position: Mapping[str, int]) -> bool:
        """判断陈述在给定场景中是否成立。

        ``position`` 把发生的事件映射到它在全序中的位置（0 起）；
        未出现在 ``position`` 中的事件视为未发生。
        """
        if self.kind == EXACTLY_ONE:
            return sum(1 for e in self.events if e in position) == 1

        if self.kind == AT_LEAST_K_BEFORE:
            # target 未发生时，关于“在它之前”的时序陈述无法被违反，
            # 视为成立（空真）。
            if self.target not in position:
                return True
            target_pos = position[self.target]
            before = {
                e
                for e in self.events
                if e in position and position[e] < target_pos
            }
            return len(before) >= (self.k or 0)

        # ORDER_PAIR：任一事件未发生则无先后可言，视为成立。
        earlier, later = self.events
        if earlier not in position or later not in position:
            return True
        return position[earlier] < position[later]

    def __str__(self) -> str:  # pragma: no cover - 仅用于展示
        if self.description:
            return self.description
        if self.kind == EXACTLY_ONE:
            return f"恰有一个发生: {list(self.events)}"
        if self.kind == AT_LEAST_K_BEFORE:
            return (
                f"{self.target} 之前至少完成 {self.k} 项: "
                f"{list(self.events)}"
            )
        return f"{self.events[0]} 早于 {self.events[1]}"


def _validate_event_name(event: object) -> str:
    if not isinstance(event, str) or not event:
        raise ForensicsError(f"事件名必须是非空字符串，得到: {event!r}")
    return event


def exactly_one(events: Sequence[str], *, description: str = "") -> Statement:
    """构造“清单中恰有一个事件发生”的陈述。"""
    cleaned = _clean_checklist(events)
    return Statement(
        kind=EXACTLY_ONE,
        events=cleaned,
        description=description,
    )


def at_least_k_before(
    k: int,
    target: str,
    checklist: Sequence[str],
    *,
    description: str = "",
) -> Statement:
    """构造“target 之前至少完成 checklist 中 k 项”的陈述。

    ``k`` 必须为正整数且不超过清单去重后的条目数。
    target 未发生时陈述空真；target 在清单中时，它自身不计入
    “在它之前”的条目。
    """
    _validate_event_name(target)
    cleaned = _clean_checklist(checklist)
    if not isinstance(k, int) or isinstance(k, bool):
        raise ForensicsError(f"k 必须是整数，得到: {k!r}")
    if k < 1 or k > len(cleaned):
        raise ForensicsError(
            f"k 必须在 [1, {len(cleaned)}] 之间，得到: {k}"
        )
    return Statement(
        kind=AT_LEAST_K_BEFORE,
        events=cleaned,
        k=k,
        target=target,
        description=description,
    )


def order_pair(
    earlier: str, later: str, *, description: str = ""
) -> Statement:
    """构造“earlier 严格早于 later”的陈述。"""
    earlier = _validate_event_name(earlier)
    later = _validate_event_name(later)
    if earlier == later:
        raise ForensicsError("先后陈述的两个事件必须不同")
    return Statement(
        kind=ORDER_PAIR,
        events=(earlier, later),
        description=description,
    )


def _clean_checklist(events: Sequence[str]) -> Tuple[str, ...]:
    if not events:
        raise ForensicsError("事件清单不能为空")
    seen: Dict[str, None] = {}
    for event in events:
        seen[_validate_event_name(event)] = None
    return tuple(seen)


# ---------------------------------------------------------------------------
# 来源组
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceGroup:
    """按共同记录介质归组的一组来源陈述。"""

    group_id: str
    statements: Tuple[Statement, ...]
    description: str = ""

    def __init__(
        self,
        group_id: str,
        statements: Iterable[Statement],
        *,
        description: str = "",
    ) -> None:
        if not isinstance(group_id, str) or not group_id:
            raise ForensicsError("来源组 id 必须是非空字符串")
        stmts = tuple(statements)
        if not stmts:
            raise ForensicsError(f"来源组 {group_id!r} 至少包含一条陈述")
        for stmt in stmts:
            if not isinstance(stmt, Statement):
                raise ForensicsError("来源组中只能包含 Statement 对象")
        object.__setattr__(self, "group_id", group_id)
        object.__setattr__(self, "statements", stmts)
        object.__setattr__(self, "description", description)


# ---------------------------------------------------------------------------
# 核定案例
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Case:
    """一次核定所需的全部输入。

    events: 最多 8 个可选事件。
    hard_edges: 硬性设备先后记录 (earlier, later)，恒为真。
    groups: 来源陈述组。
    """

    events: Tuple[str, ...]
    hard_edges: Tuple[Tuple[str, str], ...]
    groups: Tuple[SourceGroup, ...]

    def __init__(
        self,
        events: Sequence[str],
        hard_edges: Iterable[Tuple[str, str]] = (),
        groups: Iterable[SourceGroup] = (),
    ) -> None:
        ev = tuple(_validate_event_name(e) for e in events)
        if not ev:
            raise ForensicsError("至少需要一个可选事件")
        if len(set(ev)) != len(ev):
            raise ForensicsError(f"事件名存在重复: {list(ev)}")
        if len(ev) > _MAX_EVENTS:
            raise ForensicsError(
                f"可选事件最多 {_MAX_EVENTS} 个，得到 {len(ev)} 个"
            )
        known = set(ev)

        edge_set: set[Tuple[str, str]] = set()
        for edge in hard_edges:
            try:
                earlier, later = edge
            except (TypeError, ValueError) as exc:
                raise ForensicsError(
                    f"硬性先后记录必须是 (earlier, later) 对，得到: {edge!r}"
                ) from exc
            earlier = _validate_event_name(earlier)
            later = _validate_event_name(later)
            if earlier == later:
                raise ForensicsError("硬性先后的两个事件必须不同")
            if earlier not in known or later not in known:
                raise ForensicsError(
                    f"硬性先后引用了未知事件: {(earlier, later)}"
                )
            edge_set.add((earlier, later))

        group_tuple = tuple(groups)
        seen_ids: set[str] = set()
        for group in group_tuple:
            if not isinstance(group, SourceGroup):
                raise ForensicsError("groups 中只能包含 SourceGroup 对象")
            if group.group_id in seen_ids:
                raise ForensicsError(f"来源组 id 重复: {group.group_id!r}")
            seen_ids.add(group.group_id)
            for stmt in group.statements:
                for event in stmt.events:
                    if event not in known:
                        raise ForensicsError(
                            f"组 {group.group_id!r} 的陈述引用了未知事件: "
                            f"{event}"
                        )
                if stmt.target is not None and stmt.target not in known:
                    raise ForensicsError(
                        f"组 {group.group_id!r} 的陈述 target 未知: "
                        f"{stmt.target}"
                    )

        object.__setattr__(self, "events", ev)
        object.__setattr__(self, "hard_edges", tuple(sorted(edge_set)))
        object.__setattr__(self, "groups", group_tuple)

    # -- 输入演化 ----------------------------------------------------------
    def with_trusted_order(self, earlier: str, later: str) -> "Case":
        """新增一条可信时序记录，返回重算用的新案例（原案例不变）。"""
        if earlier not in self.events or later not in self.events:
            raise ForensicsError("可信时序引用了未知事件")
        edges = list(self.hard_edges)
        if (earlier, later) not in self.hard_edges:
            edges.append((earlier, later))
        return Case(self.events, edges, self.groups)

    # -- 图工具 ------------------------------------------------------------
    def _hard_adjacency(self) -> Dict[str, set[str]]:
        adj: Dict[str, set[str]] = {e: set() for e in self.events}
        for earlier, later in self.hard_edges:
            adj[earlier].add(later)
        return adj

    def _has_cycle(self) -> bool:
        adj = self._hard_adjacency()
        white, gray, black = 0, 1, 2
        color = {e: white for e in self.events}

        def visit(node: str) -> bool:
            color[node] = gray
            for nxt in adj[node]:
                if color[nxt] == gray:
                    return True
                if color[nxt] == white and visit(nxt):
                    return True
            color[node] = black
            return False

        return any(color[e] == white and visit(e) for e in self.events)

    # -- 主分析 ------------------------------------------------------------
    def analyze(self) -> "AnalysisResult":
        """枚举全部可行场景并核定。"""
        if self._has_cycle():
            return AnalysisResult(
                status=EVIDENCE_CONTRADICTION,
                case=self,
                hard_cycle=True,
            )

        adj = self._hard_adjacency()
        all_groups = tuple(g.group_id for g in self.groups)

        # 陈述 -> 所属组；每条陈述只属于一个组。
        stmt_group: Dict[Statement, str] = {}
        group_stmts: Dict[str, List[Statement]] = {
            gid: [] for gid in all_groups
        }
        for group in self.groups:
            for stmt in group.statements:
                stmt_group[stmt] = group.group_id
                group_stmts[group.group_id].append(stmt)

        # 硬性图的可达关系：子集内若存在硬性反向可达则不可枚举。
        reach = _transitive_closure(adj, self.events)

        # 逐条陈述检查“单独成立”：忽略其它陈述，仅要求硬性记录下
        # 存在一个让陈述非空真成立的场景。
        individually_unsatisfiable: List[Statement] = []
        for group in self.groups:
            for stmt in group.statements:
                if not _statement_individually_satisfiable(
                    stmt, adj, reach, self.events
                ):
                    individually_unsatisfiable.append(stmt)

        necessary_occurred: set[str] = set(self.events)
        necessary_absent: set[str] = set(self.events)
        possible_unreliable: set[str] = set()
        all_reliable_feasible = False
        feasible_count = 0
        witnesses: Dict[str, dict] = {}
        min_violated_seen = len(self.groups)
        conflict_witness: Optional[dict] = None

        for size in range(len(self.events) + 1):
            for subset in combinations(self.events, size):
                subset_set = set(subset)
                # 硬性边两端都在子集时必须可满足；若 later 可达 earlier
                # 的反向关系存在则该子集无合法全序。
                if not _subset_hard_compatible(subset_set, reach):
                    continue

                for perm in _topological_orders(subset, adj):
                    position = {event: i for i, event in enumerate(perm)}

                    violated_groups: set[str] = set()
                    for stmt, gid in stmt_group.items():
                        if not stmt.satisfied_by(position):
                            violated_groups.add(gid)

                    bad = len(violated_groups)
                    if bad < min_violated_seen:
                        min_violated_seen = bad
                    if bad >= 2 and conflict_witness is None:
                        conflict_witness = {
                            "permutation": perm,
                            "violated_groups": tuple(sorted(violated_groups)),
                        }

                    if bad > 1:
                        # 违反两组以上的场景不满足“至多一组不可靠”，
                        # 不参与核定与可行场景统计。
                        continue

                    # 可行场景（0 或 1 个组不可靠）
                    feasible_count += 1
                    if bad == 0:
                        all_reliable_feasible = True
                    else:
                        (only_bad,) = violated_groups
                        possible_unreliable.add(only_bad)
                        if only_bad not in witnesses:
                            witnesses[f"unreliable:{only_bad}"] = {
                                "permutation": perm,
                                "violated_groups": (only_bad,),
                            }

                    necessary_occurred &= subset_set
                    necessary_absent -= subset_set

        if individually_unsatisfiable:
            # 存在硬性记录下永远无法成立的陈述：证据层面矛盾。
            return AnalysisResult(
                status=EVIDENCE_CONTRADICTION,
                case=self,
                hard_cycle=False,
                min_unreliable=min_violated_seen,
                unsatisfiable_statements=tuple(individually_unsatisfiable),
                witnesses=witnesses,
                feasible_scenarios=feasible_count,
            )

        # 假设检验（按组，而非按单个场景）：
        # “全部可靠”可行，或对某个组 g 存在一个场景使 g 之外的
        # 所有组陈述同时成立，则“至多一组不可靠”的假设可维持。
        all_groups_satisfiable, _ = _all_groups_satisfiable(
            group_stmts, adj, reach, self.events
        )
        single_drop_feasible: Dict[str, bool] = {}
        for gid in all_groups:
            kept = [
                stmt
                for other in self.groups
                if other.group_id != gid
                for stmt in other.statements
            ]
            ok, witness_perm = _statements_jointly_satisfiable(
                kept, adj, reach, self.events
            )
            single_drop_feasible[gid] = ok
            if ok and gid not in possible_unreliable and witness_perm:
                # 记录一条“仅排除 g 即可相容”的见证。
                witnesses.setdefault(
                    f"drop:{gid}",
                    {"permutation": witness_perm, "violated_groups": (gid,)},
                )

        hypothesis_holds = all_groups_satisfiable or any(
            single_drop_feasible.values()
        )
        if not hypothesis_holds:
            # 各陈述单独成立，但至少要同时排除两组才相容。
            if conflict_witness is not None:
                witnesses["conflict"] = conflict_witness
            return AnalysisResult(
                status=HYPOTHESIS_CONFLICT,
                case=self,
                min_unreliable=min_violated_seen,
                possible_unreliable=frozenset(),
                necessary_occurred=frozenset(),
                necessary_absent=frozenset(),
                undetermined=frozenset(self.events),
                all_reliable_feasible=False,
                unsatisfiable_statements=(),
                witnesses=witnesses,
                feasible_scenarios=feasible_count,
            )

        undetermined = (
            set(self.events) - necessary_occurred - necessary_absent
        )
        return AnalysisResult(
            status=OK,
            case=self,
            min_unreliable=0 if all_reliable_feasible else 1,
            possible_unreliable=frozenset(possible_unreliable),
            necessary_occurred=frozenset(necessary_occurred),
            necessary_absent=frozenset(necessary_absent),
            undetermined=frozenset(undetermined),
            all_reliable_feasible=all_reliable_feasible,
            unsatisfiable_statements=(),
            witnesses=witnesses,
            feasible_scenarios=feasible_count,
        )


def _transitive_closure(
    adj: Mapping[str, set[str]], events: Sequence[str]
) -> Dict[str, set[str]]:
    reach: Dict[str, set[str]] = {e: set(adj[e]) for e in events}
    for mid in events:
        for src in events:
            if mid in reach[src]:
                reach[src] |= reach[mid]
    return reach


def _subset_hard_compatible(
    subset: set[str], reach: Mapping[str, set[str]]
) -> bool:
    # 若同一子集内 a 在 b 之前是硬性要求，同时 b 又硬性要求在 a 之前，
    # 即双向可达，则该子集不存在合法全序。
    for event in subset:
        if reach[event] & subset:
            for other in reach[event] & subset:
                if event in reach[other]:
                    return False
    return True


def _topological_orders(
    nodes: Tuple[str, ...], adj: Mapping[str, set[str]]
) -> Iterable[Tuple[str, ...]]:
    """枚举子集内满足硬性边的全部全序（确定性顺序）。"""
    node_set = set(nodes)
    indegree = {
        e: sum(1 for src in nodes if e in adj[src]) for e in nodes
    }
    local_adj: Dict[str, List[str]] = {
        e: sorted(nxt for nxt in adj[e] if nxt in node_set) for e in nodes
    }
    result: List[Tuple[str, ...]] = []
    path: List[str] = []

    def backtrack() -> None:
        ready = sorted(e for e in nodes if indegree[e] == 0 and e not in path)
        if not ready:
            if len(path) == len(nodes):
                result.append(tuple(path))
            return
        for event in ready:
            path.append(event)
            indegree[event] = -1
            for nxt in local_adj[event]:
                indegree[nxt] -= 1
            backtrack()
            for nxt in local_adj[event]:
                indegree[nxt] += 1
            indegree[event] = 0
            path.pop()

    backtrack()
    return result


def _statement_individually_satisfiable(
    stmt: Statement,
    adj: Mapping[str, set[str]],
    reach: Mapping[str, set[str]],
    all_events: Sequence[str],
) -> bool:
    """仅在硬性记录约束下，陈述是否能非空真地成立。

    时序陈述（at_least_k_before / order_pair）在相关事件未发生时
    按空真处理，但“单独成立”要求它真正发挥约束作用，因此必须在
    全部引用事件都发生的场景下检验；exactly_one 本身就是关于发生
    数量的陈述，要求恰有一个清单事件发生即可。
    """
    referenced = set(stmt.events)
    if stmt.target is not None:
        referenced.add(stmt.target)

    if stmt.kind == EXACTLY_ONE:
        required_choices = [(event,) for event in stmt.events]
    else:
        required_choices = [tuple(referenced)]

    optional = [e for e in all_events if e not in referenced]
    for required in required_choices:
        for extra_size in range(len(optional) + 1):
            for extra in combinations(optional, extra_size):
                subset = tuple(required) + extra
                subset_set = set(subset)
                if not _subset_hard_compatible(subset_set, reach):
                    continue
                for perm in _topological_orders(subset, adj):
                    position = {event: i for i, event in enumerate(perm)}
                    if stmt.satisfied_by(position):
                        return True
    return False


def _statements_jointly_satisfiable(
    statements: Sequence[Statement],
    adj: Mapping[str, set[str]],
    reach: Mapping[str, set[str]],
    all_events: Sequence[str],
) -> Tuple[bool, Optional[Tuple[str, ...]]]:
    """是否存在一个场景使给定陈述集合全部非空真地成立。

    每条时序陈述都要求其引用事件实际发生（exactly_one 要求恰有一个
    清单事件发生），避免空场景以“空真”掩盖组间冲突。
    返回 (是否可行, 一条见证全序)。
    """
    if not statements:
        # 没有需要维持的陈述：空场景即可。
        return True, ()

    required: set[str] = set()
    exactly_ones: List[Statement] = []
    for stmt in statements:
        if stmt.kind == EXACTLY_ONE:
            exactly_ones.append(stmt)
        else:
            required.update(stmt.events)
            if stmt.target is not None:
                required.add(stmt.target)

    optional = [e for e in all_events if e not in required]

    def choices_for(stmt: Statement) -> List[Tuple[str, ...]]:
        return [(event,) for event in stmt.events]

    def rec(
        index: int, chosen: set[str]
    ) -> Optional[Tuple[str, ...]]:
        if index == len(exactly_ones):
            base = tuple(required | chosen)
            for extra_size in range(len(optional) + 1):
                for extra in combinations(optional, extra_size):
                    subset = base + extra
                    subset_set = set(subset)
                    if not _subset_hard_compatible(subset_set, reach):
                        continue
                    for perm in _topological_orders(subset, adj):
                        position = {
                            event: i for i, event in enumerate(perm)
                        }
                        if all(
                            stmt.satisfied_by(position)
                            for stmt in statements
                        ):
                            return perm
            return None
        for pick in choices_for(exactly_ones[index]):
            chosen.update(pick)
            found = rec(index + 1, chosen)
            if found is not None:
                return found
            chosen.difference_update(pick)
        return None

    witness = rec(0, set())
    return (witness is not None), witness


def _all_groups_satisfiable(
    group_stmts: Mapping[str, List[Statement]],
    adj: Mapping[str, set[str]],
    reach: Mapping[str, set[str]],
    all_events: Sequence[str],
) -> Tuple[bool, Optional[Tuple[str, ...]]]:
    """全部来源组的陈述能否在同一场景中同时成立。"""
    flattened = [
        stmt for stmts in group_stmts.values() for stmt in stmts
    ]
    return _statements_jointly_satisfiable(
        flattened, adj, reach, all_events
    )


# ---------------------------------------------------------------------------
# 分析结果
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AnalysisResult:
    """核定结果。"""

    status: str
    case: Case
    min_unreliable: Optional[int] = None
    possible_unreliable: FrozenSetLike = frozenset()
    necessary_occurred: FrozenSetLike = frozenset()
    necessary_absent: FrozenSetLike = frozenset()
    undetermined: FrozenSetLike = frozenset()
    all_reliable_feasible: bool = False
    hard_cycle: bool = False
    unsatisfiable_statements: Tuple[Statement, ...] = ()
    witnesses: Mapping[str, dict] = field(default_factory=dict)
    feasible_scenarios: int = 0

    def format_report(self) -> str:
        """生成中文文字报告。"""
        lines = [
            "取证核定报告",
            "============",
            f"状态: {_STATUS_TEXT.get(self.status, self.status)}",
            f"可行场景数: {self.feasible_scenarios}",
        ]
        if self.hard_cycle:
            lines.append("硬性设备先后记录存在环，无任何合法时序。")
            return "\n".join(lines)

        if self.status == HYPOTHESIS_CONFLICT:
            lines.append(
                f"每条陈述可单独成立，但相容至少需要同时排除 "
                f"{self.min_unreliable} 个来源组，"
                "与“至多一组不可靠”的假设冲突。"
            )
            if "conflict" in self.witnesses:
                wit = self.witnesses["conflict"]
                lines.append(
                    "冲突见证时序: "
                    f"{list(wit['permutation'])}，被违反的组: "
                    f"{list(wit['violated_groups'])}"
                )
            for stmt in self.unsatisfiable_statements:
                lines.append(f"  无法成立的陈述: {stmt}")
            return "\n".join(lines)

        if self.status == EVIDENCE_CONTRADICTION:
            lines.append(
                "不存在满足“至多一组不可靠”的可行场景，证据相互矛盾。"
            )
            if self.min_unreliable is not None:
                lines.append(
                    f"最接近的场景仍需排除 {self.min_unreliable} 个来源组。"
                )
            for stmt in self.unsatisfiable_statements:
                lines.append(f"  无法成立的陈述: {stmt}")
            return "\n".join(lines)

        lines.append(f"必然发生: {sorted(self.necessary_occurred)}")
        lines.append(f"必然未发生: {sorted(self.necessary_absent)}")
        lines.append(f"未定: {sorted(self.undetermined)}")
        lines.append(
            f"仍可能不可靠的来源组: {sorted(self.possible_unreliable)}"
        )
        lines.append(
            "全部来源同时可靠是否可行: "
            + ("是" if self.all_reliable_feasible else "否")
        )
        if self.min_unreliable is not None:
            lines.append(
                f"可行场景中最少需要不可靠的组数: {self.min_unreliable}"
            )
        for gid in sorted(self.possible_unreliable):
            key = f"unreliable:{gid}"
            if key in self.witnesses:
                lines.append(
                    f"  组 {gid} 不可靠的见证时序: "
                    f"{list(self.witnesses[key]['permutation'])}"
                )
        return "\n".join(lines)


_STATUS_TEXT = {
    OK: "正常",
    HYPOTHESIS_CONFLICT: "假设与证据冲突",
    EVIDENCE_CONTRADICTION: "证据矛盾",
}
