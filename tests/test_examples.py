"""题面附带样例的测试: 局部邻居数足够但全图唯一映射。"""

import unittest

from family_privacy.age import default_age_scheme
from family_privacy.examples import (
    P_A,
    P_D,
    build_demo_graph,
    build_demo_snippet,
    local_neighbor_demo,
)
from family_privacy.publish import (
    build_published_graph,
    count_candidates,
    enumerate_embeddings,
)


class LocalNeighborDemoTests(unittest.TestCase):
    def setUp(self):
        self.demo = local_neighbor_demo()

    def test_graph_within_nine_people_limit(self):
        self.assertLessEqual(len(self.demo.graph.people), 9)

    def test_local_degrees_sufficient_but_global_mapping_unique(self):
        # 朴素的局部邻居数检查: A 与 D 的出度同为 2, 满足 k=2 的表象。
        self.assertEqual(self.demo.local_out_degree[P_A], 2)
        self.assertEqual(self.demo.local_out_degree[P_D], 2)

        # 完整片段在精确年龄下只容许唯一的家长映射。
        exact_guards = {mapping[0] for mapping in self.demo.exact_age_embeddings}
        self.assertEqual(len(exact_guards), 1)
        # 仍有两个映射, 但它们只在两个孩子角色之间互换顶点。
        self.assertEqual(len(self.demo.exact_age_embeddings), 2)

    def test_coarsening_creates_second_guardian_candidate(self):
        plan = self.demo.plan
        self.assertTrue(plan.feasible)
        # 最小代价方案只粗化那名 12 岁孩子的年龄, 不隐任何边。
        self.assertEqual(plan.cost, 1)
        self.assertEqual(plan.hidden_edges, ())

        published = plan.published_graph
        embeddings = enumerate_embeddings(self.demo.snippet, published)
        guards = {mapping[0] for mapping in embeddings}
        self.assertEqual(len(guards), 2)

        counts = count_candidates(self.demo.snippet, published)
        for role in self.demo.snippet.roles:
            self.assertGreaterEqual(
                counts[role.role_id], role.required_candidates
            )
        self.assertEqual(counts["guardian"], 2)

    def test_consent_edges_remain_visible_in_demo_plan(self):
        for edge in self.demo.plan.published_graph.edges:
            self.assertEqual(edge.state, "known")

    def test_exact_view_violates_required_candidates(self):
        # 精确年龄视图本身不满足 k=2, 证明检查确实需要全局片段枚举。
        graph = build_demo_graph()
        snippet = build_demo_snippet()
        exact = build_published_graph(
            graph,
            tuple([0] * len(graph.people)),
            tuple([False] * len(graph.edges)),
            default_age_scheme(),
        )
        counts = count_candidates(snippet, exact)
        self.assertEqual(counts["guardian"], 1)
        self.assertLess(counts["guardian"], 2)

    def test_age_band_of_coarsened_vertex_intersects_snippet(self):
        scheme = default_age_scheme()
        # 12 岁在 5 年粗化层变成 10-14, 与片段的 13-16 相交。
        self.assertEqual(scheme.band(12, 1), (10, 14))
        exact_band = scheme.band(12, 0)
        self.assertEqual(exact_band, (12, 12))


if __name__ == "__main__":
    unittest.main()
