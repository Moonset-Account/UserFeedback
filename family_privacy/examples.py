"""演示用合成样例: 局部邻居数足够, 全图片段却只容许唯一映射。

场景
----
一张七人的虚构两代家庭图。两个保护角色 A 和 D 各自都有两名子女,
即局部邻居 (出边) 数量达到 k=2; 仅凭"有几个邻居"的朴素检查会认为
他们已被充分混淆。但把完整片段 (含年龄区间和全部有向边) 放到整张图
里做同构枚举时, 精确年龄下只有唯一的家长映射能成立 (家庭相等关系
本身的约束由测试套件的独立用例覆盖)。

只有按层次粗化年龄, 让不匹配的年幼孩子进入片段年龄区间后, 第二个映射
才会出现, 候选数才真正达到 2。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import FamilyGraph, KinEdge, Person, Role, Snippet
from .publish import PublishPlan, minimum_cost_publication

# 匿名化前的内部角色标识; 名字仅作演示标签, 不参与任何匹配。
P_A = "A"
P_B = "B"
P_C = "C"
P_D = "D"
P_E = "E"
P_F = "F"
P_G = "G"


@dataclass(frozen=True)
class LocalNeighborDemo:
    """局部邻居样例的打包结果。"""

    graph: FamilyGraph
    snippet: Snippet
    target_role_ids: tuple[str, ...]
    local_out_degree: dict[str, int]
    exact_age_embeddings: list[tuple[int, ...]]
    plan: PublishPlan


def build_demo_graph() -> FamilyGraph:
    """构造七人两代家庭图。

    家庭 f1: A(40) 与 B(39) 的孩子是 C(14) 与 F(16);
    家庭 f2: D(41) 与 E(38) 的孩子是 G(12) 与 F(16, 跨家庭亲属关系,
    该边未获同意公开, 因此必要时可以隐去)。
    A、D 都有两条 parent 出边, 局部邻居数同为 2; 但 A 的两个孩子都在
    13-16 岁, 而 D 只有 F(16) 一个青少年孩子, 另一个孩子 G(12) 不匹配。
    仅凭邻居数会认为 A、D 无法区分, 完整片段在精确年龄下却只容许唯一
    的家长映射。粗化 G 的年龄 (5 年带 10-14) 后, D 才成为第二个候选。
    """
    people = (
        Person(person_id=P_A, age=40, family_key="f1", name="Avery"),
        Person(person_id=P_B, age=39, family_key="f1", name="Blake"),
        Person(person_id=P_C, age=14, family_key="f1", name="Casey"),
        Person(person_id=P_D, age=41, family_key="f2", name="Drew"),
        Person(person_id=P_E, age=38, family_key="f2", name="Emery"),
        Person(person_id=P_F, age=16, family_key="f1", name="Finley"),
        Person(person_id=P_G, age=12, family_key="f2", name="Gray"),
    )
    edges = (
        KinEdge(source=P_A, target=P_C, relation="parent", consent_public=True),
        KinEdge(source=P_A, target=P_F, relation="parent", consent_public=True),
        KinEdge(source=P_B, target=P_C, relation="parent", consent_public=True),
        KinEdge(source=P_D, target=P_G, relation="parent", consent_public=True),
        KinEdge(source=P_D, target=P_F, relation="parent", consent_public=False),
        KinEdge(source=P_E, target=P_G, relation="parent", consent_public=True),
    )
    return FamilyGraph(people, edges)


def build_demo_snippet() -> Snippet:
    """背景片段: 一名 35-45 岁的家长与两名 13-16 岁的孩子。

    片段刻意不声明家庭键, 以隔离"局部邻居数"与"全局年龄/边结构"两个
    因素; 家庭相等关系的约束由测试套件中的独立用例覆盖。
    """
    roles = (
        Role(role_id="guardian", age_band=(35, 45), family_key=None,
             required_candidates=2),
        Role(role_id="child_one", age_band=(13, 16), family_key=None,
             required_candidates=2),
        Role(role_id="child_two", age_band=(13, 16), family_key=None,
             required_candidates=2),
    )
    edges = (
        ("guardian", "child_one", "parent"),
        ("guardian", "child_two", "parent"),
    )
    return Snippet(snippet_id="local-neighbor-demo", roles=roles, edges=edges)


def local_neighbor_demo(edge_hide_cost: int = 3) -> LocalNeighborDemo:
    """构建样例并分别给出精确年龄下的唯一映射与优化后的发布方案。"""
    from .age import default_age_scheme
    from .publish import build_published_graph, enumerate_embeddings

    graph = build_demo_graph()
    snippet = build_demo_snippet()

    exact_view = build_published_graph(
        graph,
        age_levels=tuple([0] * len(graph.people)),
        hidden_edge_flags=tuple([False] * len(graph.edges)),
        scheme=default_age_scheme(),
    )
    exact_embeddings = enumerate_embeddings(snippet, exact_view)

    plan = minimum_cost_publication(
        graph, (snippet,), default_age_scheme(), edge_hide_cost=edge_hide_cost
    )

    out_degree: dict[str, int] = {}
    for person in graph.people:
        out_degree[person.person_id] = sum(
            1 for edge in graph.edges if edge.source == person.person_id
        )

    return LocalNeighborDemo(
        graph=graph,
        snippet=snippet,
        target_role_ids=("guardian",),
        local_out_degree=out_degree,
        exact_age_embeddings=exact_embeddings,
        plan=plan,
    )
