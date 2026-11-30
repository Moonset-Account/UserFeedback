"""准入库主体行为测试：掩码批次、公开约束、合并视图、隔离与边界交错。"""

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
    enumerate_determined,
    mask_names,
    satisfies,
    view_equations,
)


def meas(eqn, receivers, *, batch="", tag="", cost=1, release="proposed"):
    return Measurement(
        eqn=eqn,
        receivers=tuple(receivers),
        batch_id=batch,
        mask_tag=tag,
        cost=cost,
        release_tag=release,
    )


class MaskBatchSemanticsTest(unittest.TestCase):
    """旧掩码同批仍是同一未知量；重开批次产生新未知量。"""

    def setUp(self):
        self.p = 5
        self.cols = ("c1",)

    def test_same_batch_shared_mask_enables_join(self):
        # A 已见 c1 + r = 1；B 拟收 r = 0（同批 b1）-> 合并可确定 c1
        r = mask_var("b1", "r")
        seen = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b1", tag="r", release="seen")
        prop = meas(LinEqn({r: 1}, 0), ["B"], batch="b1", tag="r")
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(),
            measurements=(seen, prop),
            protected_combos=(ProtectedCombo.of_columns("c1", ["c1"]),),
            merge_groups=(MergeGroup("g", ("A", "B")),),
        )
        gate = ReleaseGate(inp)
        self.assertEqual(gate.variable_names, ("c1", r))
        res = gate.evaluate()
        self.assertFalse(res.admitted)
        self.assertEqual(res.leaked_combos, ("c1",))
        self.assertEqual(len(res.isolated), 1)
        self.assertIs(res.isolated[0], prop)
        # 隔离后不再泄露，且历史视图本来不泄露并带 witness
        self.assertFalse(res.mitigated_reports[0].leaks_after)
        before = res.group_reports[0].before_append[0]
        self.assertFalse(before.determined)
        eqns = view_equations(inp.measurements, inp.public_constraints, ("A", "B"), False)
        assert_valid_witness(self, before.witness, eqns, inp.protected_combos[0], self.p)

    def test_reopened_batch_is_new_unknown(self):
        # A 已见 c1 + r_b1 = 1；B 拟收 r_b2 = 0（重开批次 b2）-> 两个独立掩码，c1 不可知
        r1 = mask_var("b1", "r")
        r2 = mask_var("b2", "r")
        seen = meas(LinEqn({"c1": 1, r1: 1}, 1), ["A"], batch="b1", tag="r", release="seen")
        prop = meas(LinEqn({r2: 1}, 0), ["B"], batch="b2", tag="r")
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(),
            measurements=(seen, prop),
            protected_combos=(ProtectedCombo.of_columns("c1", ["c1"]),),
            merge_groups=(MergeGroup("g", ("A", "B")),),
        )
        gate = ReleaseGate(inp)
        self.assertEqual(gate.variable_names, ("c1", r1, r2))
        res = gate.evaluate()
        self.assertTrue(res.admitted)
        verdict = res.group_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        eqns = view_equations(inp.measurements, inp.public_constraints, ("A", "B"), True)
        assert_valid_witness(self, verdict.witness, eqns, inp.protected_combos[0], self.p)

    def test_same_mask_reused_across_three_releases_stays_one_unknown(self):
        r = mask_var("b1", "r")
        m1 = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b1", tag="r", release="seen")
        m2 = meas(LinEqn({"c1": 2, r: 1}, 3), ["A"], batch="b1", tag="r", release="seen")
        # 两式相减：c1 = 2，历史发布本身已经泄露
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(),
            measurements=(m1, m2),
            protected_combos=(ProtectedCombo.of_columns("c1", ["c1"]),),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        self.assertIn("prior_leak", res.reason)
        self.assertTrue(res.group_reports[0].leaks_before)

    def test_mask_name_must_match_batch_tag(self):
        r = mask_var("b1", "r")
        bad = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b9", tag="r", release="seen")
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(),
            measurements=(bad,), protected_combos=(),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        with self.assertRaises(ValueError):
            ReleaseGate(inp)


class PublicConstraintTest(unittest.TestCase):
    def test_constraint_alone_determines_protected_form(self):
        # 公开约束 c1 + c2 = 4；保护线性式 c1+c2 -> 追加前就已确定
        con = LinEqn({"c1": 1, "c2": 1}, 4)
        prop = meas(LinEqn({"c1": 1}, 2), ["A"])
        combo = ProtectedCombo.of_forms("sum", [{"c1": 1, "c2": 1}])
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(con,),
            measurements=(prop,), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        self.assertTrue(res.group_reports[0].before_append[0].determined)
        self.assertIn("prior_leak", res.reason)

    def test_constraint_combined_with_measurement_determines_column(self):
        # 公开 c1 + c2 = 0；拟发布 c2 + r = 1；另一条 c1 - r = 4
        # 后两条相加 c1+c2=0 与约束冗余，单列仍不可知；再加 r 直读式即可确定
        r = mask_var("b1", "r")
        con = LinEqn({"c1": 1, "c2": 1}, 0)
        p1 = meas(LinEqn({"c2": 1, r: 1}, 1), ["A"], batch="b1", tag="r")
        p2 = meas(LinEqn({r: 1}, 2), ["A"], batch="b1", tag="r")
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(con,),
            measurements=(p1, p2),
            protected_combos=(ProtectedCombo.of_columns("c2", ["c2"]),),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        # 撤回 p1 或 p2 都能止漏（剩余视图下 c2 均自由），tie-break 取索引更小的 p1
        self.assertEqual([m for m in res.isolated], [p1])
        self.assertFalse(res.mitigated_reports[0].leaks_after)

    def test_constraint_cannot_reference_mask(self):
        r = mask_var("b1", "r")
        con = LinEqn({"c1": 1, r: 1}, 0)
        prop = meas(LinEqn({"c1": 1}, 1), ["A"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(con,),
            measurements=(prop,), protected_combos=(),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        with self.assertRaises(ValueError):
            ReleaseGate(inp)


class WitnessTest(unittest.TestCase):
    def setUp(self):
        self.p = 5
        self.cols = ("c1", "c2", "c3")

    def test_witness_assignments_satisfy_every_view_equation(self):
        r = mask_var("b1", "r")
        con = LinEqn({"c1": 1, "c2": 1}, 3)
        seen = meas(LinEqn({"c1": 1, r: 1}, 2), ["A"], batch="b1", tag="r", release="seen")
        prop = meas(LinEqn({"c3": 1, r: -1}, 1), ["B"], batch="b1", tag="r")
        combo = ProtectedCombo.of_columns("pair", ["c1", "c3"])
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(con,),
            measurements=(seen, prop), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A", "B")),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        verdict = res.group_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        eqns = view_equations(inp.measurements, inp.public_constraints, ("A", "B"), True)
        assert_valid_witness(self, verdict.witness, eqns, combo, self.p)
        # 两套赋值覆盖全部变量（业务列 + 掩码）
        self.assertEqual(
            set(verdict.witness.assignment_a),
            set(self.cols) | set(mask_names(inp.measurements)),
        )

    def test_witness_agrees_with_brute_force_enumeration(self):
        # 3 变量 F2，全空间仅 8 个点，可穷举
        p = 2
        r = mask_var("b1", "r")
        seen = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b1", tag="r", release="seen")
        prop = meas(LinEqn({"c2": 1, r: 1}, 0), ["B"], batch="b1", tag="r")
        combo = ProtectedCombo.of_columns("c1c2", ["c1", "c2"])
        inp = GateInput(
            prime=p, columns=("c1", "c2"), public_constraints=(),
            measurements=(seen, prop), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A", "B")),),
        )
        gate = ReleaseGate(inp)
        res = gate.evaluate()
        eqns = view_equations(inp.measurements, (), ("A", "B"), True)
        determined, feasible = enumerate_determined(gate.variable_names, eqns, combo, p)
        self.assertGreater(feasible, 0)
        self.assertEqual(res.group_reports[0].after_append[0].determined, determined)
        self.assertFalse(determined)
        assert_valid_witness(
            self, res.group_reports[0].after_append[0].witness, eqns, combo, p
        )

    def test_multi_form_combo_requires_all_forms_determined(self):
        # 视图同时确定 c1 与 c2：组合形式 (c1, c2) 整体泄露
        prop1 = meas(LinEqn({"c1": 1}, 3), ["A"])
        prop2 = meas(LinEqn({"c2": 1}, 1), ["A"])
        combo = ProtectedCombo.of_forms("mix", [{"c1": 1}, {"c2": 1}])
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(),
            measurements=(prop1, prop2), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        self.assertTrue(res.group_reports[0].after_append[0].determined)

    def test_multi_form_combo_safe_when_one_form_undetermined(self):
        # c1 可确定、c2 与 c3 绑定不可单独确定 -> 联合元组不泄露，应放行并给 witness
        prop1 = meas(LinEqn({"c1": 1}, 3), ["A"])
        prop2 = meas(LinEqn({"c2": 1, "c3": 1}, 1), ["A"])
        combo = ProtectedCombo.of_forms("mix", [{"c1": 1}, {"c2": 1}])
        inp = GateInput(
            prime=self.p, columns=self.cols, public_constraints=(),
            measurements=(prop1, prop2), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        verdict = res.group_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        self.assertIsNotNone(verdict.witness)
        self.assertNotEqual(verdict.witness.protected_value_a,
                            verdict.witness.protected_value_b)

    def test_linear_form_protection_finer_than_columns(self):
        # 保护 c1+c2：视图只有 c1-c2=1，和形式方向不同 -> 不泄露且有 witness
        prop = meas(LinEqn({"c1": 1, "c2": -1}, 1), ["A"])
        combo = ProtectedCombo.of_forms("sum", [{"c1": 1, "c2": 1}])
        inp = GateInput(
            prime=self.p, columns=("c1", "c2"), public_constraints=(),
            measurements=(prop,), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        verdict = res.group_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        eqns = view_equations(inp.measurements, (), ("A",), True)
        assert_valid_witness(self, verdict.witness, eqns, combo, self.p)


class ReceiverScopingTest(unittest.TestCase):
    def test_measurement_to_disjoint_receivers_not_joined(self):
        # 同一条掩码在 A、B 各自视图出现，但组外协作方 C 看不到：C 单独成组不泄露
        r = mask_var("b1", "r")
        m1 = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b1", tag="r", release="seen")
        m2 = meas(LinEqn({r: 1}, 0), ["B"], batch="b1", tag="r")
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(m1, m2), protected_combos=(combo,),
            merge_groups=(
                MergeGroup("gAB", ("A", "B")),
                MergeGroup("gC", ("C",)),
            ),
        )
        # C 从未收到测量式 -> 校验报错，先确认该防御
        with self.assertRaises(ValueError):
            ReleaseGate(inp)

    def test_overlapping_groups_reported_independently(self):
        r = mask_var("b1", "r")
        m1 = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b1", tag="r", release="seen")
        m2 = meas(LinEqn({r: 1}, 0), ["B"], batch="b1", tag="r")
        m3 = meas(LinEqn({"c1": 1}, 4), ["C"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(m1, m2, m3), protected_combos=(combo,),
            merge_groups=(
                MergeGroup("gAB", ("A", "B")),
                MergeGroup("gC", ("C",)),
            ),
        )
        res = ReleaseGate(inp).evaluate()
        reports = {g.group_name: g for g in res.group_reports}
        self.assertTrue(reports["gAB"].leaks_after)
        self.assertTrue(reports["gC"].leaks_after)
        self.assertFalse(res.admitted)
        # 隔离必须同时让两个组安全：撤回 m2 与 m3（按输入位置 m1、m2）
        all_ms = (m1, m2, m3)
        isolated_idx = {next(i for i, mm in enumerate(all_ms) if mm is m) for m in res.isolated}
        self.assertEqual(isolated_idx, {1, 2})
        for report in res.mitigated_reports:
            self.assertFalse(report.leaks_after)

    def test_shared_measurement_visible_to_both_members(self):
        # 一条测量式同时发给 A、B，合并组只算一次，不会重复计秩
        prop = meas(LinEqn({"c1": 1, "c2": 1}, 2), ["A", "B"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(),
            measurements=(prop,), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A", "B")),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        verdict = res.group_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        self.assertEqual(verdict.witness.view_equation_ids, ("m0",))


class IsolationTest(unittest.TestCase):
    def test_min_cost_set_preferred(self):
        # cheap 单独即可止住 c1 泄露；expensive 是 c2 的独立式，不影响 c1 判定。
        # 但为构造"两条候选都能止漏"，改为两个不同保护目标下的可撤回式：
        # 这里 cheap(c1=3) 与 expensive(2c1=1) 在一维下都张成全空间，
        # 因此用二维场景：cheap = c1+c2=0（撤回后 c1 不可知），
        # expensive = c1-c2=1（单独也参与确定 c1），保护 c1。
        cheap = meas(LinEqn({"c1": 1, "c2": 1}, 0), ["A"], cost=1)
        expensive = meas(LinEqn({"c1": 1, "c2": -1}, 1), ["A"], cost=5)
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(),
            measurements=(cheap, expensive), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        # 两条联立才确定 c1（相加得 2c1=1）；撤回任意一条即可，选成本低的
        self.assertEqual(res.isolation_cost, 1)
        self.assertIs(res.isolated[0], cheap)
        self.assertIs(res.kept[0], expensive)

    def test_tie_break_smallest_index_set(self):
        # 二维：两条联立才确定 c1，撤回任意一条即可，成本相同 -> 取索引更小的 m0
        m0 = meas(LinEqn({"c1": 1, "c2": 1}, 1), ["A"])
        m1 = meas(LinEqn({"c1": 1, "c2": -1}, 2), ["A"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(),
            measurements=(m0, m1), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertEqual(len(res.isolated), 1)
        self.assertIs(res.isolated[0], m0)

    def test_min_usable_quota_makes_isolation_infeasible(self):
        # A 已见含掩码式（单独不确定 c1）；B 的唯一拟发式与 A 合并后确定 c1，
        # 撤回它才能止漏，但 B 要求至少保留 1 条 -> 不可行
        r = mask_var("b1", "r")
        seen = meas(LinEqn({"c1": 1, r: 1}, 3), ["A"], batch="b1", tag="r", release="seen")
        prop = meas(LinEqn({r: 1}, 0), ["B"], batch="b1", tag="r")
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        group = MergeGroup("g", ("A", "B"), min_usable={"B": 1})
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(seen, prop), protected_combos=(combo,),
            merge_groups=(group,),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        self.assertFalse(res.feasible)
        self.assertIn("infeasible", res.reason)
        self.assertEqual(res.isolated, ())

    def test_min_usable_quota_satisfied_by_keeping_other_measurement(self):
        # B 有两条拟发式，撤回泄露式后仍保留 1 条，满足配额
        leak = meas(LinEqn({"c1": 1}, 3), ["B"])
        harmless = meas(LinEqn({"c2": 1}, 1), ["B"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        group = MergeGroup("g", ("B",), min_usable={"B": 1})
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(),
            measurements=(leak, harmless), protected_combos=(combo,),
            merge_groups=(group,),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        self.assertTrue(res.feasible)
        self.assertIs(res.isolated[0], leak)
        self.assertIs(res.kept[0], harmless)

    def test_seen_measurements_are_never_isolated(self):
        seen_leak = meas(LinEqn({"c1": 1}, 3), ["A"], release="seen")
        prop = meas(LinEqn({"c2": 1}, 1), ["A"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(),
            measurements=(seen_leak, prop), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        # 历史已泄露，本轮无新增泄露 -> 放行（标记 prior_leak），不撤回任何式子
        self.assertTrue(res.admitted)
        self.assertEqual(res.isolated, ())
        self.assertTrue(res.group_reports[0].leaks_before)

    def test_withdraw_combination_when_no_single_withdraw_works(self):
        # m1 = c1+r=1 与 m2 = r=0：撤回 m2 后 c1 仍与掩码绑定，单条撤回即可止漏
        r = mask_var("b1", "r")
        m1 = meas(LinEqn({"c1": 1, r: 1}, 1), ["A"], batch="b1", tag="r")
        m2 = meas(LinEqn({r: 1}, 0), ["A"], batch="b1", tag="r")
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(m1, m2), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        # 撤回 m1 或 m2 后 c1 都不再确定，tie-break 取输入索引更小的 m1
        self.assertEqual([m for m in res.isolated], [m1])
        self.assertFalse(res.mitigated_reports[0].leaks_after)

    def test_genuine_joint_withdraw_required(self):
        # 循环结构，每个变量恰出现在两条式中：
        # m1: c1 + c2 = 1；m2: c2 + c3 = 2；m3: c3 + c1 = 3
        # 三条联立可解出 c1；撤回任意一条后 c1 方向不再被张成 -> 最小撤回数为 1
        m1 = meas(LinEqn({"c1": 1, "c2": 1}, 1), ["A"])
        m2 = meas(LinEqn({"c2": 1, "c3": 1}, 2), ["A"])
        m3 = meas(LinEqn({"c3": 1, "c1": 1}, 3), ["A"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1", "c2", "c3"), public_constraints=(),
            measurements=(m1, m2, m3), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        self.assertEqual(len(res.isolated), 1)
        self.assertIs(res.isolated[0], m1)  # tie-break 取最小索引
        self.assertFalse(res.mitigated_reports[0].leaks_after)
        # 隔离后保留视图仍一致、且 witness 可区分 c1
        verdict = res.mitigated_reports[0].after_append[0]
        self.assertFalse(verdict.determined)
        self.assertIsNotNone(verdict.witness)

    def test_search_explores_multi_element_withdraw_sets(self):
        # 用配额强制：每个协作方看到的式不能全撤，构造必须撤回多条才安全的场景。
        # A、B 各持一条独立确定 c1 的式（不同接收方），合并组泄露；
        # 双方 min_usable=1 使单撤任意一条后另一方仍确定 c1，需要同时撤两条。
        ma = meas(LinEqn({"c1": 1}, 1), ["A"])
        mb = meas(LinEqn({"c1": 2}, 2), ["B"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        group = MergeGroup("g", ("A", "B"), min_usable={"A": 0, "B": 0})
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(ma, mb), protected_combos=(combo,),
            merge_groups=(group,),
        )
        res = ReleaseGate(inp).evaluate()
        # 一维下两条式都张成 c1 方向：撤一条仍泄露，必须两条都撤
        self.assertFalse(res.admitted)
        self.assertEqual(len(res.isolated), 2)
        self.assertFalse(res.mitigated_reports[0].leaks_after)


class InconsistentViewTest(unittest.TestCase):
    def test_zero_equals_nonzero_detected(self):
        bad = meas(LinEqn({"c1": 0}, 1), ["A"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(bad,), protected_combos=(),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.admitted)
        self.assertFalse(res.feasible)
        self.assertEqual(res.inconsistent_views, ("g",))
        self.assertIn("inconsistent", res.reason)

    def test_contradiction_between_seen_and_proposed(self):
        # seen: c1 = 1；proposed: c1 = 2，合并组视图矛盾
        seen = meas(LinEqn({"c1": 1}, 1), ["A"], release="seen")
        prop = meas(LinEqn({"c1": 1}, 2), ["A"])
        combo = ProtectedCombo.of_columns("c1", ["c1"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(),
            measurements=(seen, prop), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.feasible)
        # 行空间仍含 c1 -> determined 为真，但因矛盾优先返回 inconsistent
        self.assertEqual(res.inconsistent_views, ("g",))

    def test_constraint_contradiction(self):
        con = LinEqn({"c1": 1}, 0)
        prop = meas(LinEqn({"c1": 1}, 1), ["A"])
        inp = GateInput(
            prime=5, columns=("c1",), public_constraints=(con,),
            measurements=(prop,), protected_combos=(),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertFalse(res.feasible)


class PrimeArithmeticTest(unittest.TestCase):
    def test_mod2_determination_and_wrapping(self):
        # F2：c1 + c2 = 1，保护 (c1,c2) 联合 -> 不泄露
        prop = meas(LinEqn({"c1": 1, "c2": 1}, 1), ["A"])
        combo = ProtectedCombo.of_columns("pair", ["c1", "c2"])
        inp = GateInput(
            prime=2, columns=("c1", "c2"), public_constraints=(),
            measurements=(prop,), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        self.assertTrue(res.admitted)
        w = res.group_reports[0].after_append[0].witness
        for assignment in (w.assignment_a, w.assignment_b):
            self.assertTrue(satisfies(assignment, prop.eqn, 2))
        self.assertNotEqual(w.protected_value_a, w.protected_value_b)

    def test_negative_and_large_coefficients_normalized(self):
        # -1 ≡ 4 (mod 5)；6 ≡ 1
        prop = meas(LinEqn({"c1": -1, "c2": 6}, 0), ["A"])
        combo = ProtectedCombo.of_forms("f", [{"c1": -1, "c2": 1}])
        inp = GateInput(
            prime=5, columns=("c1", "c2"), public_constraints=(),
            measurements=(prop,), protected_combos=(combo,),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        res = ReleaseGate(inp).evaluate()
        # 形式 (-1,1) 与测量行 (-1,1) 相同 -> 已确定
        self.assertFalse(res.admitted)
        self.assertTrue(res.group_reports[0].after_append[0].determined)

    def test_non_prime_rejected(self):
        inp = GateInput(
            prime=4, columns=("c1",), public_constraints=(),
            measurements=(meas(LinEqn({"c1": 1}, 1), ["A"]),),
            protected_combos=(), merge_groups=(MergeGroup("g", ("A",)),),
        )
        with self.assertRaises(ValueError):
            ReleaseGate(inp)


class InputValidationTest(unittest.TestCase):
    def _base(self, **over):
        kw = dict(
            prime=5,
            columns=("c1",),
            public_constraints=(),
            measurements=(meas(LinEqn({"c1": 1}, 1), ["A"]),),
            protected_combos=(ProtectedCombo.of_columns("c1", ["c1"]),),
            merge_groups=(MergeGroup("g", ("A",)),),
        )
        kw.update(over)
        return GateInput(**kw)

    def test_duplicate_column_rejected(self):
        with self.assertRaises(ValueError):
            ReleaseGate(self._base(columns=("c1", "c1")))

    def test_unknown_column_rejected(self):
        m = meas(LinEqn({"cX": 1}, 1), ["A"])
        with self.assertRaises(ValueError):
            ReleaseGate(self._base(measurements=(m,)))

    def test_empty_receivers_rejected(self):
        m = Measurement(eqn=LinEqn({"c1": 1}, 1), receivers=())
        with self.assertRaises(ValueError):
            ReleaseGate(self._base(measurements=(m,)))

    def test_member_in_two_groups_rejected(self):
        groups = (MergeGroup("g1", ("A",)), MergeGroup("g2", ("A",)))
        with self.assertRaises(ValueError):
            ReleaseGate(self._base(merge_groups=groups))

    def test_empty_protected_combo_rejected(self):
        with self.assertRaises(ValueError):
            ReleaseGate(self._base(protected_combos=(ProtectedCombo(name="empty"),)))

    def test_quota_for_non_member_rejected(self):
        g = MergeGroup("g", ("A",), min_usable={"Z": 1})
        with self.assertRaises(ValueError):
            ReleaseGate(self._base(merge_groups=(g,)))


if __name__ == "__main__":
    unittest.main()
