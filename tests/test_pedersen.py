"""Pedersen 承诺原语的单元测试：打开、同态性、独立加盲与边界规约。"""

import os
import random
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for _p in (ROOT, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: E402
from audit_relation import Pedersen  # noqa: E402
from audit_relation.synthetic import tiny_group  # noqa: E402


class TestPedersenTinyGroup(unittest.TestCase):
    def setUp(self):
        self.group = tiny_group()
        self.ped = Pedersen(self.group)

    def test_commit_matches_direct_formula(self):
        c = self.ped.commit(5, 12)
        expected = (pow(4, 5, 23) * pow(18, 12, 23)) % 23
        self.assertEqual(c, expected)

    def test_open_and_wrong_openings(self):
        c = self.ped.commit(5, 12)
        self.assertTrue(self.ped.verify_opening(c, 5, 12))
        self.assertFalse(self.ped.verify_opening(c, 6, 12))
        self.assertFalse(self.ped.verify_opening(c, 5, 13))
        self.assertFalse(self.ped.verify_opening(c, 5, 0))

    def test_homomorphic_addition(self):
        c1 = self.ped.commit(3, 10)
        c2 = self.ped.commit(4, 20)
        self.assertEqual((c1 * c2) % 23, self.ped.commit(7, 30))

    def test_homomorphic_scalar(self):
        c = self.ped.commit(3, 10)
        self.assertEqual(pow(c, 5, 23), self.ped.commit(15, 50))

    def test_boundary_scalars_reduce_mod_order(self):
        q = self.group.q
        p = self.group.p
        self.assertEqual(self.ped.commit(q - 1, 0), pow(self.group.g, -1, p))
        self.assertEqual(self.ped.commit(-1, 0), pow(self.group.g, -1, p))
        self.assertEqual(self.ped.commit(0, q - 1), pow(self.group.h, -1, p))
        self.assertEqual(self.ped.commit(q, q), 1)


class TestPedersenSynthetic(unittest.TestCase):
    def test_independent_blinds_produce_distinct_commitments(self):
        ped = Pedersen(helpers.GROUP)
        rng = random.Random(123)
        commitments = {ped.commit(42, rng=random.Random(900 + i)) for i in range(8)}
        self.assertEqual(len(commitments), 8)

    def test_random_scalar_range(self):
        ped = Pedersen(helpers.GROUP)
        rng = random.Random(5)
        for _ in range(200):
            r = ped.random_scalar(rng)
            self.assertGreaterEqual(r, 0)
            self.assertLess(r, helpers.Q)
        for _ in range(200):
            r = ped.random_scalar(rng, nonzero=True)
            self.assertGreaterEqual(r, 1)
            self.assertLess(r, helpers.Q)

    def test_every_cell_blind_is_independent(self):
        # 同一值矩阵、两次独立构造，承诺矩阵应整体不同（固定种子下可复现）。
        from audit_relation import TableHeader, make_secret_table

        header = TableHeader("t", "v", ("c0", "c1", "c2"))
        s1 = make_secret_table(
            header, ["A"], [[1, 2, 3]], group=helpers.GROUP, rng=random.Random(1)
        )
        s2 = make_secret_table(
            header, ["A"], [[1, 2, 3]], group=helpers.GROUP, rng=random.Random(2)
        )
        self.assertNotEqual(s1.public(helpers.GROUP), s2.public(helpers.GROUP))
        # 同一构造内三个盲因子互不相同（极小概率巧合，使用 32 位阶群）。
        self.assertEqual(len(set(s1.blinds[0])), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
