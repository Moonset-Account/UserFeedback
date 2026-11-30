"""端到端综合场景：多协作方、批次掩码、公开约束、隔离与 witness 全链路。"""

import unittest

from cleanroom_gate import (
    GateInput,
    LinEqn,
    Measurement,
    MergeGroup,
    ProtectedCombo,
    ReleaseGate,
)
from cleanroom_gate.models import mask_var

from tests._helpers import (
    assert_valid_witness,
    combo_value,
    satisfies,
    view_equations,
)


class EndToEndTest(unittest.TestCase):
    def test_full_cleanroom_round(self):
        # 域 F7，业务列 revenue / region / segment
        p = 7
        cols = ("revenue", "region", "segment")

        # 公开约束：region + segment 的某种线性关系（业务合规口径）
        constraints = (LinEqn({"region": 1, "segment": 2}, 3),)

        # 批次 b1 的共享掩码 r（旧掩码在同批仍是同一未知量）
        r_b1 = mask_var("b1", "r")
        # 重开批次 b2 产生独立掩码 s
        s_b2 = mask_var("b2", "s")

        # 基于一组真实合成赋值构造，保证视图相容：
        # revenue=2, region=1, segment=1；r=5（b1 共享掩码），s=3（b2 独立掩码）
        seen = (
            # 医院 H 已见：revenue + r = 2+5 = 0 (mod 7)
            Measurement(
                eqn=LinEqn({"revenue": 1, r_b1: 1}, 0),
                receivers=("H",), batch_id="b1", mask_tag="r", release_tag="seen",
            ),
            # 药店 P 已见：segment - s = 1-3 = -2 = 5 (mod 7)
            Measurement(
                eqn=LinEqn({"segment": 1, s_b2: -1}, 5),
                receivers=("P",), batch_id="b2", mask_tag="s", release_tag="seen",
            ),
        )

        proposed = (
            # 拟给 H：r 直读 r=5（成本 3）—— 与 H 历史式联立确定 revenue=2
            Measurement(
                eqn=LinEqn({r_b1: 1}, 5),
                receivers=("H",), batch_id="b1", mask_tag="r", cost=3,
            ),
            # 拟给 P：region + r = 1+5 = 6（成本 1）
            Measurement(
                eqn=LinEqn({"region": 1, r_b1: 1}, 6),
                receivers=("P",), batch_id="b1", mask_tag="r", cost=1,
            ),
            # 拟给 P：s 直读 s=3（成本 1）—— 与 P 历史式联立确定 segment=1
            Measurement(
                eqn=LinEqn({s_b2: 1}, 3),
                receivers=("P",), batch_id="b2", mask_tag="s", cost=1,
            ),
        )

        protected = (
            ProtectedCombo.of_columns("revenue_only", ["revenue"]),
            ProtectedCombo.of_columns("pair", ["revenue", "segment"]),
        )
        group_hp = MergeGroup("HP", ("H", "P"), min_usable={"H": 1, "P": 2})

        inp = GateInput(
            prime=p, columns=cols, public_constraints=constraints,
            measurements=seen + proposed, protected_combos=protected,
            merge_groups=(group_hp,),
        )
        gate = ReleaseGate(inp)

        # 变量空间：3 个业务列 + 2 个掩码未知量，掩码按首次出现顺序排列
        self.assertEqual(
            gate.variable_names,
            ("revenue", "region", "segment", r_b1, s_b2),
        )

        result = gate.evaluate()
        self.assertFalse(result.admitted)
        self.assertTrue(result.feasible)
        self.assertIn("isolated", result.reason)

        report = result.group_reports[0]
        # 追加前：两个受保护组合都不确定，且都带可校验 witness
        before_eqns = view_equations(inp.measurements, constraints, ("H", "P"), False)
        for verdict, combo in zip(report.before_append, protected):
            self.assertFalse(verdict.determined)
            assert_valid_witness(self, verdict.witness, before_eqns, combo, p)

        # 追加后：revenue 被确定（H 的两条式联立），pair 也整体确定
        after_names = {v.combo_name: v for v in report.after_append}
        self.assertTrue(after_names["revenue_only"].determined)
        self.assertTrue(after_names["pair"].determined)

        # 隔离结果必须满足 P 的最低可用测量数（2 条），且缓解后不再泄露
        self.assertLessEqual(len(result.isolated), 2)
        counts = {}
        isolated_ids = {id(m) for m in result.isolated}
        for i, m in enumerate(inp.measurements):
            if id(m) in isolated_ids:
                continue
            for receiver in m.receivers:
                counts[receiver] = counts.get(receiver, 0) + 1
        self.assertGreaterEqual(counts["H"], 1)
        self.assertGreaterEqual(counts["P"], 2)
        self.assertFalse(result.mitigated_reports[0].leaks_after)

        # 缓解后的安全视图仍能给出 witness（对 revenue 组合）
        mit_verdict = {
            v.combo_name: v for v in result.mitigated_reports[0].after_append
        }
        if not mit_verdict["revenue_only"].determined:
            withheld = frozenset(
                i for i, m in enumerate(inp.measurements) if id(m) in isolated_ids
            )
            safe_eqns = view_equations(
                inp.measurements, constraints, ("H", "P"), True, withheld
            )
            assert_valid_witness(
                self, mit_verdict["revenue_only"].witness,
                safe_eqns, protected[0], p,
            )

    def test_witness_assignments_cover_and_satisfy_all_equations(self):
        # 独立校验：witness 两套赋值对视图内每条方程都成立，且仅受保护结果不同
        p = 5
        r = mask_var("b7", "k")
        seen = Measurement(
            eqn=LinEqn({"c1": 1, r: 1}, 4),
            receivers=("X",), batch_id="b7", mask_tag="k", release_tag="seen",
        )
        prop = Measurement(
            eqn=LinEqn({"c2": 1, r: -1}, 2),
            receivers=("Y",), batch_id="b7", mask_tag="k",
        )
        combo = ProtectedCombo.of_columns("secret", ["c1", "c2"])
        inp = GateInput(
            prime=p, columns=("c1", "c2"), public_constraints=(),
            measurements=(seen, prop), protected_combos=(combo,),
            merge_groups=(MergeGroup("xy", ("X", "Y")),),
        )
        result = ReleaseGate(inp).evaluate()
        self.assertTrue(result.admitted)
        verdict = result.group_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        w = verdict.witness
        eqns = view_equations(inp.measurements, (), ("X", "Y"), True)
        assert_valid_witness(self, w, eqns, combo, p)
        # 非保护变量可以不同，但两套赋值都必须是 F_p 合法代表元
        for assignment in (w.assignment_a, w.assignment_b):
            self.assertTrue(all(0 <= v < p for v in assignment.values()))
        # 显式验证受保护联合取值确实不同
        self.assertNotEqual(
            combo_value(w.assignment_a, combo, p),
            combo_value(w.assignment_b, combo, p),
        )
        # 两套赋值都满足每条测量式
        for assignment in (w.assignment_a, w.assignment_b):
            for _, eqn in eqns:
                self.assertTrue(satisfies(assignment, eqn, p))


if __name__ == "__main__":
    unittest.main()
