"""边界条件与输入校验测试。"""

import unittest

from forensics import (
    Case,
    SourceGroup,
    Statement,
    at_least_k_before,
    exactly_one,
    order_pair,
    OK,
    ForensicsError,
)
from forensics.core import _MAX_EVENTS


class StatementBoundaryTest(unittest.TestCase):
    def test_singleton_exactly_one_forces_occurrence(self):
        g1 = SourceGroup("g1", [exactly_one(["A"])])
        case = Case(events=("A", "B"), hard_edges=(), groups=[g1])
        result = case.analyze()
        self.assertEqual(result.status, OK)
        # 空场景可行但违反 g1，因此 g1 是“仍可能不可靠”的组；
        # A、B 都没有被强制为必然发生或必然未发生。
        self.assertEqual(set(result.necessary_occurred), set())
        self.assertEqual(set(result.necessary_absent), set())
        self.assertEqual(set(result.undetermined), {"A", "B"})
        self.assertEqual(set(result.possible_unreliable), {"g1"})
        # 只发生 A 的场景让陈述成立，全部可靠假设可行。
        self.assertTrue(result.all_reliable_feasible)
        self.assertEqual(result.min_unreliable, 0)

    def test_k_equal_checklist_length(self):
        # k 等于清单长度：B 发生时，A、C 必须都已完成。
        stmt = at_least_k_before(2, "B", ["A", "C"])
        g1 = SourceGroup("g1", [stmt])
        case = Case(
            events=("A", "B", "C"), hard_edges=(), groups=[g1]
        )
        result = case.analyze()
        self.assertEqual(result.status, OK)
        # 在所有“陈述成立”的可行全序中，只要 B 出现，A、C 都在 B 前。
        perms = self._all_feasible_perms(case)
        checked = 0
        for perm in perms:
            pos = {e: i for i, e in enumerate(perm)}
            if not stmt.satisfied_by(pos):
                continue
            if "B" in pos:
                checked += 1
                self.assertLess(pos["A"], pos["B"])
                self.assertLess(pos["C"], pos["B"])
        self.assertGreater(checked, 0)
        # B 单独出现的全序违反陈述，只能作为 g1 不可靠的见证。
        self.assertEqual(set(result.possible_unreliable), {"g1"})

    def test_k_with_target_inside_checklist(self):
        # target 自身在清单中时不计入“在它之前”的条目。
        stmt = at_least_k_before(1, "B", ["A", "B"])
        g1 = SourceGroup("g1", [stmt])
        case = Case(events=("A", "B"), hard_edges=(), groups=[g1])
        result = case.analyze()
        self.assertEqual(result.status, OK)
        perms = self._all_feasible_perms(case)
        # 全序 (B, A) 违反陈述：它只能作为“g1 是唯一不可靠组”的
        # 见证出现，且确实出现（库把 g1 列为可能不可靠）。
        self.assertIn(("B", "A"), perms)
        self.assertIn(("A", "B"), perms)
        self.assertEqual(set(result.possible_unreliable), {"g1"})
        # 而在所有“陈述成立”的全序中，只要 A、B 都出现，A 必须在 B 前。
        for perm in perms:
            pos = {e: i for i, e in enumerate(perm)}
            if stmt.satisfied_by(pos) and "A" in pos and "B" in pos:
                self.assertLess(pos["A"], pos["B"])

    def test_duplicate_events_in_checklist_are_deduplicated(self):
        stmt = at_least_k_before(2, "B", ["A", "A", "C"])
        self.assertEqual(stmt.events, ("A", "C"))
        self.assertEqual(stmt.k, 2)
        one = exactly_one(["A", "A", "B"])
        self.assertEqual(one.events, ("A", "B"))

    def test_order_pair_vacuous_when_one_event_absent(self):
        g1 = SourceGroup("g1", [order_pair("A", "B")])
        case = Case(events=("A", "B"), hard_edges=(), groups=[g1])
        result = case.analyze()
        self.assertEqual(result.status, OK)
        # 没有任何事件是必然发生的。
        self.assertEqual(set(result.necessary_occurred), set())
        self.assertEqual(set(result.undetermined), {"A", "B"})

    def test_empty_scenario_is_feasible_without_forcing_statements(self):
        case = Case(events=("A", "B"), hard_edges=(), groups=[])
        result = case.analyze()
        self.assertEqual(result.status, OK)
        # 空集 + 单元素 + 双元素全序：1 + 2 + 2 = 5
        self.assertEqual(result.feasible_scenarios, 5)
        self.assertEqual(set(result.necessary_occurred), set())
        self.assertEqual(set(result.necessary_absent), set())
        self.assertEqual(result.min_unreliable, 0)
        self.assertTrue(result.all_reliable_feasible)
        self.assertEqual(set(result.possible_unreliable), set())

    @staticmethod
    def _all_feasible_perms(case):
        from itertools import combinations, permutations

        perms = set()
        for size in range(len(case.events) + 1):
            for subset in combinations(case.events, size):
                for perm in permutations(subset):
                    pos = {e: i for i, e in enumerate(perm)}
                    ok = True
                    for earlier, later in case.hard_edges:
                        if earlier in pos and later in pos:
                            if pos[earlier] >= pos[later]:
                                ok = False
                    if not ok:
                        continue
                    violated = set()
                    for g in case.groups:
                        if not all(s.satisfied_by(pos) for s in g.statements):
                            violated.add(g.group_id)
                    if len(violated) <= 1:
                        perms.add(perm)
        return perms


class InputValidationTest(unittest.TestCase):
    def test_too_many_events(self):
        events = tuple(f"E{i}" for i in range(_MAX_EVENTS + 1))
        with self.assertRaises(ForensicsError):
            Case(events=events)

    def test_duplicate_event_names_rejected(self):
        with self.assertRaises(ForensicsError):
            Case(events=("A", "A", "B"))

    def test_unknown_event_in_hard_edge(self):
        with self.assertRaises(ForensicsError):
            Case(events=("A", "B"), hard_edges=[("A", "X")])

    def test_unknown_event_in_statement(self):
        g1 = SourceGroup("g1", [exactly_one(["A", "X"])])
        with self.assertRaises(ForensicsError):
            Case(events=("A", "B"), groups=[g1])

    def test_unknown_event_in_trusted_timing(self):
        case = Case(events=("A", "B"))
        with self.assertRaises(ForensicsError):
            case.with_trusted_order("A", "X")

    def test_duplicate_group_ids(self):
        g1 = SourceGroup("dup", [exactly_one(["A"])])
        g2 = SourceGroup("dup", [exactly_one(["B"])])
        with self.assertRaises(ForensicsError):
            Case(events=("A", "B"), groups=[g1, g2])

    def test_empty_group_rejected(self):
        with self.assertRaises(ForensicsError):
            SourceGroup("g1", [])

    def test_k_out_of_range(self):
        with self.assertRaises(ForensicsError):
            at_least_k_before(0, "B", ["A"])
        with self.assertRaises(ForensicsError):
            at_least_k_before(2, "B", ["A"])
        with self.assertRaises(ForensicsError):
            at_least_k_before(True, "B", ["A"])  # type: ignore[arg-type]

    def test_empty_checklist_rejected(self):
        with self.assertRaises(ForensicsError):
            exactly_one([])
        with self.assertRaises(ForensicsError):
            at_least_k_before(1, "B", [])

    def test_order_pair_same_event_rejected(self):
        with self.assertRaises(ForensicsError):
            order_pair("A", "A")

    def test_bad_event_name_type(self):
        with self.assertRaises(ForensicsError):
            exactly_one([""])
        with self.assertRaises(ForensicsError):
            order_pair("A", "")

    def test_statement_construction_helpers(self):
        stmt = Statement(
            kind="exactly_one",
            events=("A", "B"),
        )
        self.assertEqual(stmt, exactly_one(["A", "B"]))
        pair = order_pair("A", "B")
        self.assertTrue(
            pair.satisfied_by({"A": 0, "B": 1})
        )
        self.assertFalse(
            pair.satisfied_by({"A": 1, "B": 0})
        )

    def test_eight_events_full_enumeration_runs(self):
        # 规模上限：8 个事件 + 一条硬链 + 三组陈述，确认穷举可完成。
        events = ("E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8")
        edges = [("E1", "E2"), ("E3", "E4")]
        groups = [
            SourceGroup("g1", [exactly_one(["E7", "E8"])]),
            SourceGroup("g2", [order_pair("E1", "E4")]),
            SourceGroup(
                "g3", [at_least_k_before(1, "E5", ["E1", "E2"])]
            ),
        ]
        case = Case(events=events, hard_edges=edges, groups=groups)
        result = case.analyze()
        self.assertIn(result.status, (OK, "hypothesis_conflict"))
        self.assertGreater(result.feasible_scenarios, 0)


if __name__ == "__main__":
    unittest.main()
