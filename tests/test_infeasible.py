"""无解场景：不可触及见证、强制副作用、请求超过重数、缺失值与最近尝试。"""

import unittest

from viewupdater import (
    BaseTable,
    DeleteRequest,
    DeletableRow,
    JoinCondition,
    ProjectionColumn,
    plan_view_deletion,
    render_infeasibility,
    render_plan,
)
from viewupdater.engine import (
    REASON_FORCED_SIDE_EFFECT,
    REASON_MISSING_REQUESTED_VALUE,
    REASON_REQUEST_EXCEEDS_AVAILABLE,
    REASON_UNCOVERABLE_WITNESS,
)


def shared_row_problem():
    """r1 同时参与 (1,1) 与 (2,2) 两个不同投影值的见证。

    w0: r1(1) -- s1(1) -> (1,1)
    w1: r1(1) -- s2(1) -> (1,1)
    w2: r2(2) -- s3(2) -> (2,2)
    只有 r1 可删，且 s 表行都不可删。
    """
    r = BaseTable("R", [{"k1": 1, "a": 1}, {"k1": 2, "a": 2}], ("k1",))
    s = BaseTable(
        "S",
        [{"k2": 10, "b": 1}, {"k2": 11, "b": 1}, {"k2": 12, "b": 2}],
        ("k2",),
    )
    joins = [JoinCondition("R", "a", "S", "b")]
    projections = [ProjectionColumn("R", "a", "a"), ProjectionColumn("S", "b", "b")]
    return r, s, joins, projections


class InfeasibleScenarioTest(unittest.TestCase):
    def test_uncoverable_witness(self):
        r, s, joins, projections = shared_row_problem()
        # (2,2) 的见证由 r2、s3 组成，两者都不可删。
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((2, 2), 1)],
            [DeletableRow("R", (1,), 1)],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        self.assertIn(REASON_UNCOVERABLE_WITNESS, plan.infeasibility.reason_codes)
        ev = [e for e in plan.infeasibility.evidence if e.reason == REASON_UNCOVERABLE_WITNESS]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].projected_value, (2, 2))
        self.assertEqual(ev[0].witness_id, 2)

    def test_forced_over_reduction_of_requested_value(self):
        # 请求只消去 1 份 (1,1)，但唯一可删行 r1 一次摧毁两个 (1,1) 见证：
        # 任何能触及请求见证的删除都会过度消去，证据按强制副作用报告。
        r, s, joins, projections = shared_row_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 1)],
            [DeletableRow("R", (1,), 1)],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        codes = plan.infeasibility.reason_codes
        self.assertIn(REASON_FORCED_SIDE_EFFECT, codes)
        forced = [
            e
            for e in plan.infeasibility.evidence
            if e.reason == REASON_FORCED_SIDE_EFFECT
        ]
        self.assertTrue(forced)
        # 两个 (1,1) 见证各产生一条证据，均报告同值的过度消去。
        for ev in forced:
            self.assertEqual(ev.projected_value, (1, 1))
            changes = {row.value: row for row in ev.forced_changes}
            self.assertIn((1, 1), changes)
            self.assertEqual(changes[(1, 1)].status, "over_reduced")
            # r1 实际摧毁两个 (1,1) 见证：old 2 -> new 0，
            # 而请求只消去 1 份 => 必然过度消去 1 份。
            self.assertEqual(changes[(1, 1)].old_multiplicity, 2)
            self.assertEqual(changes[(1, 1)].new_multiplicity, 0)

    def test_forced_side_effect_three_table_interleaving(self):
        # 三表连接 R(a)-S(a,b)-T(b)。s1 同时支撑两个不同投影值的见证：
        #   r1(a1)-s1(a1,b1)-t1(b1) -> (a1,b1)
        #   r2(a2)-s1(a2,b1)-t1(b1) -> (a2,b1)
        # 注意等值连接要求 s1 的 a 同时等于 a1 和 a2，无法同一行实现，
        # 因此让 s 表有两行共享 b1，可删的只有 s2（a2,b1）：删 s2 只影响
        # (a2,b1)。要制造“同一行参与不同投影值”，改为 T 行 t1 被两个见证
        # 共享（b 相同），t1 是唯一可删行：删 t1 同时摧毁两个不同投影值。
        r = BaseTable("R", [{"k1": "r1", "a": "a1"}, {"k1": "r2", "a": "a2"}], ("k1",))
        sx = BaseTable(
            "S",
            [{"k2": "s1", "a": "a1", "b": "b1"}, {"k2": "s2", "a": "a2", "b": "b1"}],
            ("k2",),
        )
        t = BaseTable("T", [{"k3": "t1", "b": "b1"}], ("k3",))
        joins = [
            JoinCondition("R", "a", "S", "a"),
            JoinCondition("S", "b", "T", "b"),
        ]
        projections = [
            ProjectionColumn("R", "a", "ra"),
            ProjectionColumn("T", "b", "tb"),
        ]
        plan = plan_view_deletion(
            [r, sx, t], joins, projections,
            [DeleteRequest(("a1", "b1"), 1)],
            [DeletableRow("T", ("t1",), 3)],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        self.assertIn(REASON_FORCED_SIDE_EFFECT, plan.infeasibility.reason_codes)
        ev = [e for e in plan.infeasibility.evidence if e.reason == REASON_FORCED_SIDE_EFFECT]
        self.assertTrue(ev)
        collateral_values = {row.value for row in ev[0].forced_changes}
        self.assertIn(("a2", "b1"), collateral_values)

    def test_request_exceeds_available(self):
        r, s, joins, projections = shared_row_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 9)],
            [DeletableRow("R", (1,), 1)],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        self.assertIn(
            REASON_REQUEST_EXCEEDS_AVAILABLE,
            plan.infeasibility.reason_codes,
        )

    def test_missing_requested_value(self):
        r, s, joins, projections = shared_row_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((9, 9), 1)],
            [DeletableRow("R", (1,), 1)],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        self.assertIn(REASON_MISSING_REQUESTED_VALUE, plan.infeasibility.reason_codes)

    def test_closest_attempt_minimizes_violation_then_cost(self):
        r, s, joins, projections = shared_row_problem()
        # 无法消去 (2,2)；最近尝试是空删除（remaining=1, side=0, cost=0），
        # 因为删 r1 会带来 side_effects=2（摧毁两个 (1,1) 见证）。
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((2, 2), 1)],
            [DeletableRow("R", (1,), 1)],
        )
        self.assertFalse(plan.feasible)
        closest = plan.infeasibility.closest_attempt
        self.assertEqual(closest.remaining_deficit, 1)
        self.assertEqual(closest.side_effects, 0)
        self.assertEqual(closest.selected, ())
        self.assertEqual(closest.total_cost, 0.0)
        diffs = {row.value: row for row in closest.differences}
        self.assertEqual(diffs[(2, 2)].status, "deficit")
        self.assertEqual(diffs[(2, 2)].old_multiplicity, 1)
        self.assertEqual(diffs[(2, 2)].new_multiplicity, 1)
        self.assertEqual(diffs[(2, 2)].requested_elimination, 1)

    def test_report_renders_for_infeasible_plan(self):
        r, s, joins, projections = shared_row_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((2, 2), 1)],
            [DeletableRow("R", (1,), 1)],
        )
        text = render_plan(plan)
        self.assertIn("无解", text)
        self.assertIn("最接近可行的尝试", text)
        self.assertIn("uncoverable_witness", render_infeasibility(plan.infeasibility))


if __name__ == "__main__":
    unittest.main()
