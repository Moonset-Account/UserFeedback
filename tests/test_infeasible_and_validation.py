"""不可行诊断、边界条件与输入校验测试。"""

import unittest

from pseudonym_allocator import allocate


class TestInfeasibleAndValidation(unittest.TestCase):
    def test_known_link_directly_joins_forbidden_pair(self):
        paragraphs = [["A"], ["B"]]
        known = [((0, "A"), (1, "B"))]
        forbidden = [((0, "A"), (1, "B"))]
        sol = allocate(
            paragraphs, forbidden_pairs=forbidden, known_links=known
        )
        self.assertFalse(sol.feasible)
        self.assertIsNotNone(sol.conflict)
        self.assertEqual(
            sol.conflict.forbidden_pair, ((0, "A"), (1, "B"))
        )
        self.assertEqual(
            sol.conflict.chain, ((0, "A"), (1, "B"))
        )
        self.assertEqual(sol.conflict.paragraphs, (0, 1))
        self.assertEqual(sol.assignment, {})
        self.assertIsNone(sol.total_cost)

    def test_infeasible_chain_across_paragraphs(self):
        # 已知关系链 (0,A)-(1,B)-(2,A) 把禁止两端接起来，
        # 诊断须给出完整出现链与去重后的段落链。
        paragraphs = [["A"], ["B"], ["A"]]
        known = [
            ((0, "A"), (1, "B")),
            ((1, "B"), (2, "A")),
        ]
        forbidden = [((0, "A"), (2, "A"))]
        sol = allocate(
            paragraphs, forbidden_pairs=forbidden, known_links=known
        )
        self.assertFalse(sol.feasible)
        chain = sol.conflict.chain
        self.assertEqual(chain[0], (0, "A"))
        self.assertEqual(chain[-1], (2, "A"))
        self.assertIn((1, "B"), chain)
        self.assertEqual(sol.conflict.paragraphs, (0, 1, 2))

    def test_forbidden_pair_must_be_cross_paragraph_input_only(self):
        # 同段异人天然异名；这里校验已知关系不允许落在同段
        with self.assertRaises(ValueError):
            allocate(
                [["A", "B"]],
                known_links=[((0, "A"), (0, "B"))],
            )

    def test_unknown_occurrence_rejected(self):
        with self.assertRaises(ValueError):
            allocate(
                [["A"], ["B"]],
                forbidden_pairs=[((0, "A"), (1, "Z"))],
            )
        with self.assertRaises(ValueError):
            allocate(
                [["A"], ["B"]],
                known_links=[((0, "A"), (2, "B"))],
            )

    def test_duplicate_author_in_paragraph_rejected(self):
        with self.assertRaises(ValueError):
            allocate([["A", "A"]])

    def test_empty_inputs_rejected(self):
        with self.assertRaises(ValueError):
            allocate([])
        with self.assertRaises(ValueError):
            allocate([["A"], []])

    def test_too_many_paragraphs_rejected(self):
        with self.assertRaises(ValueError):
            allocate([["A"]] * 9)
        # 恰好 8 段允许
        sol = allocate([["A"]] * 8)
        self.assertTrue(sol.feasible)

    def test_bad_costs_rejected(self):
        paragraphs = [["A"], ["A"], ["A"]]
        with self.assertRaises(ValueError):
            allocate(paragraphs, change_cost=-1)
        with self.assertRaises(ValueError):
            allocate(paragraphs, change_cost=[1])  # 长度不符
        with self.assertRaises(ValueError):
            allocate(paragraphs, change_cost={0: 1})  # 边界下标非法
        with self.assertRaises(ValueError):
            allocate(paragraphs, change_cost={1: 1})  # 未覆盖边界 2
        with self.assertRaises((TypeError, ValueError)):
            allocate(paragraphs, change_cost="1")  # 字符串不是合法成本

    def test_empty_prefix_rejected(self):
        with self.assertRaises(ValueError):
            allocate([["A"]], name_prefix="")

    def test_self_pair_rejected(self):
        with self.assertRaises(ValueError):
            allocate(
                [["A"], ["A"]],
                forbidden_pairs=[((0, "A"), (0, "A"))],
            )

    def test_integer_and_hashable_author_ids(self):
        # 作者标识支持整数等任意可哈希对象
        paragraphs = [[1, 2], [1, 2]]
        forbidden = [((0, 1), (1, 1))]
        sol = allocate(paragraphs, forbidden_pairs=forbidden)
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.total_cost, 1)
        self.assertNotEqual(sol.assignment[(0, 1)], sol.assignment[(1, 1)])


if __name__ == "__main__":
    unittest.main()
