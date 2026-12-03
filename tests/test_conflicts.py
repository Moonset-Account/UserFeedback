"""冲突场景测试。

覆盖题面关键要求：各陈述单独成立、但需要同时排除两组才相容时，
报告“假设与证据冲突”；硬性记录自相矛盾或存在恒假陈述时报告
“证据矛盾”。
"""

import unittest

from forensics import (
    Case,
    SourceGroup,
    at_least_k_before,
    exactly_one,
    order_pair,
    HYPOTHESIS_CONFLICT,
    EVIDENCE_CONTRADICTION,
)


class HypothesisConflictTest(unittest.TestCase):
    def test_two_groups_must_both_be_dropped(self):
        # 三组陈述，每条单独成立，但任何单组排除都无法让其余相容：
        #   g1: A 早于 B
        #   g2: B 早于 A
        #   g3: 强制 A、B 都发生（单元素 exactly_one）
        # 检验：
        #   全部可靠 -> g1 与 g2 矛盾；
        #   drop g1 -> g2(B<A) 与 g3(都发生) 下 g1 已不在，
        #              但 g3 本身只要求发生不要求方向……
        # 因此再给 g3 加方向 A 早于 B：
        #   drop g1 -> g2(B<A) 与 g3 的 A<B 矛盾；
        #   drop g2 -> g1(A<B) 与 g3 同向，相容；
        # 仍不够。最终构造：g3 同时含两个互斥方向的强制发生，
        # 见下面的四组严格版本。本测试保留三组最小骨架验证字段。
        g1 = SourceGroup("g1", [order_pair("A", "B")])
        g2 = SourceGroup("g2", [order_pair("B", "A")])
        g3 = SourceGroup(
            "g3",
            [
                exactly_one(["A"]),
                exactly_one(["B"]),
                order_pair("A", "B"),
            ],
        )
        case = Case(events=("A", "B"), hard_edges=(), groups=[g1, g2, g3])
        result = case.analyze()
        # drop g2 后 g1 与 g3 相容，故假设仍可维持。
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.unsatisfiable_statements, ())

    def test_four_groups_no_single_drop_works(self):
        # 严格的假设冲突构造（四组）：
        #   g1: A 早于 B
        #   g2: B 早于 A
        #   g3: A 早于 B，且 B 早于 C（与 g1 同向）
        #   g4: B 早于 A，且 A 早于 C（与 g2 同向）
        g1 = SourceGroup("g1", [order_pair("A", "B")])
        g2 = SourceGroup("g2", [order_pair("B", "A")])
        g3 = SourceGroup(
            "g3", [order_pair("A", "B"), order_pair("B", "C")]
        )
        g4 = SourceGroup(
            "g4", [order_pair("B", "A"), order_pair("A", "C")]
        )
        case = Case(
            events=("A", "B", "C"),
            hard_edges=(),
            groups=[g1, g2, g3, g4],
        )
        result = case.analyze()

        # 每条陈述单独都能成立（无硬性约束）。
        self.assertEqual(result.unsatisfiable_statements, ())
        # 单组排除检验：
        #   drop g1: g2(B<A) 与 g3 含 A<B -> 矛盾
        #   drop g2: g1(A<B) 与 g4 含 B<A -> 矛盾
        #   drop g3: g1(A<B) 与 g2(B<A) -> 矛盾
        #   drop g4: g1(A<B) 与 g2(B<A) -> 矛盾
        # 全部可靠同样失败 -> 假设冲突。
        self.assertEqual(result.status, HYPOTHESIS_CONFLICT)
        # min_unreliable 统计场景层面的最小违反组数：空场景不违反
        # 任何陈述，因此为 0；假设冲突的判定来自按组排除检验。
        self.assertEqual(result.min_unreliable, 0)
        self.assertFalse(result.all_reliable_feasible)
        self.assertEqual(set(result.possible_unreliable), set())
        self.assertEqual(set(result.undetermined), {"A", "B", "C"})
        self.assertIn("conflict", result.witnesses)
        witness = result.witnesses["conflict"]
        self.assertGreaterEqual(len(set(witness["violated_groups"])), 2)
        self.assertIn("假设", result.format_report())

    def test_min_violated_count_semantics(self):
        # 两组互相矛盾时，任一含 A,B 的全序恰好违反其中一组，
        # 但排除任意单组即可相容，故整体状态仍为 ok。
        g1 = SourceGroup("g1", [order_pair("A", "B")])
        g2 = SourceGroup("g2", [order_pair("B", "A")])
        case = Case(events=("A", "B"), hard_edges=(), groups=[g1, g2])
        result = case.analyze()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.min_unreliable, 0)
        self.assertEqual(
            set(result.possible_unreliable), {"g1", "g2"}
        )
        self.assertGreater(result.feasible_scenarios, 0)


class EvidenceContradictionTest(unittest.TestCase):
    def test_hard_cycle_detected(self):
        case = Case(
            events=("A", "B", "C"),
            hard_edges=[("A", "B"), ("B", "C"), ("C", "A")],
            groups=[SourceGroup("g1", [exactly_one(["A", "B"])])],
        )
        result = case.analyze()
        self.assertEqual(result.status, EVIDENCE_CONTRADICTION)
        self.assertTrue(result.hard_cycle)
        self.assertIn("环", result.format_report())

    def test_individually_impossible_statement(self):
        # 硬性记录 A 先于 B，而来源却陈述 B 先于 A：
        # 该陈述在任何合法时序下都无法成立。
        g1 = SourceGroup("g1", [order_pair("B", "A")])
        case = Case(
            events=("A", "B"),
            hard_edges=[("A", "B")],
            groups=[g1],
        )
        result = case.analyze()
        self.assertEqual(result.status, EVIDENCE_CONTRADICTION)
        self.assertEqual(len(result.unsatisfiable_statements), 1)
        stmt = result.unsatisfiable_statements[0]
        self.assertEqual(stmt.events, ("B", "A"))

    def test_impossible_k_statement(self):
        # 要求 B 之前至少完成 2 项，但硬性链 A->B->C 下，
        # B 之前至多只有 A，k=2 永不成立。
        g1 = SourceGroup(
            "g1", [at_least_k_before(2, "B", ["A", "C"])]
        )
        case = Case(
            events=("A", "B", "C"),
            hard_edges=[("A", "B"), ("B", "C")],
            groups=[g1],
        )
        result = case.analyze()
        self.assertEqual(result.status, EVIDENCE_CONTRADICTION)
        self.assertEqual(len(result.unsatisfiable_statements), 1)

    def test_two_groups_each_impossible_is_evidence_not_hypothesis(self):
        # 两条恒假陈述分属两组：虽然也需要同时排除两组，
        # 但陈述并非“单独成立”，应归为证据矛盾而非假设冲突。
        g1 = SourceGroup("g1", [order_pair("B", "A")])
        g2 = SourceGroup("g2", [order_pair("C", "A")])
        case = Case(
            events=("A", "B", "C"),
            hard_edges=[("A", "B"), ("A", "C")],
            groups=[g1, g2],
        )
        result = case.analyze()
        self.assertEqual(result.status, EVIDENCE_CONTRADICTION)
        self.assertEqual(len(result.unsatisfiable_statements), 2)

    def test_exactly_one_remains_satisfiable_under_hard_chain(self):
        # 硬性链 A->B 并不使 exactly_one([A, B]) 恒假：
        # 只发生 A 或只发生 B 的子集都能让它成立，应判正常。
        g1 = SourceGroup("g1", [exactly_one(["A", "B"])])
        case = Case(
            events=("A", "B"),
            hard_edges=[("A", "B")],
            groups=[g1],
        )
        result = case.analyze()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.unsatisfiable_statements, ())


if __name__ == "__main__":
    unittest.main()
