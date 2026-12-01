"""最小代价发布优化器的单元测试。"""

import unittest

from family_privacy.age import default_age_scheme
from family_privacy.model import (
    MAX_PEOPLE,
    FamilyGraph,
    KinEdge,
    Person,
    Role,
    Snippet,
)
from family_privacy.publish import (
    STATE_KNOWN,
    STATE_UNKNOWN,
    enumerate_embeddings,
    minimum_cost_publication,
)

SCHEME = default_age_scheme()
EDGE_HIDE_COST = 3


class CostOptimizationTests(unittest.TestCase):
    def _graph(self):
        # 两名同龄成年人: 精确年龄下彼此可区分度足够时零代价发布。
        return FamilyGraph(
            (Person("a", 40), Person("b", 41)),
            (),
        )

    def test_zero_cost_plan_when_already_anonymous(self):
        snippet = Snippet(
            "s",
            (Role("r", (35, 45), required_candidates=2),),
        )
        plan = minimum_cost_publication(
            self._graph(), (snippet,), SCHEME, EDGE_HIDE_COST
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.cost, 0)
        self.assertEqual(plan.hidden_edges, ())
        self.assertEqual(set(plan.age_levels_by_person.values()), {0})

    def test_age_coarsening_cheaper_than_hiding_edges(self):
        graph = FamilyGraph(
            (
                Person("a", 40),
                Person("b", 12),  # 精确年龄落在 (13,16) 之外
            ),
            (KinEdge("a", "b", "parent", consent_public=True),),
        )
        snippet = Snippet(
            "s",
            (
                Role("g", (35, 45), required_candidates=1),
                Role("k", (13, 16), required_candidates=1),
            ),
            (("g", "k", "parent"),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertTrue(plan.feasible)
        # 同意边必须可见, 只能粗化 b 的年龄; 5 年带代价 1 小于隐边代价 3。
        self.assertEqual(plan.hidden_edges, ())
        self.assertEqual(plan.age_levels_by_person["b"], 1)
        self.assertEqual(plan.cost, 1)
        published_edge = plan.published_graph.edges[0]
        self.assertEqual(published_edge.state, STATE_KNOWN)

    def test_edge_hiding_used_when_needed_and_cheaper_path(self):
        graph = FamilyGraph(
            (
                Person("a", 40),
                Person("b", 10),
                Person("c", 10),
            ),
            (
                KinEdge("a", "b", "parent", consent_public=False),
                KinEdge("a", "c", "parent", consent_public=False),
            ),
        )
        # 片段要求家长落到 b: b 与 c 完全对称, 粗化年龄无法区分, 只有把
        # a -> c 隐成"未知"之外仍不够——这里利用关系标签: 片段声称一条
        # guardian 边, 两条已知边都是 parent, 必须隐去一条后由未知位置承载。
        snippet = Snippet(
            "s",
            (
                Role("g", (35, 45), required_candidates=1),
                Role("k", (8, 12), required_candidates=1),
            ),
            (("g", "k", "guardian"),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.hidden_edges), 1)
        self.assertEqual(plan.cost, EDGE_HIDE_COST)
        states = {e.state for e in plan.published_graph.edges}
        self.assertEqual(states, {STATE_KNOWN, STATE_UNKNOWN})


class ConsentTests(unittest.TestCase):
    def test_consent_edge_cannot_be_hidden_and_infeasible(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10)),
            (KinEdge("a", "b", "parent", consent_public=True),),
        )
        # 片段在 y->x 位置声称 guardian 关系, 唯一有边的位置是 a->b。
        # 角色年龄用全寿命通配, 只由边方向与关系标签约束。
        # 该边是 parent 且已获同意公开: 既不能隐去后以"未知"承载, 年龄
        # 粗化也改变不了关系标签, 因此任何发布决策都不可行。
        snippet = Snippet(
            "s",
            (Role("x", (0, 150)), Role("y", (0, 150))),
            (("y", "x", "guardian"),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertFalse(plan.feasible)
        self.assertIsNotNone(plan.reason)
        self.assertIsNone(plan.published_graph)

    def test_same_claim_becomes_feasible_without_consent_protection(self):
        # 对照: 同样的 guardian 声称, 若边未获同意, 隐成未知即可满足。
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10)),
            (KinEdge("a", "b", "parent", consent_public=False),),
        )
        snippet = Snippet(
            "s",
            (Role("x", (0, 150)), Role("y", (0, 150))),
            (("y", "x", "guardian"),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.hidden_edges), 1)
        self.assertEqual(plan.published_graph.edges[0].state, STATE_UNKNOWN)

    def test_consent_facts_visible_in_every_returned_plan(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10), Person("c", 10)),
            (
                KinEdge("a", "b", "parent", consent_public=True),
                KinEdge("a", "c", "parent", consent_public=False),
            ),
        )
        snippet = Snippet(
            "s",
            (
                Role("g", (35, 45), required_candidates=1),
                Role("k", (8, 12), required_candidates=1),
            ),
            (("g", "k", "parent"),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertTrue(plan.feasible)
        consent_states = {
            (e.source, e.target): e.state
            for e in plan.published_graph.edges
        }
        # 匿名编号按 person_id 排序: a=0, b=1, c=2。
        self.assertEqual(consent_states[(0, 1)], STATE_KNOWN)


class IndependentSnippetTests(unittest.TestCase):
    def test_snippets_evaluated_independently(self):
        graph = FamilyGraph(
            (
                Person("a", 40),
                Person("b", 41),
                Person("c", 12),
            ),
            (),
        )
        # 片段 1 只关心成年人, 零代价; 片段 2 关心 13-16 岁孩子, 需要粗化 c。
        snippet_one = Snippet(
            "one",
            (Role("adult", (35, 45), required_candidates=2),),
        )
        snippet_two = Snippet(
            "two",
            (Role("teen", (13, 16), required_candidates=1),),
        )
        plan = minimum_cost_publication(
            graph, (snippet_one, snippet_two), SCHEME, EDGE_HIDE_COST
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.candidate_report["one"]["adult"], 2)
        self.assertEqual(plan.candidate_report["two"]["teen"], 1)
        self.assertEqual(plan.age_levels_by_person["c"], 1)
        self.assertEqual(plan.cost, 1)

    def test_duplicate_snippet_ids_rejected(self):
        graph = FamilyGraph((Person("a", 40),), ())
        snippet = Snippet("dup", (Role("r", (0, 100)),))
        with self.assertRaises(ValueError):
            minimum_cost_publication(graph, (snippet, snippet), SCHEME)


class StructuralLimitTests(unittest.TestCase):
    def test_k_larger_than_vertex_count_infeasible(self):
        graph = FamilyGraph((Person("a", 40), Person("b", 41)), ())
        snippet = Snippet(
            "s",
            (Role("r", (35, 45), required_candidates=3),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertFalse(plan.feasible)

    def test_nine_vertex_optimization_completes(self):
        people = tuple(Person(f"p{i}", 20 + i) for i in range(MAX_PEOPLE))
        edges = tuple(
            KinEdge(f"p{i}", f"p{i + 1}", "parent")
            for i in range(MAX_PEOPLE - 1)
        )
        graph = FamilyGraph(people, edges)
        snippet = Snippet(
            "s",
            (Role("r", (0, 150), required_candidates=MAX_PEOPLE),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.published_graph.vertices), MAX_PEOPLE)
        # 全寿命粗化后所有顶点兼容, 候选数应为 9。
        self.assertEqual(
            plan.candidate_report["s"]["r"], MAX_PEOPLE
        )

    def test_snippet_role_count_over_graph_size_short_circuits(self):
        graph = FamilyGraph((Person("a", 40),), ())
        snippet = Snippet(
            "s",
            (Role("r1", (0, 100)), Role("r2", (0, 100))),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertFalse(plan.feasible)


class OutputShapeTests(unittest.TestCase):
    def test_published_graph_uses_anonymous_indices_and_bands(self):
        graph = FamilyGraph(
            (
                Person("zeta", 42, "fam-x"),
                Person("alpha", 12, "fam-x"),
            ),
            (KinEdge("zeta", "alpha", "parent"),),
        )
        snippet = Snippet("s", (Role("r", (12, 16), required_candidates=1),))
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        self.assertTrue(plan.feasible)
        indices = sorted(v.vertex_index for v in plan.published_graph.vertices)
        self.assertEqual(indices, [0, 1])
        by_person = {v.person_id: v for v in plan.published_graph.vertices}
        # 按 person_id 排序: alpha -> 0, zeta -> 1。
        self.assertEqual(by_person["alpha"].vertex_index, 0)
        self.assertEqual(by_person["zeta"].vertex_index, 1)
        # alpha(12) 精确年龄本就兼容 (12,16), 零代价即可, 不被粗化。
        self.assertEqual(by_person["alpha"].age_band, (12, 12))
        self.assertEqual(by_person["alpha"].age_level, 0)
        # 匿名家庭编号是整数, 不泄漏原始键。
        self.assertEqual(by_person["alpha"].family_id, 1)
        self.assertEqual(by_person["zeta"].family_id, 1)

    def test_report_matches_direct_enumeration(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 40), Person("c", 9)),
            (),
        )
        snippet = Snippet(
            "s",
            (Role("r", (35, 45), required_candidates=2),),
        )
        plan = minimum_cost_publication(graph, (snippet,), SCHEME, EDGE_HIDE_COST)
        direct = enumerate_embeddings(snippet, plan.published_graph)
        self.assertEqual(plan.candidate_report["s"]["r"], len(direct))


if __name__ == "__main__":
    unittest.main()
