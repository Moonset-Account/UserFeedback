"""发布视图、片段匹配枚举与最小代价发布优化。

匹配语义 (题面)
----------------
一个片段的合法映射是片段角色到公开顶点的**单射** (一对一), 并且保持:

1. 边方向: 片段要求的有向边必须在公开图对应位置存在;
2. 家庭相等关系: 同 ``family_key`` 的角色映射到同一匿名家庭,
   不同家庭键的角色自然落到不同家庭 (单射 + 同键约束已足够);
3. 已公开特征: 公开年龄区间与片段年龄区间相交;
4. 边状态: 已知有边直接满足; 标记为"未知"的位置也可满足片段要求;
   已知无边则排除。关系标签不匹配同样排除。

同一片段的所有角色共用一次映射; 不同片段分别枚举、分别统计候选数。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .age import AgeScheme, WILDCARD_AGE, bands_compatible, default_age_scheme
from .model import FamilyGraph, KinEdge, Snippet

# 未标注关系的已知边在内部表中的哨兵。
_NO_RELATION = object()

STATE_KNOWN = "known"
STATE_UNKNOWN = "unknown"


@dataclass(frozen=True)
class PublishedVertex:
    """发布图中的匿名顶点。"""

    vertex_index: int
    person_id: str
    age_band: Optional[tuple[int, int]]
    age_level: int
    family_id: Optional[int]


@dataclass(frozen=True)
class PublishedEdge:
    """发布图中的一条边; ``state`` 为 known 或 unknown。"""

    source: int
    target: int
    relation: Optional[str]
    state: str


class PublishedGraph:
    """观看者视角的公开图 (匿名顶点编号 + 粗化特征 + 未知边标记)。"""

    def __init__(self,
                 vertices: tuple[PublishedVertex, ...],
                 edges: tuple[PublishedEdge, ...],
                 family_id_by_key: dict[str, int]) -> None:
        self._vertices = vertices
        self._edges = edges
        self._family_id_by_key = dict(family_id_by_key)
        pair_rels: dict[tuple[int, int], set[object]] = {}
        unknown_pairs: set[tuple[int, int]] = set()
        for edge in edges:
            key = (edge.source, edge.target)
            if edge.state == STATE_UNKNOWN:
                unknown_pairs.add(key)
            else:
                pair_rels.setdefault(key, set()).add(
                    edge.relation if edge.relation is not None else _NO_RELATION
                )
        self._pair_rels = {k: frozenset(v) for k, v in pair_rels.items()}
        self._unknown_pairs = frozenset(unknown_pairs)

    @property
    def vertices(self) -> tuple[PublishedVertex, ...]:
        return self._vertices

    @property
    def edges(self) -> tuple[PublishedEdge, ...]:
        return self._edges

    @property
    def family_id_by_key(self) -> dict[str, int]:
        return dict(self._family_id_by_key)

    def __len__(self) -> int:
        return len(self._vertices)

    def supports(self, source: int, target: int,
                 relation: Optional[str]) -> bool:
        """公开图位置 (source -> target) 是否能支持片段声称的边。

        未知位置对任何关系声称都兼容; 已知边按关系标签判断, 未标注
        关系的片段边只要求该方向存在任意已知边。
        """
        key = (source, target)
        if key in self._unknown_pairs:
            return True
        rels = self._pair_rels.get(key)
        if not rels:
            return False
        if relation is None:
            return True
        return relation in rels


# ---------------------------------------------------------------------------
# 发布图构建
# ---------------------------------------------------------------------------

def build_published_graph(graph: FamilyGraph,
                          age_levels: tuple[int, ...],
                          hidden_edge_flags: tuple[bool, ...],
                          scheme: AgeScheme) -> PublishedGraph:
    """依据每个顶点的年龄层次和每条边的隐去标志构建公开图。

    匿名编号按内部 person_id 排序后分配, 保证输出确定且不含真实身份。
    家庭键替换为从 1 开始的匿名家庭编号, 仅保留相等关系。
    """
    n = len(graph.people)
    m = len(graph.edges)
    if len(age_levels) != n:
        raise ValueError("age_levels 长度必须与人数一致")
    if len(hidden_edge_flags) != m:
        raise ValueError("hidden_edge_flags 长度必须与边数一致")

    ordered_ids = sorted(graph.person_ids)
    index_of = {pid: idx for idx, pid in enumerate(ordered_ids)}

    family_keys = sorted({
        p.family_key for p in graph.people if p.family_key is not None
    })
    family_id_by_key = {key: idx + 1 for idx, key in enumerate(family_keys)}

    vertices: list[PublishedVertex] = []
    for pid in ordered_ids:
        person = graph.person(pid)
        level_index = age_levels[index_of[pid]]
        if level_index >= scheme.depth:
            raise ValueError("年龄层次超出方案范围")
        band = scheme.band(person.age, level_index)
        family_id = (
            family_id_by_key[person.family_key]
            if person.family_key is not None
            else None
        )
        vertices.append(
            PublishedVertex(
                vertex_index=index_of[pid],
                person_id=pid,
                age_band=band,
                age_level=level_index,
                family_id=family_id,
            )
        )

    edges: list[PublishedEdge] = []
    for edge, hidden in zip(graph.edges, hidden_edge_flags):
        edges.append(
            PublishedEdge(
                source=index_of[edge.source],
                target=index_of[edge.target],
                relation=edge.relation,
                state=STATE_UNKNOWN if hidden else STATE_KNOWN,
            )
        )
    edges.sort(key=lambda e: (e.source, e.target, e.relation or ""))

    return PublishedGraph(tuple(vertices), tuple(edges), family_id_by_key)


# ---------------------------------------------------------------------------
# 片段同构枚举
# ---------------------------------------------------------------------------

def enumerate_embeddings(snippet: Snippet,
                         published: PublishedGraph) -> list[tuple[int, ...]]:
    """枚举片段在公开图中的全部合法单射映射。

    返回列表的每项是按 ``snippet.roles`` 顺序排列的匿名顶点编号元组。
    采用最小剩余候选 (MRV) 回溯, 并在每次赋值时增量检查边与家庭约束。
    """
    roles = snippet.roles
    role_count = len(roles)
    vertex_count = len(published.vertices)
    if role_count > vertex_count:
        return []

    role_index = {role.role_id: i for i, role in enumerate(roles)}
    static_candidates: list[list[int]] = []
    for role in roles:
        candidates = [
            v.vertex_index
            for v in published.vertices
            if bands_compatible(v.age_band, role.age_band)
        ]
        if not candidates:
            return []
        static_candidates.append(candidates)

    # MRV: 先尝试静态候选最少的角色。
    order = sorted(range(role_count), key=lambda i: len(static_candidates[i]))

    assignment: dict[int, int] = {}
    used_vertices: set[int] = set()
    family_assignment: dict[str, int] = {}
    results: list[tuple[int, ...]] = []

    def family_compatible(role, vertex: PublishedVertex) -> bool:
        if role.family_key is None:
            return True
        if vertex.family_id is None:
            return False
        known = family_assignment.get(role.family_key)
        return known is None or known == vertex.family_id

    def edges_compatible(role_idx: int, vertex_idx: int) -> bool:
        role_id = roles[role_idx].role_id
        for src_id, dst_id, relation in snippet.edges:
            if src_id == role_id:
                other_idx = role_index[dst_id]
                if other_idx in assignment and not published.supports(
                    vertex_idx, assignment[other_idx], relation
                ):
                    return False
            elif dst_id == role_id:
                other_idx = role_index[src_id]
                if other_idx in assignment and not published.supports(
                    assignment[other_idx], vertex_idx, relation
                ):
                    return False
        return True

    def backtrack(position: int) -> None:
        if position == role_count:
            results.append(tuple(assignment[i] for i in range(role_count)))
            return
        role_idx = order[position]
        role = roles[role_idx]
        for vertex_idx in static_candidates[role_idx]:
            if vertex_idx in used_vertices:
                continue
            vertex = published.vertices[vertex_idx]
            if not family_compatible(role, vertex):
                continue
            if not edges_compatible(role_idx, vertex_idx):
                continue

            assignment[role_idx] = vertex_idx
            used_vertices.add(vertex_idx)
            registered_family = (
                role.family_key is not None
                and role.family_key not in family_assignment
            )
            if registered_family:
                family_assignment[role.family_key] = vertex.family_id  # type: ignore[index]

            backtrack(position + 1)

            if registered_family:
                del family_assignment[role.family_key]  # type: ignore[arg-type]
            used_vertices.discard(vertex_idx)
            del assignment[role_idx]

    backtrack(0)
    return results


def count_candidates(snippet: Snippet,
                     published: PublishedGraph) -> dict[str, int]:
    """统计片段每个角色在全部合法映射中落到的不同顶点数。"""
    embeddings = enumerate_embeddings(snippet, published)
    counts = {role.role_id: set() for role in snippet.roles}
    for mapping in embeddings:
        for idx, role in enumerate(snippet.roles):
            counts[role.role_id].add(mapping[idx])
    return {role_id: len(vertices) for role_id, vertices in counts.items()}


# ---------------------------------------------------------------------------
# 最小代价发布
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PublishPlan:
    """一次发布检查的结果。

    Attributes:
        feasible: 是否存在满足全部约束的发布方案。
        cost: 方案总代价 (不可行时为 None)。
        published_graph: 公开图 (不可行时为 None)。
        age_levels_by_person: 每个内部角色采用的年龄层次下标。
        hidden_edges: 被隐去、在公开图中标为未知的边。
        candidate_report: 每片段每角色的候选顶点数。
        reason: 不可行原因 (可行时为 None)。
    """

    feasible: bool
    cost: Optional[int]
    published_graph: Optional[PublishedGraph]
    age_levels_by_person: Optional[dict[str, int]]
    hidden_edges: Optional[tuple[KinEdge, ...]]
    candidate_report: Optional[dict[str, dict[str, int]]]
    reason: Optional[str] = None


def _feasibility_report(graph: FamilyGraph,
                        snippets: tuple[Snippet, ...],
                        age_levels: tuple[int, ...],
                        hidden_flags: tuple[bool, ...],
                        scheme: AgeScheme):
    """返回 (是否可行, 候选报告)。同意公开的边被隐去即判不可行。"""
    for edge, hidden in zip(graph.edges, hidden_flags):
        if edge.consent_public and hidden:
            return False, None

    published = build_published_graph(graph, age_levels, hidden_flags, scheme)
    report: dict[str, dict[str, int]] = {}
    for snippet in snippets:
        counts = count_candidates(snippet, published)
        for role in snippet.roles:
            required = role.required_candidates or 0
            # 即使角色没有 k 要求, 它也必须至少能落到一个顶点: 零候选
            # 意味着整段背景在公开图里无任何合法映射。
            if counts[role.role_id] < max(1, required):
                return False, None
        report[snippet.snippet_id] = counts
    return True, report


def minimum_cost_publication(graph: FamilyGraph,
                             snippets: list[Snippet] | tuple[Snippet, ...],
                             scheme: Optional[AgeScheme] = None,
                             edge_hide_cost: int = 3) -> PublishPlan:
    """求总代价最低的公开图。

    代价 = 各顶点年龄粗化层次代价之和 + 隐去边数 × ``edge_hide_cost``。
    优化器在 (年龄层次 × 隐边) 决策树上做深度优先分支限界:
    未决策项先以最粗/可隐去的宽松配置探测上界, 再以最细/全保留的
    严格配置探测下界剪枝。九人规模下决策树可被快速收缩。
    """
    snippets = tuple(snippets)
    if scheme is None:
        scheme = default_age_scheme()
    if edge_hide_cost < 0:
        raise ValueError("edge_hide_cost 不能为负")
    snippet_ids = [s.snippet_id for s in snippets]
    if len(set(snippet_ids)) != len(snippet_ids):
        raise ValueError("片段 snippet_id 必须唯一")

    n = len(graph.people)
    m = len(graph.edges)
    for snippet in snippets:
        if len(snippet.roles) > n:
            return PublishPlan(
                feasible=False, cost=None, published_graph=None,
                age_levels_by_person=None, hidden_edges=None,
                candidate_report=None,
                reason=f"片段 {snippet.snippet_id} 角色数超过图中顶点数",
            )
        for role in snippet.roles:
            required = role.required_candidates or 0
            if required > n:
                return PublishPlan(
                    feasible=False, cost=None, published_graph=None,
                    age_levels_by_person=None, hidden_edges=None,
                    candidate_report=None,
                    reason=(
                        f"角色 {role.role_id} 要求 {required} 个候选, "
                        f"但图中只有 {n} 个顶点"
                    ),
                )

    ordered_ids = sorted(graph.person_ids)
    consent_hidden_allowed = [not edge.consent_public for edge in graph.edges]
    depth = scheme.depth
    costs = scheme.costs()

    def evaluate(levels, hidden):
        return _feasibility_report(graph, snippets, levels, hidden, scheme)

    zero_levels = tuple([0] * n)
    all_visible = tuple([False] * m)
    root_ok, _ = evaluate(zero_levels, all_visible)
    if not root_ok and not _permissive_feasible(
        graph, snippets, scheme, consent_hidden_allowed
    ):
        return PublishPlan(
            feasible=False, cost=None, published_graph=None,
            age_levels_by_person=None, hidden_edges=None,
            candidate_report=None,
            reason="即使隐去全部可隐边并采用最粗年龄层次, 仍有角色候选不足",
        )

    best: Optional[dict] = None
    levels = [0] * n
    hidden = [False] * m
    total_decisions = n + m

    def current_lower_bound(decided: int) -> int:
        # 顶点决策在前 (位置 0..n-1), 边决策在后 (位置 n..n+m-1)。
        bound = sum(costs[levels[i]] for i in range(min(decided, n)))
        edge_decided = max(0, decided - n)
        bound += edge_hide_cost * sum(hidden[:edge_decided])
        return bound

    def restrictive_feasible() -> bool:
        full_levels = tuple(levels)
        full_hidden = tuple(hidden)
        ok, _ = evaluate(full_levels, full_hidden)
        return ok

    def permissive_feasible(decided: int) -> bool:
        full_levels = tuple(
            levels[i] if i < decided else depth - 1 for i in range(n)
        )
        full_hidden = tuple(
            hidden[j] if n + j < decided else consent_hidden_allowed[j]
            for j in range(m)
        )
        ok, _ = evaluate(full_levels, full_hidden)
        return ok

    def record(decided: int) -> None:
        nonlocal best
        full_levels = tuple(levels)
        full_hidden = tuple(hidden)
        ok, report = evaluate(full_levels, full_hidden)
        if not ok:  # 防御性检查, 理论上不会触发。
            return
        cost = sum(costs[lv] for lv in full_levels) + edge_hide_cost * sum(full_hidden)
        if best is None or cost < best["cost"]:
            best = {
                "cost": cost,
                "levels": full_levels,
                "hidden": full_hidden,
                "report": report,
            }

    def search(decided: int) -> None:
        nonlocal best
        if best is not None and current_lower_bound(decided) >= best["cost"]:
            return
        if restrictive_feasible():
            # 未决策项全部保持最省 (精确年龄 / 边可见) 即可行, 整支剪枝。
            record(decided)
            return
        if decided == total_decisions:
            return
        if not permissive_feasible(decided):
            return

        if decided < n:
            vertex_idx = decided
            for level_index in range(depth):  # 代价从低到高
                levels[vertex_idx] = level_index
                search(decided + 1)
        else:
            edge_idx = decided - n
            # 先保留边 (代价 0), 再考虑隐去。
            hidden[edge_idx] = False
            search(decided + 1)
            if consent_hidden_allowed[edge_idx]:
                hidden[edge_idx] = True
                search(decided + 1)
                hidden[edge_idx] = False

    search(0)

    if best is None:
        return PublishPlan(
            feasible=False, cost=None, published_graph=None,
            age_levels_by_person=None, hidden_edges=None,
            candidate_report=None,
            reason="分支限界搜索未找到可行方案",
        )

    published = build_published_graph(
        graph, best["levels"], best["hidden"], scheme
    )
    return PublishPlan(
        feasible=True,
        cost=best["cost"],
        published_graph=published,
        age_levels_by_person={
            pid: best["levels"][idx] for idx, pid in enumerate(ordered_ids)
        },
        hidden_edges=tuple(
            edge for edge, flag in zip(graph.edges, best["hidden"]) if flag
        ),
        candidate_report=best["report"],
    )


def _permissive_feasible(graph: FamilyGraph,
                         snippets: tuple[Snippet, ...],
                         scheme: AgeScheme,
                         consent_hidden_allowed: list[bool]) -> bool:
    """根节点宽松探测: 最粗年龄 + 隐去所有非同意边。"""
    n = len(graph.people)
    m = len(graph.edges)
    levels = tuple([scheme.depth - 1] * n)
    hidden = tuple([allowed for allowed in consent_hidden_allowed])
    ok, _ = _feasibility_report(graph, snippets, levels, hidden, scheme)
    return ok
