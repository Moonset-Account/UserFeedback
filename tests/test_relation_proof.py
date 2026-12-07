"""线性关系证明主流程测试：正常场景、边界整数、规约等价、篡改与序列化。"""

import dataclasses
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
from audit_relation import (  # noqa: E402
    CONTEXT_MISMATCH,
    PROOF_INVALID,
    Relation,
    RelationProof,
    RelationNotSatisfied,
    RowProof,
    Term,
    TableHeader,
    PublicTable,
    make_secret_table,
    normalize_relation,
    proof_from_json,
    proof_to_json,
    resolve_link,
    prove_relation,
    prove_single_row,
    verify_relation,
    verify_row,
)
from audit_relation.codec import proof_to_dict  # noqa: E402
from audit_relation.group import generate_group_params  # noqa: E402


class TestHappyPath(unittest.TestCase):
    def setUp(self):
        self.bundle = helpers.build_bundle()

    def test_full_batch_report_all_rows_ok(self):
        report = verify_relation(
            self.bundle.group, self.bundle.rel,
            self.bundle.table_a, self.bundle.table_b, self.bundle.proof,
        )
        self.assertTrue(report.ok, msg=report.summary())
        self.assertEqual(len(report.results), 5)
        self.assertEqual(report.codes(), ["OK"] * 5)
        for result in report.results:
            self.assertTrue(result.binding_ok)
            self.assertTrue(result.context_ok)
            self.assertTrue(result.equation_ok)
        report.assert_ok()  # 不抛异常

    def test_each_single_row_verifies_directly(self):
        for i, (link, row_proof) in enumerate(
            zip(self.bundle.links, self.bundle.proof.rows)
        ):
            result = verify_row(
                self.bundle.group, self.bundle.rel, link,
                self.bundle.table_a, self.bundle.table_b, row_proof, position=i,
            )
            self.assertTrue(result.ok, msg=result.detail)
            self.assertEqual(result.code, "OK")

    def test_shared_audit_number_keeps_three_distinct_rows(self):
        first_three = self.bundle.links[:3]
        self.assertEqual([l.a.audit_id for l in first_three], ["AUD-001"] * 3)
        self.assertEqual([l.a.sequence for l in first_three], [1, 2, 3])
        self.assertEqual([l.b.sequence for l in first_three], [1, 2, 3])
        self.assertEqual(
            [l.a.row_index for l in first_three], [0, 1, 2]
        )

    def test_proof_is_deterministic_under_fixed_seed(self):
        other = helpers.build_bundle(seed=20261208)
        self.assertEqual(
            proof_to_json(self.bundle.proof), proof_to_json(other.proof)
        )
        # 换种子后 nonce/response 应不同（极小概率相同，这里用固定种子实测）。
        changed = helpers.build_bundle(seed=999)
        self.assertNotEqual(
            self.bundle.proof.rows[0].response, changed.proof.rows[0].response
        )


class TestIntegerReduction(unittest.TestCase):
    def test_unreduced_equivalent_integers_share_transcript(self):
        b = helpers.build_bundle()
        q = b.q
        # 系数 q+1 ≡ 1，q+2 ≡ 2；常数 q+7 ≡ 7 —— 与标准关系模 q 等价。
        equivalent = Relation(
            (Term(0, q + 1), Term(1, q + 2)), b_column=0, constant=q + 7
        )
        proof = prove_relation(
            b.group, equivalent, b.links, b.secret_a, b.secret_b,
            rng=random.Random(31),
        )
        # 用“规约后的标准关系”核验同一份证明，必须通过。
        report = verify_relation(
            b.group, b.rel, b.table_a, b.table_b, proof
        )
        self.assertTrue(report.ok, msg=report.summary())

    def test_negative_coefficient_boundary_relation(self):
        group = helpers.GROUP
        q = group.q
        ha = TableHeader("A", "A-neg", ("x",))
        hb = TableHeader("B", "B-neg", ("y",))
        # -x = y + 3 (mod q)；取 x=10 -> y = -13 mod q
        rel = Relation((Term(0, -1),), 0, 3)
        sa = make_secret_table(ha, ["N"], [[10]], group=group,
                               blinds=[[1234567]], rng=random.Random(1))
        sb = make_secret_table(hb, ["N"], [[q - 13]], group=group,
                               blinds=[[7654321]], rng=random.Random(2))
        link = resolve_link(sa.public(group), sb.public(group), 0, 0)
        proof = prove_single_row(group, rel, link, sa, sb, rng=random.Random(9))
        result = verify_row(group, rel, link, sa.public(group), sb.public(group), proof)
        self.assertTrue(result.ok, msg=result.detail)
        # 等价写法：系数 q-1（即 -1）
        rel_equiv = Relation((Term(0, q - 1),), 0, 3)
        result2 = verify_row(
            group, rel_equiv, link, sa.public(group), sb.public(group), proof
        )
        self.assertTrue(result2.ok, msg=result2.detail)


class TestFalseRelationAndTampering(unittest.TestCase):
    def test_prover_rejects_relation_that_does_not_hold(self):
        b = helpers.build_bundle()
        bad_a = make_secret_table(
            b.ha, ["BAD"], [[1, 1]], group=b.group, rng=random.Random(2)
        )
        bad_b = make_secret_table(
            b.hb, ["BAD"], [[999]], group=b.group, rng=random.Random(3)
        )
        link = resolve_link(bad_a.public(b.group), bad_b.public(b.group), 0, 0)
        with self.assertRaises(RelationNotSatisfied):
            prove_single_row(
                b.group, b.rel, link, bad_a, bad_b, rng=random.Random(4)
            )

    def test_tampered_commitment_rejected_as_proof_invalid(self):
        b = helpers.build_bundle()
        # 把第 0 行第 0 列承诺替换为另一个合法群元素。
        mutated = tuple(
            tuple(
                b.group.exponent(b.group.g, 12345)
                if i == 0 and j == 0 else c
                for j, c in enumerate(row)
            )
            for i, row in enumerate(b.table_a.commitments)
        )
        bad_table_a = PublicTable(b.ha, b.table_a.audit_ids, mutated)
        result = verify_row(
            b.group, b.rel, b.links[0], bad_table_a, b.table_b, b.proof.rows[0]
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, PROOF_INVALID)
        self.assertTrue(result.context_ok)  # 上下文摘要不含承诺
        self.assertFalse(result.equation_ok)

    def test_tampered_response_rejected(self):
        b = helpers.build_bundle()
        q = b.q
        bad_proof = dataclasses.replace(
            b.proof.rows[0], response=(b.proof.rows[0].response + 1) % q
        )
        result = verify_row(
            b.group, b.rel, b.links[0], b.table_a, b.table_b, bad_proof
        )
        self.assertEqual(result.code, PROOF_INVALID)
        self.assertFalse(result.equation_ok)

    def test_malformed_proof_shape_rejected(self):
        b = helpers.build_bundle()
        bad = RowProof(
            context_digest=b.proof.rows[0].context_digest,
            challenge=b.proof.rows[0].challenge,
            nonce=b.proof.rows[0].nonce,
            response=b.q,  # 响应超出 [0,q)
        )
        result = verify_row(
            b.group, b.rel, b.links[0], b.table_a, b.table_b, bad
        )
        self.assertFalse(result.ok)
        self.assertIn(result.code, {"PROOF_MALFORMED", PROOF_INVALID})

    def test_proof_under_different_group_params_does_not_verify(self):
        b = helpers.build_bundle()
        other_group = generate_group_params(q_bits=24, rng=random.Random(2026))
        report = verify_relation(
            other_group, b.rel, b.table_a, b.table_b, b.proof
        )
        self.assertFalse(report.ok)
        self.assertTrue(
            all(r.code in {CONTEXT_MISMATCH, PROOF_INVALID, "PROOF_MALFORMED"}
                for r in report.results)
        )


class TestSerializationAndPrivacy(unittest.TestCase):
    def test_json_roundtrip_verifies(self):
        b = helpers.build_bundle()
        text = proof_to_json(b.proof)
        restored = proof_from_json(text)
        self.assertEqual(len(restored.rows), len(b.proof.rows))
        report = verify_relation(
            b.group, b.rel, b.table_a, b.table_b, restored
        )
        self.assertTrue(report.ok, msg=report.summary())

    def test_proof_payload_contains_no_values_or_blinds(self):
        group = helpers.GROUP
        ha = TableHeader("secret-table", "v1", ("secret_col",))
        hb = TableHeader("b", "v1", ("y",))
        secret_blind = 987_654_321
        secret_value = 777_123
        # 关系 x = y + 0；取 y = secret_value 使两边同值。
        rel = Relation((Term(0, 1),), 0, 0)
        sa = make_secret_table(
            ha, ["AUD-SECRET"], [[secret_value]],
            blinds=[[secret_blind]], rng=random.Random(1),
        )
        sb = make_secret_table(
            hb, ["AUD-SECRET"], [[secret_value]],
            blinds=[[111_222_333]], rng=random.Random(2),
        )
        ta, tb = sa.public(group), sb.public(group)
        link = resolve_link(ta, tb, 0, 0)
        proof = prove_single_row(group, rel, link, sa, sb, rng=random.Random(77))
        bundle_proof = RelationProof(links=(link,), rows=(proof,))
        payload = proof_to_dict(bundle_proof)
        self.assertEqual(set(payload.keys()), {"format", "links", "rows"})
        self.assertEqual(payload["format"], "audit-relation-proof/v1")
        text = proof_to_json(bundle_proof)
        self.assertNotIn(str(secret_blind), text)
        self.assertNotIn("secret_col_value", text)
        # 证明对象本身只有公开字段。
        self.assertEqual(
            [f.name for f in dataclasses.fields(proof)],
            ["context_digest", "challenge", "nonce", "response"],
        )
        # 该证明在原上下文下仍然有效（隐私测试不牺牲正确性）。
        self.assertTrue(verify_row(group, rel, link, ta, tb, proof).ok)


class TestIndependentAlgebra(unittest.TestCase):
    """不经过 verify_row/protocol 的核验分支，用原始模幂独立复核数学方程。"""

    def test_textbook_schnorr_equation_holds_independently(self):
        from audit_relation.transcript import (
            binding_context,
            fiat_shamir_challenge,
        )

        b = helpers.build_bundle()
        group = b.group
        q = b.q
        link = b.links[0]
        rp = b.proof.rows[0]
        ta, tb = b.table_a, b.table_b
        rel = b.rel

        # 独立重算组合承诺 D = Π C_A^α · C_B^{-1} · g^{-c}。
        d = 1
        for term in rel.a_terms:
            d = (
                d * pow(ta.commitments[0][term.column], term.coefficient, group.p)
            ) % group.p
        d = d * pow(tb.commitments[0][rel.b_column], -1, group.p) % group.p
        d = d * pow(group.g, (-rel.constant) % q, group.p) % group.p

        # 用公开 transcript 原语重算挑战（方程本身在本测试中手写）。
        nrel = normalize_relation(rel, q, ta.header, tb.header)
        ctx = binding_context(group, ta.header, tb.header, nrel, link)
        involved = tuple(
            ta.commitments[0][term.column] for term in nrel.a_terms
        ) + (tb.commitments[0][nrel.b_column],)
        e = fiat_shamir_challenge(ctx, involved, d, rp.nonce, q)
        self.assertEqual(rp.challenge, e)

        # 教科书核验方程：T == h^s · D^{-e} (mod p)。
        rhs = (
            pow(group.h, rp.response, group.p)
            * pow(d, (-e) % q, group.p)
        ) % group.p
        self.assertEqual(rhs, rp.nonce)

        # 证明方地面真值：盲因子差 R 确实是 D 以 h 为底的离散对数。
        r_diff = 0
        for term in nrel.a_terms:
            r_diff = (
                r_diff + term.coefficient * b.secret_a.blinds[0][term.column]
            ) % q
        r_diff = (
            r_diff - b.secret_b.blinds[0][nrel.b_column]
        ) % q
        self.assertEqual(pow(group.h, r_diff, group.p), d)

        # 活性检查：挑战错 1 时方程必须不成立，证明上面的断言不是空转。
        bad_rhs = (
            pow(group.h, rp.response, group.p)
            * pow(d, (-(e + 1)) % q, group.p)
        ) % group.p
        self.assertNotEqual(bad_rhs, rp.nonce)


if __name__ == "__main__":
    unittest.main(verbosity=2)
