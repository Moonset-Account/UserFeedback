"""模型校验与三种额度的单元测试。"""

import unittest

try:  # python3 -I -m unittest discover -s tests 时 tests/ 是顶层目录
    import _bootstrap  # type: ignore  # noqa: F401
except ImportError:  # 按包方式运行时
    from tests import _bootstrap  # noqa: F401

from policy_path import ANY_POLICY, Budgets, Cert, PolicyConstraints, TrustAnchor


class BudgetsTests(unittest.TestCase):
    def test_non_negative_required(self):
        with self.assertRaises(ValueError):
            Budgets(any_policy=-1, policy_mapping=0, explicit_grace=0)
        with self.assertRaises(TypeError):
            Budgets(any_policy=True, policy_mapping=0, explicit_grace=0)  # type: ignore[arg-type]

    def test_consume_layer_floors_at_zero(self):
        budgets = Budgets(any_policy=2, policy_mapping=1, explicit_grace=0)
        once = budgets.consume_layer()
        self.assertEqual(once, Budgets(1, 0, 0))
        twice = once.consume_layer()
        self.assertEqual(twice, Budgets(0, 0, 0))
        # 下限为 0，不出现负数。
        self.assertEqual(twice.consume_layer(), Budgets(0, 0, 0))

    def test_tighten_only_never_relaxes(self):
        budgets = Budgets(any_policy=3, policy_mapping=3, explicit_grace=3)
        tighter = budgets.tighten(
            PolicyConstraints(
                inhibit_any_policy=1,
                inhibit_policy_mapping=None,
                require_explicit_policy=2,
            )
        )
        self.assertEqual(tighter, Budgets(1, 3, 2))
        # 证书给出更大的值也不能放松额度。
        not_relaxed = tighter.tighten(
            PolicyConstraints(
                inhibit_any_policy=5,
                inhibit_policy_mapping=5,
                require_explicit_policy=5,
            )
        )
        self.assertEqual(not_relaxed, Budgets(1, 3, 2))

    def test_constraints_reject_negative(self):
        with self.assertRaises(ValueError):
            PolicyConstraints(inhibit_any_policy=-1)


class CertTests(unittest.TestCase):
    def test_self_issued_auto_detected(self):
        rollover = Cert(
            cert_id="r2",
            subject="ROOT",
            issuer="ROOT",
            policies=frozenset({"P"}),
        )
        self.assertTrue(rollover.is_self_issued)
        normal = Cert(
            cert_id="c1",
            subject="SUB",
            issuer="ROOT",
            policies=frozenset({"P"}),
        )
        self.assertFalse(normal.is_self_issued)

    def test_policies_normalized_to_frozenset(self):
        cert = Cert(cert_id="c", subject="S", issuer="I", policies=["P", "P", "Q"])
        self.assertEqual(cert.policies, frozenset({"P", "Q"}))
        self.assertTrue(cert.has_explicit_policy)

    def test_wildcard_is_not_explicit(self):
        cert = Cert(
            cert_id="c",
            subject="S",
            issuer="I",
            policies=frozenset({ANY_POLICY}),
        )
        self.assertFalse(cert.has_explicit_policy)

    def test_bad_mapping_pair_rejected(self):
        with self.assertRaises(TypeError):
            Cert(
                cert_id="c",
                subject="S",
                issuer="I",
                mappings=(("only-one",),),  # type: ignore[arg-type]
            )


class AnchorTests(unittest.TestCase):
    def test_anchor_requires_concrete_policies(self):
        with self.assertRaises(ValueError):
            TrustAnchor(name="ROOT", policies=frozenset({ANY_POLICY}))
        with self.assertRaises(ValueError):
            TrustAnchor(name="ROOT", policies=frozenset())

    def test_anchor_rejects_non_string_policy(self):
        with self.assertRaises(TypeError):
            TrustAnchor(name="ROOT", policies=frozenset({123}))  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            TrustAnchor(name="ROOT", policies=frozenset({""}))

    def test_anchor_accepts_plain_iterable(self):
        anchor = TrustAnchor(name="ROOT", policies=["P1", "P1"])
        self.assertEqual(anchor.policies, frozenset({"P1"}))


if __name__ == "__main__":
    unittest.main()
