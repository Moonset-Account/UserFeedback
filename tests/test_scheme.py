"""线性分片方案：还原系数、端到端秘密恢复、不可还原见证与输入校验。"""

import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from custody_acceptance.scheme import (
    LinearSharingScheme,
    ReconstructionError,
    SchemeError,
)


def check_witness_independently(tc: unittest.TestCase, scheme: LinearSharingScheme,
                                subset, witness) -> None:
    """用测试侧独立重算来核验见证的全部数学性质。"""
    p = scheme.p
    rows = witness.row_indices
    d = scheme.algebra_width

    # 1) 核关系：有效矩阵在行集合上与 z 的内积全为 0
    for i in rows:
        row = scheme.effective_matrix[i]
        value = sum(row[j] * witness.relation[j] for j in range(d)) % p
        tc.assertEqual(value, 0, f"核关系不成立: row {i}")
    tc.assertEqual(witness.relation[0] % p, 1, "秘密坐标差必须归一化为 1")

    # 2) 两组输入秘密确实不同
    tc.assertNotEqual(witness.input_a.secret, witness.input_b.secret)
    tc.assertEqual(witness.input_a.secret % p, 0)
    tc.assertEqual(witness.input_b.secret % p, 1)

    # 3) 所见份额相同，且等于按题面公式独立重算的结果
    tc.assertEqual(witness.seen_shares_a, witness.seen_shares_b)
    shares_a = scheme.share(witness.input_a.secret, witness.input_a.randomness)
    shares_b = scheme.share(witness.input_b.secret, witness.input_b.randomness)
    for k, row_idx in enumerate(rows):
        tc.assertEqual(witness.seen_shares_a[k], shares_a[row_idx])
        tc.assertEqual(witness.seen_shares_b[k], shares_b[row_idx])
        tc.assertEqual(witness.seen_shares_a[k], witness.seen_shares_b[k])

    # 4) 文本手算行非空且包含模数
    tc.assertTrue(witness.manual_checks)
    for line in witness.manual_checks:
        tc.assertIn(f"mod {p}", line)


class TestShamirLikeScheme(unittest.TestCase):
    def setUp(self):
        # 2-of-3：y_i = s + x_i r，x = 1,2,4，p=101
        self.scheme = LinearSharingScheme(
            prime=101,
            matrix=[[1, 1], [1, 2], [1, 4]],
            holders=["甲", "乙", "丙"],
        )

    def test_pair_coefficients_hand_computed(self):
        # {甲,乙} 行 x=1,2：c=(2,100)
        coef = self.scheme.coefficients_for(("甲", "乙"))
        self.assertIsNotNone(coef)
        self.assertEqual(coef.row_indices, (0, 1))
        self.assertEqual(coef.coefficients, (2, 100))
        self.assertEqual(coef.identity, (1, 0))
        # {甲,丙} x=1,4：c2 = -1/(4-1) = -1/3 = 67；c0 = 1-c2 = 35
        coef2 = self.scheme.coefficients_for(("甲", "丙"))
        self.assertEqual(coef2.coefficients, (35, 67))
        self.assertEqual(coef2.identity, (1, 0))

    def test_any_pair_reconstructs_single_not(self):
        for pair in (("甲", "乙"), ("甲", "丙"), ("乙", "丙"),
                     ("甲", "乙", "丙")):
            self.assertIsNotNone(self.scheme.coefficients_for(pair), pair)
        for single in (("甲",), ("乙",), ("丙",)):
            self.assertIsNone(self.scheme.coefficients_for(single), single)
            self.assertFalse(self.scheme.can_reconstruct(single))

    def test_end_to_end_recovery_with_concrete_shares(self):
        secret, r = 7, 11
        shares = self.scheme.share(secret, [r])
        # x=1,2,4 -> y = 18, 29, 51
        self.assertEqual(shares, (18, 29, 51))
        coef = self.scheme.coefficients_for(("甲", "乙"))
        recovered = coef.combine([shares[0], shares[1]])
        self.assertEqual(recovered, secret)
        # 通过 scheme 的 mapping 与 sequence 两种观测接口
        by_row = {i: shares[i] for i in (0, 1)}
        self.assertEqual(self.scheme.reconstruct_secret(("甲", "乙"), by_row), secret)
        aligned = [shares[i] for i in coef.row_indices]
        self.assertEqual(
            self.scheme.reconstruct_secret(("甲", "乙"), aligned), secret
        )
        # 用全部三行的系数（规范特解）也应恢复
        all_coef = self.scheme.coefficients_for(("甲", "乙", "丙"))
        self.assertEqual(all_coef.combine(shares), secret)

    def test_single_party_witness(self):
        w = self.scheme.witness_for(("甲",))
        # 行 [1,1]：z=(1,-1)=(1,100)
        self.assertEqual(w.relation, (1, 100))
        self.assertEqual(w.input_b.randomness, (100,))
        check_witness_independently(self, self.scheme, ("甲",), w)
        self.assertEqual(w.input_b.shares, (0, 100, 98))  # 独立算出的全部行份额

    def test_witness_for_reconstructable_raises(self):
        with self.assertRaises(SchemeError):
            self.scheme.witness_for(("甲", "乙"))

    def test_reconstruct_non_reconstructable_raises(self):
        with self.assertRaises(ReconstructionError):
            self.scheme.reconstruct_secret(("甲",), [0])


class TestMultipleRowsPerParty(unittest.TestCase):
    def test_alice_holds_two_rows_and_reconstructs_alone(self):
        scheme = LinearSharingScheme(
            prime=101,
            matrix=[[1, 1], [1, 2], [1, 3], [1, 4], [1, 5]],
            holders=["甲", "乙", "甲", "丙", "丁"],
            parties=["甲", "乙", "丙", "丁"],
        )
        # 甲的两行 x=1,3 -> 系数 (52,50)
        coef = scheme.coefficients_for(("甲",))
        self.assertIsNotNone(coef)
        self.assertEqual(coef.row_indices, (0, 2))
        self.assertEqual(coef.coefficients, (52, 50))
        # 具体份额手算复核：s=7,r=11 -> 行0=18, 行2=40
        shares = scheme.share(7, [11])
        self.assertEqual((shares[0], shares[2]), (18, 40))
        self.assertEqual(coef.combine([shares[0], shares[2]]), 7)
        # 其他单人只有一行，不能还原
        for name in ("乙", "丙", "丁"):
            self.assertIsNone(scheme.coefficients_for((name,)))
        # rows_for 按矩阵行序返回，且一人多行全部纳入
        self.assertEqual(scheme.rows_for(("甲",)), (0, 2))
        self.assertEqual(scheme.rows_for(("乙", "丙")), (1, 3))


class TestMultipleRandomColumns(unittest.TestCase):
    def test_three_random_coordinates_combo(self):
        # 三行 [1,1,0],[1,0,1],[0,1,1]；组合 (51,51,50) 得 e0
        scheme = LinearSharingScheme(
            prime=101,
            matrix=[[1, 1, 0], [1, 0, 1], [0, 1, 1]],
            holders=["a", "b", "c"],
        )
        coef = scheme.coefficients_for(("a", "b", "c"))
        self.assertIsNotNone(coef)
        self.assertEqual(coef.coefficients, (51, 51, 50))
        self.assertEqual(coef.identity, (1, 0, 0))
        # s=5, r1=7, r2=13 -> shares (12,18,20)
        shares = scheme.share(5, [7, 13])
        self.assertEqual(shares, (12, 18, 20))
        self.assertEqual(coef.combine(shares), 5)

    def test_pair_in_three_column_scheme_has_witness(self):
        scheme = LinearSharingScheme(
            prime=101,
            matrix=[[1, 1, 0], [1, 0, 1], [0, 1, 1]],
            holders=["a", "b", "c"],
        )
        self.assertIsNone(scheme.coefficients_for(("a", "b")))
        w = scheme.witness_for(("a", "b"))
        self.assertEqual(w.relation, (1, 100, 100))  # [1,1,0]·z=0 且 [1,0,1]·z=0
        check_witness_independently(self, scheme, ("a", "b"), w)


class TestSingleRandomLayout(unittest.TestCase):
    def test_all_trailing_columns_share_one_r(self):
        # 余列系数分别为 col1,col2；单随机布局下有效随机系数 = 两者之和
        scheme = LinearSharingScheme(
            prime=101,
            matrix=[[1, 1, 0], [1, 0, 1], [1, 1, 1]],
            holders=["a", "b", "c"],
            random_layout="single_random",
        )
        self.assertEqual(scheme.algebra_width, 2)
        self.assertEqual(scheme.effective_matrix, ((1, 1), (1, 1), (1, 2)))
        # a,b 两行有效向量相同 [1,1]，不能还原
        self.assertIsNone(scheme.coefficients_for(("a", "b")))
        w = scheme.witness_for(("a", "b"))
        self.assertEqual(w.relation, (1, 100))
        check_witness_independently(self, scheme, ("a", "b"), w)
        # a,c 有效向量 [1,1],[1,2] -> 系数 (2,100)
        coef = scheme.coefficients_for(("a", "c"))
        self.assertEqual(coef.coefficients, (2, 100))
        # 端到端：s=3, r=7 -> 行0=10，行2=3+7*2=17
        shares = scheme.share(3, [7])
        self.assertEqual((shares[0], shares[2]), (10, 17))
        self.assertEqual(coef.combine([shares[0], shares[2]]), 3)

    def test_invalid_layout(self):
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, [[1, 1]], ["a"], random_layout="bogus")


class TestFieldTwoAndEmptySubset(unittest.TestCase):
    def test_p2_tiny_field(self):
        scheme = LinearSharingScheme(
            prime=2, matrix=[[1, 0], [0, 1]], holders=["a", "b"]
        )
        # a 的行就是秘密本身
        coef_a = scheme.coefficients_for(("a",))
        self.assertEqual(coef_a.coefficients, (1,))
        self.assertEqual(scheme.share(1, [0]), (1, 0))
        # b 的行只含随机列，不能还原秘密
        self.assertIsNone(scheme.coefficients_for(("b",)))
        w = scheme.witness_for(("b",))
        self.assertEqual(w.relation, (1, 0))
        check_witness_independently(self, scheme, ("b",), w)

    def test_empty_subset_witness_is_vacuous_but_valid(self):
        scheme = LinearSharingScheme(
            prime=101, matrix=[[1, 1], [1, 2]], holders=["a", "b"]
        )
        self.assertIsNone(scheme.coefficients_for(()))
        w = scheme.witness_for(())
        self.assertEqual(w.row_indices, ())
        self.assertEqual(w.seen_shares_a, ())
        self.assertEqual(w.seen_shares_b, ())
        self.assertTrue(w.seen_equal)
        # 输入 B 秘密=1、随机=0，全部行份额即第一列
        self.assertEqual(w.input_b.shares, (1, 1))
        self.assertEqual(w.input_a.shares, (0, 0))
        check_witness_independently(self, scheme, (), w)


class TestInputValidation(unittest.TestCase):
    def test_prime_must_be_prime(self):
        for bad in (1, 4, 9, 15, 100):
            with self.assertRaises(SchemeError):
                LinearSharingScheme(bad, [[1]], ["a"])
        with self.assertRaises(SchemeError):
            LinearSharingScheme("101", [[1]], ["a"])  # type: ignore[arg-type]

    def test_ragged_and_bad_elements(self):
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, [[1, 2], [3]], ["a", "b"])
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, [[1.5, 2]], ["a"])  # type: ignore[list-item]
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, [], [])

    def test_holder_length_mismatch_and_empty_name(self):
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, [[1, 1], [1, 2]], ["a"])
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, [[1, 1]], ["  "])

    def test_more_than_twelve_parties_rejected(self):
        parties = [f"p{i}" for i in range(13)]
        matrix = [[1, i] for i in range(13)]
        with self.assertRaises(SchemeError):
            LinearSharingScheme(101, matrix, parties, parties=parties)
        # 显式调大上限后可以构造（题面默认上限仍是 12）
        scheme = LinearSharingScheme(101, matrix, parties,
                                    parties=parties, max_parties=13)
        self.assertEqual(len(scheme.parties), 13)

    def test_unknown_party_query_rejected(self):
        scheme = LinearSharingScheme(101, [[1, 1]], ["a"])
        with self.assertRaises(SchemeError):
            scheme.rows_for(("ghost",))
        with self.assertRaises(SchemeError):
            scheme.coefficients_for(("ghost",))


if __name__ == "__main__":
    unittest.main(verbosity=2)
