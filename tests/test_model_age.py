"""输入模型与年龄粗化的单元测试。"""

import unittest

from family_privacy.age import (
    AgeScheme,
    bands_compatible,
    default_age_scheme,
)
from family_privacy.model import (
    MAX_PEOPLE,
    FamilyGraph,
    KinEdge,
    Person,
    Role,
    Snippet,
)


class PersonModelTests(unittest.TestCase):
    def test_valid_person_defaults(self):
        person = Person(person_id="p1", age=30)
        self.assertEqual(person.family_key, None)
        self.assertEqual(person.name, None)

    def test_rejects_empty_id_and_bad_age(self):
        with self.assertRaises(ValueError):
            Person(person_id="", age=30)
        with self.assertRaises(ValueError):
            Person(person_id="p1", age=-1)
        with self.assertRaises(ValueError):
            Person(person_id="p1", age=151)

    def test_rejects_bool_age(self):
        # bool 是 int 的子类, 必须显式拒绝。
        with self.assertRaises(ValueError):
            Person(person_id="p1", age=True)  # type: ignore[arg-type]


class FamilyGraphTests(unittest.TestCase):
    def _people(self, count):
        return tuple(Person(person_id=f"p{i}", age=20 + i) for i in range(count))

    def test_duplicate_person_ids_rejected(self):
        people = (Person("p", 20), Person("p", 30))
        with self.assertRaises(ValueError):
            FamilyGraph(people, ())

    def test_empty_graph_rejected(self):
        with self.assertRaises(ValueError):
            FamilyGraph((), ())

    def test_nine_people_accepted_ten_rejected(self):
        FamilyGraph(self._people(MAX_PEOPLE), ())  # 九人是题面上限
        with self.assertRaises(ValueError):
            FamilyGraph(self._people(MAX_PEOPLE + 1), ())

    def test_self_loop_and_dangling_edge_rejected(self):
        people = self._people(2)
        with self.assertRaises(ValueError):
            FamilyGraph(people, (KinEdge("p0", "p0"),))
        with self.assertRaises(ValueError):
            FamilyGraph(people, (KinEdge("p0", "missing"),))

    def test_duplicate_edge_rejected(self):
        people = self._people(2)
        edges = (KinEdge("p0", "p1", "parent"), KinEdge("p0", "p1", "parent"))
        with self.assertRaises(ValueError):
            FamilyGraph(people, edges)

    def test_same_pair_different_relation_accepted(self):
        people = self._people(2)
        edges = (KinEdge("p0", "p1", "parent"), KinEdge("p0", "p1", "guardian"))
        graph = FamilyGraph(people, edges)
        self.assertEqual(len(graph.edges), 2)


class SnippetTests(unittest.TestCase):
    def test_rejects_duplicate_role_ids(self):
        roles = (
            Role("r", (0, 10)),
            Role("r", (0, 10)),
        )
        with self.assertRaises(ValueError):
            Snippet("s", roles)

    def test_rejects_edge_to_unknown_role_and_self_loop(self):
        roles = (Role("r1", (0, 10)), Role("r2", (0, 10)))
        with self.assertRaises(ValueError):
            Snippet("s", roles, (("r1", "ghost", None),))
        with self.assertRaises(ValueError):
            Snippet("s", roles, (("r1", "r1", None),))

    def test_rejects_inverted_band_and_bad_k(self):
        with self.assertRaises(ValueError):
            Role("r", (10, 5))
        with self.assertRaises(ValueError):
            Role("r", (0, 5), required_candidates=-1)
        # k=0 与 None 都表示不约束候选数。
        self.assertEqual(Role("r", (0, 5), required_candidates=0).required_candidates, 0)


class AgeSchemeTests(unittest.TestCase):
    def test_default_scheme_bands(self):
        scheme = default_age_scheme()
        self.assertEqual(scheme.depth, 5)
        self.assertEqual(scheme.band(42, 0), (42, 42))
        self.assertEqual(scheme.band(42, 1), (40, 44))
        self.assertEqual(scheme.band(42, 2), (40, 49))
        self.assertEqual(scheme.band(42, 3), (18, 64))
        self.assertEqual(scheme.band(42, 4), (0, 150))
        # 边界年龄落在正确的粗化桶里。
        self.assertEqual(scheme.band(17, 3), (0, 17))
        self.assertEqual(scheme.band(65, 3), (65, 150))

    def test_costs_non_decreasing_and_non_negative(self):
        costs = default_age_scheme().costs()
        self.assertEqual(costs[0], 0)
        self.assertTrue(all(costs[i] <= costs[i + 1] for i in range(len(costs) - 1)))

    def test_custom_scheme_level_validation(self):
        with self.assertRaises(ValueError):
            AgeScheme(())
        with self.assertRaises(ValueError):
            AgeScheme(
                (
                    # 编号不从 0 连续开始。
                    default_age_scheme().level(1),
                    default_age_scheme().level(2),
                )
            )

    def test_bands_compatible_intersection_semantics(self):
        self.assertTrue(bands_compatible((10, 14), (13, 16)))
        self.assertTrue(bands_compatible((14, 14), (14, 14)))
        self.assertFalse(bands_compatible((10, 12), (13, 16)))
        # 隐去年龄 (None) 与任意要求兼容。
        self.assertTrue(bands_compatible(None, (0, 150)))

    def test_compatibility_widens_monotonically(self):
        scheme = default_age_scheme()
        required = (13, 16)
        results = [
            bands_compatible(scheme.band(12, level), required)
            for level in range(scheme.depth)
        ]
        # 一旦某层次兼容, 更粗层次必须继续兼容 (单调)。
        for earlier, later in zip(results, results[1:]):
            self.assertFalse(earlier and not later)
        self.assertFalse(results[0])   # 精确 12 不兼容 13-16
        self.assertTrue(results[-1])   # 全寿命兼容


if __name__ == "__main__":
    unittest.main()
