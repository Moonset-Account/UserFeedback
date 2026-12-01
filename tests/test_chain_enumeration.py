"""候选链枚举测试：多路径、自签接替、缺中间凭证、环阻断。"""

import unittest

try:  # python3 -I -m unittest discover -s tests 时 tests/ 是顶层目录
    import _bootstrap  # type: ignore  # noqa: F401
except ImportError:  # 按包方式运行时
    from tests import _bootstrap  # noqa: F401

from policy_path import Cert, TrustAnchor
from policy_path.chains import enumerate_chains

ROOT = TrustAnchor(name="ROOT", policies=frozenset({"P"}))


def cert(cid, subject, issuer, **kwargs):
    return Cert(cert_id=cid, subject=subject, issuer=issuer, **kwargs)


class EnumerationTests(unittest.TestCase):
    def test_single_chain(self):
        certs = [
            cert("leaf", "LEAF", "MID", policies=frozenset({"P"})),
            cert("mid", "MID", "ROOT", policies=frozenset({"P"})),
        ]
        chains, missing = enumerate_chains(certs, ROOT, "LEAF")
        self.assertEqual(chains, (("mid", "leaf"),))
        self.assertEqual(missing, ())

    def test_leaf_may_be_cert_id_or_subject(self):
        certs = [
            cert("leaf-1", "LEAF", "ROOT", policies=frozenset({"P"})),
        ]
        by_id, _ = enumerate_chains(certs, ROOT, "leaf-1")
        by_subject, _ = enumerate_chains(certs, ROOT, "LEAF")
        self.assertEqual(by_id, by_subject)
        self.assertEqual(by_id, (("leaf-1",),))

    def test_missing_intermediate_reported(self):
        certs = [
            cert("leaf", "LEAF", "GHOST", policies=frozenset({"P"})),
        ]
        chains, missing = enumerate_chains(certs, ROOT, "LEAF")
        self.assertEqual(chains, ())
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].issuer, "GHOST")
        self.assertEqual(missing[0].subject, "LEAF")
        self.assertEqual(missing[0].partial_chain, ("leaf",))

    def test_diamond_two_complete_chains(self):
        certs = [
            cert("leaf", "LEAF", "MID", policies=frozenset({"P"})),
            cert("mid-a", "MID", "ROOT-A", policies=frozenset({"P"})),
            cert("mid-b", "MID", "ROOT-B", policies=frozenset({"P"})),
            cert("root-a", "ROOT-A", "ROOT", policies=frozenset({"P"})),
            cert("root-b", "ROOT-B", "ROOT", policies=frozenset({"P"})),
        ]
        chains, missing = enumerate_chains(certs, ROOT, "LEAF")
        self.assertEqual(
            chains,
            (
                ("root-a", "mid-a", "leaf"),
                ("root-b", "mid-b", "leaf"),
            ),
        )
        self.assertEqual(missing, ())

    def test_root_self_issued_rollover_extends_chain(self):
        certs = [
            cert("leaf", "LEAF", "MID", policies=frozenset({"P"})),
            cert("mid", "MID", "ROOT", policies=frozenset({"P"})),
            cert("root-new", "ROOT", "ROOT", policies=frozenset({"P"})),
        ]
        chains, _ = enumerate_chains(certs, ROOT, "LEAF")
        self.assertEqual(
            chains,
            (
                ("mid", "leaf"),
                ("root-new", "mid", "leaf"),
            ),
        )

    def test_cycle_is_blocked(self):
        # 机构内部自命名接替成环，visited 集合保证终止且不产生重复链。
        certs = [
            cert("leaf", "LEAF", "ROOT", policies=frozenset({"P"})),
            cert("r2", "ROOT", "ROOT", policies=frozenset({"P"})),
            cert("r3", "ROOT", "ROOT", policies=frozenset({"P"})),
        ]
        chains, _ = enumerate_chains(certs, ROOT, "LEAF")
        # leaf 直连根；r2、r3 的所有无环前缀各一次，且不含重复证书。
        for chain in chains:
            self.assertEqual(len(chain), len(set(chain)))
        self.assertIn(("leaf",), chains)
        self.assertIn(("r2", "leaf"), chains)
        self.assertIn(("r3", "leaf"), chains)

    def test_duplicate_cert_id_rejected(self):
        certs = [
            cert("x", "A", "ROOT"),
            cert("x", "B", "ROOT"),
        ]
        with self.assertRaises(ValueError):
            enumerate_chains(certs, ROOT, "A")

    def test_unknown_leaf_rejected(self):
        with self.assertRaises(ValueError):
            enumerate_chains([], ROOT, "NOBODY")


if __name__ == "__main__":
    unittest.main()
