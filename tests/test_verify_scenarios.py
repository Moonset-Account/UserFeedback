"""题面核心语义的场景测试：同一连续作业、排除证据、缺页与相位连续性。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution import (  # noqa: E402
    DeviceSpec,
    Mark,
    PageObservation,
    Stack,
    analyze_stack,
    generate_job,
    preset_catalog,
    simulate_page,
    split_two_stacks,
    strip_job_index,
    verify_common_job,
)
from attribution.geometry import circular_distance, predict_positions  # noqa: E402


def safe_extra_position(preds, interval, *, gap=5.0):
    """在窗口内挑一个与所有预测位置距离足够远的额外痕迹位置。"""
    lo, hi = interval
    for x in [hi - 1.0, lo + 1.0, (lo + hi) / 2.0]:
        if all(abs(x - p.position) > gap for p in preds):
            return x
    for i in range(1, 200):
        x = lo + i * (hi - lo) / 201.0
        if all(abs(x - p.position) > gap for p in preds):
            return x
    raise RuntimeError("找不到安全的额外位置")


class TestHappyPathTwoStacks(unittest.TestCase):
    def test_clean_two_stacks_same_continuous_job(self):
        catalog = preset_catalog()
        dev = catalog[0]
        job = generate_job(dev, direction=1, spacing=300.0, phase=12.5,
                           page_count=6, seed=31)
        a, b = split_two_stacks(job, first_count=3)
        a, b = strip_job_index(a), strip_job_index(b)
        result = verify_common_job(a, b, catalog, top_k=100)
        self.assertTrue(result.accepted, msg=result.conclusion)
        h = result.best.hypothesis
        self.assertEqual((h.device_id, h.direction, h.spacing), ("DEV-A", 1, 300.0))
        self.assertAlmostEqual(h.phase, 12.5, places=9)
        self.assertEqual(h.gap, 3)  # 默认 A 3 页之后紧接 B
        self.assertEqual((result.best.missing_count, result.best.extra_count), (0, 0))
        self.assertIn("同一连续作业", result.conclusion)
        # 搜索信息如实记录组合数。
        self.assertEqual(result.search_info["pages_total"], 6)
        self.assertGreaterEqual(result.search_info["combinations_evaluated"], 10)

    def test_single_page_ambiguous_but_joint_chain_resolves_device_and_spacing(self):
        catalog = preset_catalog()
        dev_a = catalog[0]
        job = generate_job(dev_a, direction=1, spacing=300.0, phase=12.5,
                           page_count=6, seed=31)

        # 单页证据：同滚筒模板的 DEV-A 与 DEV-D（以及任意 θ 对齐）都能零差异。
        one_page = Stack("SINGLE", (job.pages[0],))
        single = analyze_stack(one_page, catalog)
        zero_devices = {c.hypothesis.device_id for c in single if c.discrepancy == 0}
        self.assertIn("DEV-A", zero_devices, msg=[(c.hypothesis.device_id, c.discrepancy) for c in single])
        self.assertIn("DEV-D", zero_devices)  # 同 C/φ，单页 k=0 与 d 无关

        # 两叠、6 页连续链 + 300 候选只存在于 DEV-A -> 唯一零差异假设。
        a, b = split_two_stacks(job, first_count=3)
        a, b = strip_job_index(a), strip_job_index(b)
        result = verify_common_job(a, b, catalog, top_k=100)
        self.assertTrue(result.accepted, msg=result.conclusion)
        zero = [c for c in result.ranked if c.discrepancy == 0]
        self.assertEqual(len(zero), 1, msg=[(c.hypothesis.device_id, c.hypothesis.spacing) for c in zero])
        self.assertEqual(zero[0].hypothesis.device_id, "DEV-A")
        self.assertEqual(zero[0].hypothesis.spacing, 300.0)

    def test_handcrafted_single_mark_matches_two_different_circumferences(self):
        # 题面“单看一张纸能匹配好几台设备”的最小构造：
        # 同一 y=100 的单痕迹，在短窗内分别可由 C=240 与 C=120 的设备解释，
        # 且窗口内都只有一次预测出现（零漏记）。
        p_long = DeviceSpec("P-LONG", 240.0, (60.0,), (297.0,), feed_direction=1)
        p_short = DeviceSpec("P-SHORT", 120.0, (60.0,), (297.0,), feed_direction=1)
        page = PageObservation("only-page", (40.0, 160.0), (Mark(100.0, 0.2),))
        ranked = analyze_stack(Stack("ONE", (page,)), [p_long, p_short])
        by_dev = {c.hypothesis.device_id: c for c in ranked}
        self.assertEqual(by_dev["P-LONG"].discrepancy, 0)
        self.assertEqual(by_dev["P-SHORT"].discrepancy, 0)


class TestJobLevelBudgets(unittest.TestCase):
    def test_miss_and_extra_budgets_aggregated_over_both_stacks(self):
        dev = preset_catalog()[0]
        s, d, theta, interval = 1, 300.0, 12.5, (0.0, 297.0)

        preds0 = predict_positions(
            circumference=dev.drum_circumference, mark_phases=dev.mark_positions,
            direction=s, spacing=d, phase=theta, page_index=0, interval=interval,
        )
        extra_x = safe_extra_position(preds0, interval)

        p0 = simulate_page(dev, direction=s, spacing=d, phase=theta, page_index=0,
                           interval=interval, missing_pred_indexes={0},
                           extra_positions=[extra_x], page_id="ctrl-0")
        p1 = simulate_page(dev, direction=s, spacing=d, phase=theta, page_index=1,
                           interval=interval, page_id="ctrl-1")
        p2 = simulate_page(dev, direction=s, spacing=d, phase=theta, page_index=2,
                           interval=interval, page_id="ctrl-2")
        p3 = simulate_page(dev, direction=s, spacing=d, phase=theta, page_index=3,
                           interval=interval, missing_pred_indexes={1}, page_id="ctrl-3")
        stack_a = Stack("A", (p0, p1))   # A 叠：1 漏记 + 1 多记
        stack_b = Stack("B", (p2, p3))   # B 叠：1 漏记

        ok = verify_common_job(stack_a, stack_b, [dev],
                               max_missing=2, max_extra=1, top_k=50)
        self.assertTrue(ok.accepted, msg=ok.conclusion)
        self.assertEqual((ok.best.missing_count, ok.best.extra_count), (2, 1))
        self.assertEqual(ok.best.hypothesis.device_id, "DEV-A")

        tight = verify_common_job(stack_a, stack_b, [dev],
                                  max_missing=1, max_extra=1, top_k=50)
        self.assertFalse(tight.accepted)
        self.assertTrue(all(not c.meets_budget(1, 1) for c in tight.ranked))
        # 预算只约束合计：把漏记预算放到 2、多记放到 0 仍应拒绝（多记 1）。
        only_miss_budget = verify_common_job(stack_a, stack_b, [dev],
                                            max_missing=2, max_extra=0)
        self.assertFalse(only_miss_budget.accepted)


class TestExclusion(unittest.TestCase):
    def test_two_stacks_from_different_devices_excluded_with_evidence(self):
        catalog = preset_catalog()
        job_a = generate_job(catalog[0], direction=1, spacing=300.0, phase=10.0,
                             page_count=4, seed=2)
        job_b = generate_job(catalog[1], direction=1, spacing=297.0, phase=77.0,
                             page_count=4, seed=3)
        a, _ = split_two_stacks(job_a, 2)
        _, b = split_two_stacks(job_b, 2)
        a, b = strip_job_index(a), strip_job_index(b)

        result = verify_common_job(a, b, catalog, max_missing=0, max_extra=0)
        self.assertFalse(result.accepted)
        self.assertIn("排除", result.conclusion)
        self.assertEqual(len(result.device_evidence), len(catalog))
        for ev in result.device_evidence:
            self.assertGreater(ev.combinations_tried, 0)
            self.assertTrue(ev.reasons)
            self.assertIsNotNone(ev.best)
        text = result.report_text()
        self.assertIn("排除证据", text)
        self.assertIn("DEV-A", text)
        self.assertIn("漏记", text)

    def test_phase_reset_at_pagination_is_not_allowed_under_default_layout(self):
        """两叠同设备同间隔，但 B 是另起相位的独立作业：默认分页必须排除。"""
        dev = preset_catalog()[0]
        job_a = generate_job(dev, direction=1, spacing=300.0, phase=10.0,
                             page_count=4, seed=4)
        job_b = generate_job(dev, direction=1, spacing=300.0, phase=113.0,
                             page_count=4, seed=5)
        a, _ = split_two_stacks(job_a, 2)
        _, b = split_two_stacks(job_b, 2)
        a, b = strip_job_index(a), strip_job_index(b)

        default = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertFalse(default.accepted)
        self.assertGreater(default.best.discrepancy, 0)

        # 在有限 gap 候选 0..11 内也不存在能桥接相位差的 G（300G mod 200
        # 只能取 0/100，而所需 θ 交集为空），仍然排除。
        searched = verify_common_job(
            a, b, [dev], max_missing=0, max_extra=0,
            gap_candidates=range(0, 12),
        )
        self.assertFalse(searched.accepted)

    def test_explicit_gap_search_can_model_a_real_boundary_gap(self):
        """当相位差恰好等价于某个候选 G 时，显式 gap 搜索给出可复算假设；
        而严格默认分页（G=2）按“不得另选相位”的证据顺序予以排除。"""
        dev = preset_catalog()[0]
        job_a = generate_job(dev, direction=1, spacing=300.0, phase=10.0,
                             page_count=4, seed=7)
        # θ_B = θ_A + 1*300 mod 200 = 110：与 G=1 的连续链相位完全等价。
        job_b = generate_job(dev, direction=1, spacing=300.0, phase=110.0,
                             page_count=4, seed=8)
        a, _ = split_two_stacks(job_a, 2)
        _, b = split_two_stacks(job_b, 2)
        a, b = strip_job_index(a), strip_job_index(b)

        strict = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertFalse(strict.accepted)  # 默认 G=2 不满足连续相位

        bridged = verify_common_job(
            a, b, [dev], max_missing=0, max_extra=0, gap_candidates=(0, 1, 2, 3)
        )
        self.assertTrue(bridged.accepted, msg=bridged.conclusion)
        self.assertEqual(bridged.best.hypothesis.gap, 1)
        self.assertEqual(bridged.best.discrepancy, 0)


class TestMissingPagesAndGap(unittest.TestCase):
    def test_missing_pages_via_explicit_job_index(self):
        dev = preset_catalog()[0]
        # d=297 与 C=200 互素，页步 G 可被唯一分辨。
        job = generate_job(dev, direction=1, spacing=297.0, phase=37.0,
                           page_count=7, seed=6)
        a, b = split_two_stacks(job, first_count=2, drop_page_indexes={2, 3, 4})
        self.assertEqual([p.job_index for p in b.pages], [5, 6])

        result = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertTrue(result.accepted, msg=result.conclusion)
        h = result.best.hypothesis
        self.assertEqual((h.device_id, h.direction, h.spacing), ("DEV-A", 1, 297.0))
        self.assertLess(circular_distance(h.phase, 37.0, 200.0), 1e-6)
        self.assertEqual(h.gap, None)  # 页自带显式序号，无需 G

    def test_gap_candidates_recover_true_boundary_and_reject_wrong_range(self):
        dev = preset_catalog()[0]
        job = generate_job(dev, direction=1, spacing=297.0, phase=37.0,
                           page_count=7, seed=6)
        a, b = split_two_stacks(job, first_count=2, drop_page_indexes={2, 3, 4})
        a_n, b_n = strip_job_index(a), strip_job_index(b)

        found = verify_common_job(
            a_n, b_n, [dev], max_missing=0, max_extra=0,
            gap_candidates=(4, 5, 6), top_k=50,
        )
        self.assertTrue(found.accepted, msg=found.conclusion)
        self.assertEqual(found.best.hypothesis.gap, 5)
        self.assertEqual(found.best.discrepancy, 0)
        # 接受假设对 B 叠每页都能零残差复算。
        dev_by_id = {d.device_id: d for d in [dev]}
        for pr in found.best.pages:
            if pr.stack_id == "STACK-B":
                self.assertEqual(pr.missing_count, 0)
                self.assertEqual(pr.extra_count, 0)
                self.assertTrue(all(m.residual < 1e-9 for m in pr.matches))

        wrong = verify_common_job(
            a_n, b_n, [dev], max_missing=0, max_extra=0,
            gap_candidates=(2, 3, 4), top_k=50,
        )
        self.assertFalse(wrong.accepted)
        self.assertGreater(wrong.best.discrepancy, 0)


class TestDirectionAndSpacingCandidates(unittest.TestCase):
    # 三个相位的弧段间隔 46/65/89 互不相等 -> 模板无镜像/旋转对称，
    # 进纸方向可由痕迹链唯一分辨（1~2 个相位的模板存在方向-相位规范冗余，
    # 那时方向本就应由设备声明给出，见 README 的可辨识性说明）。
    CHIRAL_PHASES = (17.0, 63.0, 128.0)

    def test_reverse_direction_recovered_from_chiral_template(self):
        dev = DeviceSpec("CHIRAL", 200.0, self.CHIRAL_PHASES, (260.0, 270.0),
                         feed_direction=(1, -1))
        job = generate_job(dev, direction=-1, spacing=260.0, phase=20.0,
                           page_count=5, seed=14)
        a, b = split_two_stacks(job, 2)
        result = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertTrue(result.accepted, msg=result.conclusion)
        self.assertEqual(result.best.hypothesis.direction, -1)
        self.assertAlmostEqual(result.best.hypothesis.spacing, 260.0)
        self.assertLess(
            circular_distance(result.best.hypothesis.phase, 20.0, 200.0), 1e-6
        )
        # 错误方向只能得到高差异候选。
        wrong_dir = [c for c in result.ranked if c.hypothesis.direction == 1]
        self.assertTrue(wrong_dir and wrong_dir[0].discrepancy > 0)

    def test_device_declared_forward_only_constrains_search(self):
        dev_fwd = DeviceSpec("CHIRAL-FWD", 200.0, self.CHIRAL_PHASES, (260.0,),
                              feed_direction=(1,))
        # 证据按反向进纸生成，而设备声明只允许正向 -> 零预算下必须排除。
        job = generate_job(dev_fwd, direction=-1, spacing=260.0, phase=20.0,
                           page_count=5, seed=15)
        a, b = split_two_stacks(job, 2)
        result = verify_common_job(a, b, [dev_fwd], max_missing=0, max_extra=0)
        self.assertFalse(result.accepted)
        self.assertEqual(result.device_evidence[0].combinations_tried, 1)  # 仅 +1 × 1 d
        self.assertGreater(result.best.discrepancy, 0)

        dev_both = DeviceSpec("CHIRAL-BOTH", 200.0, self.CHIRAL_PHASES, (260.0,),
                               feed_direction=(1, -1))
        result2 = verify_common_job(a, b, [dev_both], max_missing=0, max_extra=0)
        self.assertTrue(result2.accepted, msg=result2.conclusion)
        self.assertEqual(result2.best.hypothesis.direction, -1)

    def test_single_phase_template_direction_is_gauge_absorbed_by_phase(self):
        """单相位模板下 s 与 θ 存在规范冗余：声明 +1 的设备仍可用某个 θ
        完美复算反向生成的数据——这是几何可辨识性边界而非库错误；
        库返回的假设始终在设备声明方向内且可完整复算。"""
        dev = DeviceSpec("SINGLE", 180.0, (45.0,), (260.0,), feed_direction=(1,))
        job = generate_job(dev, direction=-1, spacing=260.0, phase=20.0,
                           page_count=4, seed=15)
        a, b = split_two_stacks(job, 2)
        result = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertTrue(result.accepted, msg=result.conclusion)
        self.assertEqual(result.best.hypothesis.direction, 1)  # 严格使用声明方向
        self.assertEqual(result.best.discrepancy, 0)
        for pr in result.best.pages:
            self.assertEqual(pr.missing_count, 0)
            self.assertEqual(pr.extra_count, 0)

    def test_true_spacing_must_be_in_finite_candidates(self):
        restricted = DeviceSpec("D-RESTRICT", 200.0, (50.0, 140.0), (297.0,),
                                feed_direction=(1,))
        job = generate_job(restricted, direction=1, spacing=300.0, phase=8.0,
                           page_count=5, seed=16)
        a, b = split_two_stacks(job, 2)
        rejected = verify_common_job(a, b, [restricted], max_missing=0, max_extra=0)
        self.assertFalse(rejected.accepted)

        opened = DeviceSpec("D-RESTRICT", 200.0, (50.0, 140.0), (297.0, 300.0),
                            feed_direction=(1,))
        accepted = verify_common_job(a, b, [opened], max_missing=0, max_extra=0)
        self.assertTrue(accepted.accepted, msg=accepted.conclusion)
        self.assertEqual(accepted.best.hypothesis.spacing, 300.0)


class TestDegenerateInputs(unittest.TestCase):
    def test_all_pages_without_marks_does_not_crash_and_is_excluded(self):
        dev = preset_catalog()[0]
        pages = [
            PageObservation("empty-0", (0.0, 297.0), ()),
            PageObservation("empty-1", (0.0, 297.0), ()),
        ]
        a = Stack("A", (pages[0],))
        b = Stack("B", (pages[1],))
        result = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertFalse(result.accepted)
        self.assertIn("排除", result.conclusion)
        text = result.report_text()  # 报告渲染也不应出错
        self.assertIn("核验报告", text)

    def test_bad_budgets_raise(self):
        dev = preset_catalog()[0]
        page = PageObservation("p", (0.0, 10.0), (Mark(1.0),))
        s = Stack("A", (page,))
        with self.assertRaises(ValueError):
            verify_common_job(s, s, [dev], max_missing=-1)
        with self.assertRaises(TypeError):
            verify_common_job("not-a-stack", s, [dev])  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main(verbosity=2)
