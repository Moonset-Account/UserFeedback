"""测试一：按能力语义识别 —— 裸编号不跨架构等价、未知架构待核。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest

from capaudit import GrantKind, PendingKind, Reconciler

from fixtures import build_package


class SemanticIdentificationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reconciler = Reconciler(build_package())

    def test_same_number_with_different_meaning_is_collision(self) -> None:
        collisions = dict(self.reconciler.number_collisions())
        self.assertIn(12, collisions)
        entries = dict(collisions[12])
        self.assertEqual(entries["aa64"], "net_raw")
        self.assertEqual(entries["armv7"], "setuid")

    def test_collision_tuple_sorted_and_complete(self) -> None:
        numbers = [number for number, _ in self.reconciler.number_collisions()]
        self.assertEqual(numbers, sorted(numbers))
        # 编号 7 在两架构语义一致，不算冲突
        self.assertNotIn(7, numbers)

    def test_semantic_equivalence_uses_names_not_numbers(self) -> None:
        # aa64 的 net_raw（编号12）与 armv7 的 setuid（编号12）编号相同，
        # 但语义不同，不得视作等价能力。
        aa64 = self.reconciler.audit("aa64", "normal")
        armv7 = self.reconciler.audit("armv7", "normal")

        aa64_semantics = {
            sem
            for svc in aa64.services.values()
            for sem in svc.effective
        }
        armv7_semantics = set(armv7.services["root7"].effective)

        self.assertIn("net_raw", aa64_semantics)
        self.assertIn("setuid", armv7_semantics)
        self.assertNotIn("net_raw", armv7_semantics)

        # 两架构共有的语义名 setuid 才是同一能力；armv7 上编号 12 与 7
        # 都映射到 setuid，后声明的编号 7 成为最终溯源编号
        armv7_root7 = armv7.services["root7"].effective["setuid"]
        self.assertEqual(armv7_root7.origins[0].number, 7)
        # 而 aa64 的 setuid（编号 7）与 net_raw（编号 12）语义各不相同
        self.assertEqual(
            aa64.services["agent"].effective["setuid"].origins[0].number, 7
        )

    def test_unknown_architecture_is_pending(self) -> None:
        report = self.reconciler.audit("mips-x", "normal")
        self.assertIsNone(report.architecture)
        self.assertEqual(len(report.services), 0)
        self.assertTrue(
            all(item.kind is PendingKind.UNKNOWN_ARCH for item in report.pending)
        )
        self.assertEqual(report.pending[0].architecture, "mips-x")

    def test_unknown_architecture_switch_keeps_pending(self) -> None:
        switch = self.reconciler.switch_mode("mips-x", "boot", "normal")
        self.assertIsNone(switch.architecture)
        self.assertTrue(
            all(item.kind is PendingKind.UNKNOWN_ARCH for item in switch.pending)
        )
        self.assertEqual(switch.stale_ancestor, ())
        self.assertEqual(switch.reconfirm, ())

    def test_number_collisions_attached_to_every_report(self) -> None:
        report = self.reconciler.audit("aa64", "normal")
        self.assertEqual(report.number_collisions, self.reconciler.number_collisions())


if __name__ == "__main__":
    unittest.main()
