import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evidence_reconcile import Reconciliation, Verdict


class TestNecessaryChange(unittest.TestCase):
    """同一台秤复称、未换内衬：出箱单件质量被唯一夹出（必然）。"""

    def setUp(self):
        # A=30, B=50, 皮重=20, 秤偏差 +2 -> 毛重 102 / 72
        r = Reconciliation()
        r.add_scale("S1", dev_lo=-2, dev_hi=2)
        ch = r.chain("BOX-1", tare_id="T1")
        ch.put_in("A", "ACT-IN-A")
        ch.put_in("B", "ACT-IN-B")
        ch.weigh("W1", "S1", 102)
        ch.take_out("A", "ACT-OUT-A")
        ch.weigh("W2", "S1", 72)
        self.r = r

    def test_consistent(self):
        self.assertTrue(self.r.check().feasible)

    def test_necessary(self):
        v = self.r.classify_change(["A"], 30)
        self.assertTrue(v.feasible)
        self.assertEqual(v.verdict, Verdict.NECESSARY)
        self.assertEqual((v.delta_min, v.delta_max), (30, 30))

    def test_impossible(self):
        v = self.r.classify_change(["A"], 29)
        self.assertEqual(v.verdict, Verdict.IMPOSSIBLE)


class TestPossibleChange(unittest.TestCase):
    """两次称重用不同的秤：偏差独立，出箱质量只被夹出一个区间（可能）。"""

    def setUp(self):
        r = Reconciliation()
        r.add_scale("S1", dev_lo=-2, dev_hi=2)
        r.add_scale("S2", dev_lo=-2, dev_hi=2)
        ch = r.chain("BOX-1", tare_id="T1")
        ch.put_in("A", "ACT-IN-A")
        ch.put_in("B", "ACT-IN-B")
        ch.weigh("W1", "S1", 102)
        ch.take_out("A", "ACT-OUT-A")
        ch.weigh("W2", "S2", 72)
        self.r = r

    def test_possible_midrange(self):
        # A = 30 + d2 - d1 ∈ [26, 34]
        v = self.r.classify_change(["A"], 30)
        self.assertEqual(v.verdict, Verdict.POSSIBLE)
        self.assertEqual((v.delta_min, v.delta_max), (26, 34))

    def test_possible_boundary(self):
        self.assertEqual(self.r.classify_change(["A"], 34).verdict,
                         Verdict.POSSIBLE)
        self.assertEqual(self.r.classify_change(["A"], 26).verdict,
                         Verdict.POSSIBLE)

    def test_impossible_outside_range(self):
        self.assertEqual(self.r.classify_change(["A"], 35).verdict,
                         Verdict.IMPOSSIBLE)
        self.assertEqual(self.r.classify_change(["A"], 25).verdict,
                         Verdict.IMPOSSIBLE)

    def test_known_item_weighing_pins_mass(self):
        # 追加一条单件称重（精密秤，无偏差）：A=31 被唯一确定。
        self.r.add_scale("S3", dev_lo=0, dev_hi=0)
        self.r.add_item_weighing("IA", "A", "S3", 31)
        self.assertTrue(self.r.check().feasible)
        v = self.r.classify_change(["A"], 31)
        self.assertEqual(v.verdict, Verdict.NECESSARY)
        self.assertEqual(self.r.classify_change(["A"], 30).verdict,
                         Verdict.IMPOSSIBLE)


class TestReadingPrecision(unittest.TestCase):
    """读数精度窗口的边界：gross±p/2 的四舍五入解释。"""

    def setUp(self):
        r = Reconciliation()
        r.add_scale("S1", dev_lo=0, dev_hi=0, precision=10)
        ch = r.chain("BOX-2", tare_id="T0")
        ch.weigh("W0", "S1", 0)      # 空箱：皮重 ∈ [0, 4]
        ch.put_in("A", "ACT-IN-A")
        ch.weigh("W1", "S1", 100)    # A + 皮重 ∈ [95, 104]
        self.r = r

    def test_delta_range(self):
        v = self.r.classify_change(["A"], 95)
        self.assertEqual(v.verdict, Verdict.POSSIBLE)
        self.assertEqual((v.delta_min, v.delta_max), (91, 104))

    def test_window_edges(self):
        # 皮重最大 4 -> A 最小 91；皮重最小 0 -> A 最大 104
        self.assertEqual(self.r.classify_change(["A"], 91).verdict,
                         Verdict.POSSIBLE)
        self.assertEqual(self.r.classify_change(["A"], 104).verdict,
                         Verdict.POSSIBLE)
        self.assertEqual(self.r.classify_change(["A"], 90).verdict,
                         Verdict.IMPOSSIBLE)
        self.assertEqual(self.r.classify_change(["A"], 105).verdict,
                         Verdict.IMPOSSIBLE)


class TestSameScaleReweigh(unittest.TestCase):
    """复称沿用同一台秤的偏差 vs 换秤：同样的读数，结论相反。"""

    def _build(self, shared):
        r = Reconciliation()
        r.add_scale("S1", dev_lo=-1, dev_hi=1)
        if not shared:
            r.add_scale("S2", dev_lo=-1, dev_hi=1)
        ch = r.chain("BOX-3", tare_id="T")
        ch.put_in("A", "ACT-IN-A")
        ch.weigh("W1", "S1", 10)
        ch.weigh("W2", "S1" if shared else "S2", 12)
        return r

    def test_same_scale_conflict(self):
        # 成员与皮重都未变，同一偏差变量无法同时解释 10 与 12。
        r = self._build(shared=True)
        res = r.check()
        self.assertFalse(res.feasible)
        self.assertTrue(res.conflict.individually_satisfiable)
        self.assertEqual({rec["record_id"] for rec in res.conflict.records},
                         {"W1", "W2"})

    def test_different_scales_absorb(self):
        # 两台秤各有 ±1 偏差：d2 - d1 = 2 恰好可以解释。
        r = self._build(shared=False)
        self.assertTrue(r.check().feasible)
        v = r.classify_change(["A"], 11)
        self.assertEqual(v.verdict, Verdict.POSSIBLE)
        self.assertEqual((v.delta_min, v.delta_max), (0, 11))
        self.assertEqual(r.classify_change(["A"], 12).verdict,
                         Verdict.IMPOSSIBLE)


class TestRelinedResealConflict(unittest.TestCase):
    """题面主场景：复查取出一件、换内衬后按同一封条号复称。

    每条毛重各自都可解释，联立却无解；核对模块应列出触发冲突的
    称重记录与交接动作。
    """

    def _build(self, w3_gross):
        r = Reconciliation()
        r.add_scale("S1", dev_lo=-1, dev_hi=1)
        ch = r.chain("BOX-7", tare_id="T1")
        ch.weigh("W0", "S1", 20)                 # 空箱：T1 + d = 20
        ch.put_in("A", "ACT-IN-A")
        ch.put_in("B", "ACT-IN-B")
        ch.weigh("W1", "S1", 100)                # A+B+T1+d = 100
        ch.take_out("A", "ACT-OUT-A")            # 复查临时取出 A
        ch.weigh("W2", "S1", 60)                 # B+T1+d = 60
        ch.put_in("A", "ACT-BACK-A")             # 复查完毕放回
        ch.replace_lining("T2", "ACT-RELINE")    # 换内衬
        ch.weigh("W3", "S1", w3_gross)           # 同一封条号复称
        r.add_weighing("W4", [], "T2", "S1", 22)  # 新内衬空箱：T2 + d = 22
        return r

    def test_consistent_reseal(self):
        # A=B=40, T2+d=22 -> 复称应为 102
        r = self._build(w3_gross=102)
        self.assertTrue(r.check().feasible)
        v = r.classify_change(["A"], 40)
        self.assertEqual(v.verdict, Verdict.NECESSARY)

    def test_jointly_unsatisfiable(self):
        # 复称记为 101：W0/W1 夹出 A+B=80，W4 夹出 T2+d=22，合起来要求 102。
        r = self._build(w3_gross=101)
        res = r.check()
        self.assertFalse(res.feasible)
        conflict = res.conflict
        # 每条记录各自都可解释
        self.assertTrue(conflict.individually_satisfiable)
        self.assertTrue(all(conflict.individual.values()))
        # 删除极小冲突集：W2（复查称量）与本案冲突无关，应被排除
        self.assertEqual({rec["record_id"] for rec in conflict.records},
                         {"W0", "W1", "W3", "W4"})
        # 冲突涉及的证物、皮重版本与秤
        self.assertEqual(conflict.items, ["A", "B"])
        self.assertEqual(conflict.tares, ["T1", "T2"])
        self.assertEqual(conflict.scales, ["S1"])
        # 触发冲突的交接动作：换内衬与 A 的出入箱
        action_ids = {a.action_id for a in conflict.actions}
        self.assertIn("ACT-RELINE", action_ids)
        self.assertIn("ACT-OUT-A", action_ids)
        self.assertIn("ACT-BACK-A", action_ids)

    def test_classify_on_conflicted_records(self):
        r = self._build(w3_gross=101)
        v = r.classify_change(["A"], 40)
        self.assertFalse(v.feasible)
        self.assertIsNone(v.verdict)
        self.assertIsNotNone(v.conflict)


class TestInterleavedBoxes(unittest.TestCase):
    """交错情况：证物在两个箱子之间移交，两箱称量交错共用同一台秤。"""

    def setUp(self):
        r = Reconciliation()
        r.add_scale("S1", dev_lo=0, dev_hi=0)
        r.add_scale("S2", dev_lo=0, dev_hi=0)
        b1 = r.chain("BOX-1", tare_id="P")
        b2 = r.chain("BOX-2", tare_id="Q")
        b1.weigh("E1", "S1", 10)       # 皮重 P = 10
        b2.weigh("E2", "S1", 15)       # 皮重 Q = 15
        b1.put_in("X", "A1")
        b1.put_in("Y", "A2")
        b1.weigh("W1", "S1", 50)       # X + Y = 40
        b1.take_out("X", "A3")         # X 移交 BOX-2
        b2.put_in("X", "A4")
        b2.put_in("Z", "A5")
        b2.weigh("W2", "S1", 45)       # X + Z = 30
        r.add_item_weighing("IZ", "Z", "S2", 25)  # Z = 25
        self.r = r

    def test_interleaved_chain_consistent(self):
        self.assertTrue(self.r.check().feasible)

    def test_transferred_item_pinned(self):
        v = self.r.classify_change(["X"], 5)
        self.assertEqual(v.verdict, Verdict.NECESSARY)
        self.assertEqual(self.r.classify_change(["X"], 6).verdict,
                         Verdict.IMPOSSIBLE)

    def test_remaining_item_pinned(self):
        v = self.r.classify_change(["Y"], 35)
        self.assertEqual(v.verdict, Verdict.NECESSARY)


class TestItemWeighingAndValidation(unittest.TestCase):
    def test_item_weighing_with_container(self):
        r = Reconciliation()
        r.add_scale("S", dev_lo=0, dev_hi=0)
        r.add_item_weighing("IA", "A", "S", 35, container=5)
        v = r.classify_change(["A"], 30)
        self.assertEqual(v.verdict, Verdict.NECESSARY)

    def test_unknown_item_rejected(self):
        r = Reconciliation()
        r.add_scale("S", dev_lo=0, dev_hi=0)
        r.add_item_weighing("IA", "A", "S", 10)
        with self.assertRaises(ValueError):
            r.classify_change(["NOPE"], 1)

    def test_unknown_scale_rejected(self):
        r = Reconciliation()
        r.add_weighing("W1", ["A"], "T", "GHOST", 10)
        with self.assertRaises(ValueError):
            r.check()

    def test_take_out_missing_item_rejected(self):
        r = Reconciliation()
        r.add_scale("S", dev_lo=0, dev_hi=0)
        ch = r.chain("BOX", "T")
        with self.assertRaises(ValueError):
            ch.take_out("A", "ACT")

    def test_invalid_scale_params_rejected(self):
        r = Reconciliation()
        with self.assertRaises(ValueError):
            r.add_scale("S", dev_lo=2, dev_hi=-2)
        with self.assertRaises(ValueError):
            Reconciliation(precision=0)


if __name__ == "__main__":
    unittest.main()
