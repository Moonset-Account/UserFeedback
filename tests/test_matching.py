"""片段同构枚举的单元测试: 单射、边方向、家庭相等、未知边、同名角色。"""

import unittest

from family_privacy.model import FamilyGraph, KinEdge, Person, Role, Snippet
from family_privacy.publish import (
    STATE_KNOWN,
    STATE_UNKNOWN,
    build_published_graph,
    count_candidates,
    enumerate_embeddings,
)
from family_privacy.age import default_age_scheme

SCHEME = default_age_scheme()


def exact_view(graph: FamilyGraph, hidden=()):
    hidden_flags = tuple(hidden) if hidden else tuple([False] * len(graph.edges))
    return build_published_graph(
        graph,
        tuple([0] * len(graph.people)),
        hidden_flags,
        SCHEME,
    )


class BasicEmbeddingTests(unittest.TestCase):
    def setUp(self):
        people = (
            Person("a", 40, "f1"),
            Person("b", 10, "f1"),
            Person("c", 10, "f1"),
        )
        edges = (
            KinEdge("a", "b", "parent"),
            KinEdge("a", "c", "parent"),
        )
        self.graph = FamilyGraph(people, edges)
        self.view = exact_view(self.graph)

    def test_age_compatible_embedding(self):
        snippet = Snippet(
            "s1",
            (Role("g", (35, 45)), Role("k", (8, 12))),
            (("g", "k", "parent"),),
        )
        embeddings = enumerate_embeddings(snippet, self.view)
        # 家长只能是 a(索引 0), 孩子可以是 b(1) 或 c(2)。
        self.assertEqual(sorted(embeddings), [(0, 1), (0, 2)])

    def test_age_band_excludes_vertex(self):
        snippet = Snippet("s2", (Role("g", (50, 60)),))
        self.assertEqual(enumerate_embeddings(snippet, self.view), [])

    def test_injective_mapping_never_reuses_vertex(self):
        # 两个同龄孩子角色必须落到不同顶点, 不能共用一个人。
        snippet = Snippet(
            "s3",
            (Role("k1", (8, 12)), Role("k2", (8, 12))),
        )
        embeddings = enumerate_embeddings(snippet, self.view)
        self.assertEqual(sorted(embeddings), [(1, 2), (2, 1)])
        for mapping in embeddings:
            self.assertEqual(len(set(mapping)), len(mapping))

    def test_snippet_larger_than_graph(self):
        roles = tuple(Role(f"r{i}", (0, 100)) for i in range(4))
        snippet = Snippet("big", roles)
        self.assertEqual(enumerate_embeddings(snippet, self.view), [])


class EdgeDirectionTests(unittest.TestCase):
    def test_reverse_direction_does_not_match(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10)),
            (KinEdge("a", "b", "parent"),),
        )
        view = exact_view(graph)
        forward = Snippet("f", (Role("p", (30, 50)), Role("c", (5, 15))),
                          (("p", "c", "parent"),))
        reverse = Snippet("r", (Role("p", (30, 50)), Role("c", (5, 15))),
                          (("c", "p", "parent"),))
        self.assertEqual(len(enumerate_embeddings(forward, view)), 1)
        self.assertEqual(enumerate_embeddings(reverse, view), [])

    def test_relation_label_mismatch_excludes(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10)),
            (KinEdge("a", "b", "parent"),),
        )
        view = exact_view(graph)
        unlabeled = Snippet("u", (Role("p", (30, 50)), Role("c", (5, 15))),
                            (("p", "c", None),))
        wrong = Snippet("w", (Role("p", (30, 50)), Role("c", (5, 15))),
                        (("p", "c", "guardian"),))
        self.assertEqual(len(enumerate_embeddings(unlabeled, view)), 1)
        self.assertEqual(enumerate_embeddings(wrong, view), [])

    def test_no_edge_position_excludes(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10), Person("c", 10)),
            (KinEdge("a", "b", "parent"),),
        )
        view = exact_view(graph)
        # a -> c 是已知无边, 不能满足片段。
        snippet = Snippet("n", (Role("p", (30, 50)), Role("c", (5, 15))),
                          (("p", "c", "parent"),))
        embeddings = enumerate_embeddings(snippet, view)
        self.assertEqual(embeddings, [(0, 1)])


class UnknownEdgeTests(unittest.TestCase):
    def test_hidden_edge_marked_unknown_and_still_supports_claim(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10)),
            (KinEdge("a", "b", "parent", consent_public=False),),
        )
        view = exact_view(graph, hidden=(True,))
        edge = view.edges[0]
        self.assertEqual(edge.state, STATE_UNKNOWN)
        self.assertTrue(view.supports(0, 1, "parent"))
        self.assertTrue(view.supports(0, 1, "anything"))
        snippet = Snippet("u", (Role("p", (30, 50)), Role("c", (5, 15))),
                          (("p", "c", "parent"),))
        self.assertEqual(len(enumerate_embeddings(snippet, view)), 1)

    def test_unknown_does_not_create_edge_between_unrelated_pair(self):
        graph = FamilyGraph(
            (Person("a", 40), Person("b", 10), Person("c", 10)),
            (KinEdge("a", "b", "parent", consent_public=False),),
        )
        view = exact_view(graph, hidden=(True,))
        # 未知只标记真实存在过的 a->b; a->c 仍是已知无边。
        self.assertTrue(view.supports(0, 1, "parent"))
        self.assertFalse(view.supports(0, 2, "parent"))


class FamilyEqualityTests(unittest.TestCase):
    def test_same_family_key_must_share_anonymous_family(self):
        graph = FamilyGraph(
            (
                Person("a", 40, "f1"),
                Person("b", 10, "f1"),
                Person("c", 10, "f2"),
            ),
            (),
        )
        view = exact_view(graph)
        snippet = Snippet(
            "fam",
            (
                Role("r1", (5, 50), family_key="g"),
                Role("r2", (5, 50), family_key="g"),
            ),
        )
        embeddings = enumerate_embeddings(snippet, view)
        for mapping in embeddings:
            fam = {view.vertices[idx].family_id for idx in mapping}
            self.assertEqual(len(fam), 1)
        # 同家庭的顶点对只有 (a,b) 与 (b,a); c 属于 f2 不能参与。
        self.assertEqual(sorted(embeddings), [(0, 1), (1, 0)])

    def test_different_family_keys_land_in_different_families(self):
        graph = FamilyGraph(
            (
                Person("a", 40, "f1"),
                Person("b", 40, "f2"),
                Person("c", 40, None),
            ),
            (),
        )
        view = exact_view(graph)
        snippet = Snippet(
            "fam2",
            (
                Role("r1", (30, 50), family_key="g1"),
                Role("r2", (30, 50), family_key="g2"),
            ),
        )
        embeddings = enumerate_embeddings(snippet, view)
        # 无家庭顶点 c 不能承载带家庭键的角色。
        for mapping in embeddings:
            self.assertNotIn(2, mapping)
            f1 = view.vertices[mapping[0]].family_id
            f2 = view.vertices[mapping[1]].family_id
            self.assertNotEqual(f1, f2)
        self.assertEqual(sorted(embeddings), [(0, 1), (1, 0)])

    def test_family_keys_anonymized_but_equality_kept(self):
        graph = FamilyGraph(
            (Person("a", 40, "real-key"), Person("b", 10, "real-key")),
            (),
        )
        view = exact_view(graph)
        # 原始键只出现在内部映射表里, 顶点只携带匿名整数家庭编号。
        self.assertEqual(view.family_id_by_key, {"real-key": 1})
        self.assertEqual({v.family_id for v in view.vertices}, {1})
        self.assertTrue(
            all(isinstance(v.family_id, int) for v in view.vertices)
        )


class SameNameTests(unittest.TestCase):
    def test_same_name_distinct_people_are_distinct_vertices(self):
        graph = FamilyGraph(
            (
                Person("p1", 20, name="Jordan"),
                Person("p2", 20, name="Jordan"),
            ),
            (),
        )
        view = exact_view(graph)
        snippet = Snippet(
            "names",
            (Role("r1", (15, 25)), Role("r2", (15, 25))),
        )
        embeddings = enumerate_embeddings(snippet, view)
        # 同名两人不能被当成同一人: 单射仍要求两个不同顶点。
        self.assertEqual(sorted(embeddings), [(0, 1), (1, 0)])
        # 名字不进入发布顶点数据。
        for vertex in view.vertices:
            self.assertFalse(hasattr(vertex, "name"))


class InterleavedConstraintTests(unittest.TestCase):
    def test_family_edge_and_age_constraints_enforced_in_one_mapping(self):
        # 两个家庭各有一对父子; 片段同时携带家庭键、有向边和窄年龄区间。
        graph = FamilyGraph(
            (
                Person("dad1", 40, "f1"),
                Person("kid1", 10, "f1"),
                Person("dad2", 40, "f2"),
                Person("kid2", 10, "f2"),
            ),
            (
                KinEdge("dad1", "kid1", "parent"),
                KinEdge("dad2", "kid2", "parent"),
            ),
        )
        view = exact_view(graph)
        snippet = Snippet(
            "interleaved",
            (
                Role("dad", (35, 45), family_key="g"),
                Role("kid", (8, 12), family_key="g"),
            ),
            (("dad", "kid", "parent"),),
        )
        embeddings = enumerate_embeddings(snippet, view)
        # 匿名编号按 person_id 排序: dad1=0, dad2=1, kid1=2, kid2=3。
        # 两个家庭各给出一个映射, 且父子必须来自同一匿名家庭。
        self.assertEqual(sorted(embeddings), [(0, 2), (1, 3)])

    def test_age_change_breaks_interleaved_mapping_but_family_alone_does_not(self):
        graph = FamilyGraph(
            (
                Person("dad1", 40, "f1"),
                Person("kid1", 10, "f1"),
                Person("dad2", 40, "f2"),
                Person("kid2", 30, "f2"),  # 第二个家庭的"孩子"其实是成年人
            ),
            (
                KinEdge("dad1", "kid1", "parent"),
                KinEdge("dad2", "kid2", "parent"),
            ),
        )
        view = exact_view(graph)
        snippet = Snippet(
            "interleaved2",
            (
                Role("dad", (35, 45), family_key="g"),
                Role("kid", (8, 12), family_key="g"),
            ),
            (("dad", "kid", "parent"),),
        )
        # 家庭和边结构在两个家庭同构, 是年龄区间把第二个映射排除掉。
        # 排序后 dad1=0, kid1=2 是唯一合法的同家庭父子对。
        self.assertEqual(enumerate_embeddings(snippet, view), [(0, 2)])


class CandidateCountTests(unittest.TestCase):
    def test_count_candidates_uses_distinct_vertices(self):
        graph = FamilyGraph(
            (
                Person("a", 40),
                Person("b", 10),
                Person("c", 10),
            ),
            (KinEdge("a", "b", "parent"), KinEdge("a", "c", "parent")),
        )
        view = exact_view(graph)
        snippet = Snippet(
            "s",
            (Role("g", (35, 45)), Role("k", (8, 12))),
            (("g", "k", "parent"),),
        )
        counts = count_candidates(snippet, view)
        self.assertEqual(counts, {"g": 1, "k": 2})


if __name__ == "__main__":
    unittest.main()
