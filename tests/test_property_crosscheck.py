"""随机合成数据的属性交叉核对。

不依赖被测库的判定结论：测试内另写一份模 p 秩（行阶梯）预言机，
对随机矩阵、随机持有人分配、随机子集逐一核对：

1. 库的可还原判定 == “e0 是否属于 A 的行空间”（独立秩比较）；
2. 能还原时，返回系数直接满足 cᵀA = e0，且用随机份额端到端恢复秘密；
3. 不能还原时，见证 z 满足 A z = 0、z0=1，两组输入所见份额独立重算一致；
4. audit 的逐集合结论与测试内独立阈值求值一致，最少差异规模计算正确。
"""

import os
import random
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from custody_acceptance.audit import audit
from custody_acceptance.condition import parse_condition
from custody_acceptance.scheme import LinearSharingScheme

_PRIMES = (2, 3, 5, 7, 11, 13, 17, 23, 31, 101, 257)


def independent_rank(rows, p):
    """测试侧独立实现：模 p 高斯消元求秩（与库代码分开编写）。"""
    a = [list(r) for r in rows]
    if not a:
        return 0
    m, n = len(a), len(a[0])
    rank = 0
    for col in range(n):
        pivot = next((i for i in range(rank, m) if a[i][col] % p != 0), None)
        if pivot is None:
            continue
        a[rank], a[pivot] = a[pivot], a[rank]
        inv = pow(a[rank][col] % p, p - 2, p)
        a[rank] = [(v * inv) % p for v in a[rank]]
        for i in range(m):
            if i == rank:
                continue
            f = a[i][col] % p
            if f:
                a[i] = [(x - f * y) % p for x, y in zip(a[i], a[rank])]
        rank += 1
    return rank


def e0_in_rowspace(a, p, width):
    e0 = [1] + [0] * (width - 1)
    return independent_rank(a, p) == independent_rank(a + [e0], p)


class TestRandomMatrixCrossCheck(unittest.TestCase):
    def test_random_schemes_and_subsets(self):
        rng = random.Random(20261205)
        trials = 40
        checked_subsets = 0
        for trial in range(trials):
            p = rng.choice(_PRIMES)
            layout = rng.choice(["independent", "single_random"])
            width = rng.randint(1, 4)
            n_rows = rng.randint(1, 10)
            matrix = [[rng.randrange(p) for _ in range(width)]
                      for _ in range(n_rows)]
            n_party = rng.randint(1, 8)
            parties = [f"u{i}" for i in range(n_party)]
            holders = [rng.choice(parties) for _ in range(n_rows)]
            scheme = LinearSharingScheme(
                p, matrix, holders, parties=parties, random_layout=layout
            )
            d = scheme.algebra_width

            for mask in range(1 << n_party):
                subset = tuple(parties[i] for i in range(n_party)
                               if (mask >> i) & 1)
                rows = scheme.rows_for(subset)
                a = [scheme.effective_matrix[i] for i in rows]
                oracle = e0_in_rowspace(a, p, d)

                coef = scheme.coefficients_for(subset)
                self.assertIs(
                    coef is not None, oracle,
                    msg=f"trial={trial} subset={subset} p={p} layout={layout} "
                        f"matrix={matrix} holders={holders}",
                )
                checked_subsets += 1

                if coef is not None:
                    c = coef.coefficients
                    self.assertEqual(len(c), len(rows))
                    for j in range(d):
                        lhs = sum(c[k] * a[k][j] for k in range(len(rows))) % p
                        expected = 1 if j == 0 else 0
                        self.assertEqual(lhs, expected, "系数恒等式不成立")
                    # 端到端：随机秘密 + 随机材料，组合系数必须还原
                    secret = rng.randrange(p)
                    randomness = [rng.randrange(p) for _ in range(scheme.random_dim)]
                    shares = scheme.share(secret, randomness)
                    got = coef.combine([shares[i] for i in rows])
                    self.assertEqual(got, secret, "端到端秘密恢复失败")
                else:
                    w = scheme.witness_for(subset)
                    z = w.relation
                    self.assertEqual(len(z), d)
                    self.assertEqual(z[0] % p, 1)
                    for i in rows:
                        val = sum(
                            scheme.effective_matrix[i][j] * z[j] for j in range(d)
                        ) % p
                        self.assertEqual(val, 0, "见证核关系不成立")
                    self.assertNotEqual(w.input_a.secret, w.input_b.secret)
                    sa = scheme.share(w.input_a.secret, w.input_a.randomness)
                    sb = scheme.share(w.input_b.secret, w.input_b.randomness)
                    self.assertEqual(
                        [sa[i] for i in rows], [sb[i] for i in rows],
                        "见证所见份额不一致",
                    )
                    self.assertEqual(w.seen_shares_a, w.seen_shares_b)

        self.assertGreater(checked_subsets, 1000)

    def test_random_audit_threshold_matches_independent_eval(self):
        rng = random.Random(48043)
        for trial in range(20):
            p = rng.choice((7, 101, 257))
            n_rows = rng.randint(1, 12)
            width = rng.randint(2, 4)
            matrix = [[rng.randrange(p) for _ in range(width)]
                      for _ in range(n_rows)]
            n_party = rng.randint(1, 10)
            parties = [f"v{i}" for i in range(n_party)]
            holders = [rng.choice(parties) for _ in range(n_rows)]
            k = rng.randint(0, n_party + 1)  # 含 k>人数 的不可能阈值
            cond_spec = {"op": "threshold", "k": k, "children": parties}
            scheme = LinearSharingScheme(p, matrix, holders, parties=parties)
            report = audit(scheme, parse_condition(cond_spec), parties=parties,
                           include_artifacts=False)

            mismatch_sizes = []
            for v in report.verdicts:
                independent_approved = sum(1 for name in v.subset) >= k
                self.assertEqual(v.approved, independent_approved,
                                 f"审批求值与独立计数不符 trial={trial}")
                self.assertEqual(v.reconstructable,
                                 scheme.coefficients_for(v.subset) is not None)
                if v.reconstructable != v.approved:
                    mismatch_sizes.append(v.size)
            expected_min = min(mismatch_sizes) if mismatch_sizes else None
            self.assertEqual(report.minimum_discrepancy_size, expected_min
                             if expected_min is not None else None)
            self.assertEqual(report.matches, not mismatch_sizes)
            self.assertEqual(len(report.verdicts), 1 << n_party)


if __name__ == "__main__":
    unittest.main(verbosity=2)
