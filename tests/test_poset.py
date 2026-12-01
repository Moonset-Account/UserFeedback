"""偏序基础运算测试。"""

import unittest

from policy_merge.poset import Poset, transitive_closure


class TestTransitiveClosure(unittest.TestCase):
    def test_chain_closure(self):
        reach = transitive_closure(3, [(0, 1), (1, 2)])
        self.assertEqual(reach[0], 0b111)
        self.assertEqual(reach[1], 0b110)
        self.assertEqual(reach[2], 0b100)

    def test_reflexive_included(self):
        reach = transitive_closure(2, [])
        self.assertEqual(reach, [0b01, 0b10])

    def test_cycle_rejected(self):
        with self.assertRaises(ValueError):
            transitive_closure(2, [(0, 1), (1, 0)])

    def test_bad_index_rejected(self):
        with self.assertRaises(ValueError):
            transitive_closure(2, [(0, 5)])


class TestPoset(unittest.TestCase):
    def test_diamond_lub_glb(self):
        # 菱形：bottom <= a,b <= top
        p = Poset(
            ("bot", "a", "b", "top"),
            [("bot", "a"), ("bot", "b"), ("a", "top"), ("b", "top")],
        )
        self.assertTrue(p.is_lattice())
        ia, ib = p.index["a"], p.index["b"]
        self.assertEqual(p.labels[p.lub(ia, ib)], "top")
        self.assertEqual(p.labels[p.glb(ia, ib)], "bot")
        # 传递闭包关系已推出。
        self.assertTrue(p.le("bot", "top"))

    def test_antichain_is_not_lattice(self):
        p = Poset(("x", "y"), [])
        self.assertFalse(p.is_lattice())
        self.assertIsNone(p.lub(0, 1))
        self.assertIsNone(p.glb(0, 1))

    def test_partial_lub_glb_preserved_pair_enumeration(self):
        # 三个元素：a,b 有共同上界 t 但无共同下界；c 独立。
        p = Poset(("a", "b", "t"), [("a", "t"), ("b", "t")])
        pairs = p.all_lub_glb_pairs()
        # (a,b) 至少有 lub=t（glb 不存在），仍应被收录以保持 lub。
        joined = {
            (p.labels[i], p.labels[j]): (
                p.labels[u] if u is not None else None,
                p.labels[d] if d is not None else None,
            )
            for (i, j), u, d in pairs
        }
        self.assertEqual(joined[("a", "b")], ("t", None))
        # 与独立元素 c 既无 lub 也无 glb，不收录。
        self.assertNotIn(("a", "c"), joined)
        self.assertNotIn(("b", "c"), joined)

    def test_cover_edges_remove_redundant(self):
        p = Poset(("a", "b", "c"), [("a", "b"), ("b", "c"), ("a", "c")])
        self.assertEqual(p.cover_edges, (("a", "b"), ("b", "c")))

    def test_duplicate_labels_rejected(self):
        with self.assertRaises(ValueError):
            Poset(("x", "x"), [])

    def test_unknown_label_rejected(self):
        with self.assertRaises(ValueError):
            Poset(("x", "y"), [("x", "z")])

    def test_single_element_is_lattice(self):
        p = Poset(("solo",), [])
        self.assertTrue(p.is_lattice())
        self.assertEqual(p.closure_pairs(), ())


if __name__ == "__main__":
    unittest.main()
