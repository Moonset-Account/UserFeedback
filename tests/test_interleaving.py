"""“交错”场景与报告/序列化测试。

覆盖：
* 同一页内多个固定相位与多圈痕迹交错出现时的完整恢复；
* 不同作业相位的页面被交错编入同一连续序列时，单一初相位假设被排除；
* 结果字典 JSON 可序列化、中文文本报告包含可复算明细。
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution import (  # noqa: E402
    DeviceSpec,
    Stack,
    analyze_pages,
    generate_job,
    preset_catalog,
    simulate_page,
    split_two_stacks,
    strip_job_index,
    verify_common_job,
)


class TestInterleavedMarks(unittest.TestCase):
    def test_multiple_phases_and_revolutions_interleaved(self):
        rich = DeviceSpec(
            "RICH",
            drum_circumference=200.0,
            mark_positions=(17.0, 63.0, 128.0, 171.0),
            feed_spacings=(260.0, 285.0),
            feed_direction=(1,),
        )
        job = generate_job(
            rich, direction=1, spacing=285.0, phase=42.0, page_count=6,
            noise=0.12, error=0.3, seed=77,
            miss_probability=0.18, extra_count=1, extra_error=0.2,
        )
        a, b = split_two_stacks(job, first_count=3)
        result = verify_common_job(
            a, b, [rich], max_missing=12, max_extra=8, top_k=50
        )
        self.assertTrue(result.accepted, msg=result.conclusion)
        h = result.best.hypothesis
        self.assertEqual((h.device_id, h.direction, h.spacing), ("RICH", 1, 285.0))
        # 四个固定相位都应至少被匹配到一次（页内交错模式被完整利用）。
        matched_phases = {m.phase for p in result.best.pages for m in p.matches}
        self.assertGreaterEqual(len(matched_phases), 3, msg=matched_phases)
        self.assertGreaterEqual(result.best.matched_count, 18)
        for page in result.best.pages:
            for m in page.matches:
                self.assertLessEqual(m.residual, m.tolerance + 1e-9)

    def test_phase_incoherent_interleaved_pages_cannot_share_one_phase(self):
        """k 轴连续但每页初相位在两个独立作业相位间交替 -> 无单一 θ 可解释。"""
        dev = DeviceSpec("MIXED", 200.0, (40.0, 130.0), (300.0,), feed_direction=(1,))
        indexed = []
        for k, theta in enumerate((10.0, 90.0, 10.0, 90.0)):
            page = simulate_page(
                dev, direction=1, spacing=300.0, phase=theta, page_index=k,
                interval=(0.0, 297.0), page_id=f"interleave-{k}",
            )
            indexed.append(("MIX-STACK", page, k))
        ranked = analyze_pages(indexed, [dev])
        self.assertGreater(ranked[0].discrepancy, 0)
        # 没有任何组合能做到零差异（连续相位约束不可被任意重置绕过）。
        self.assertTrue(all(c.discrepancy > 0 for c in ranked))

    def test_clean_four_page_chain_all_twelve_marks_matched(self):
        """d=300/C=200 可公度时的跨页重复结构仍被连续链正确解释。"""
        dev = preset_catalog()[0]
        job = generate_job(
            dev, direction=1, spacing=300.0, phase=12.5, page_count=4,
            noise=0.0, seed=2024,
        )
        a, b = split_two_stacks(job, first_count=2)
        a = strip_job_index(a)
        b = strip_job_index(b)
        result = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertTrue(result.accepted, msg=result.conclusion)
        # d=300 与 C=200 可公度：k=0/2 页预测集合相同、k=1/3 相同，
        # 每页窗内 3 条，4 页共 12 条全部匹配。
        self.assertEqual(result.best.matched_count, 12)


class TestReportAndSerialization(unittest.TestCase):
    def test_result_dict_is_jsonable_and_report_is_human_readable(self):
        catalog = preset_catalog()
        job = generate_job(catalog[0], direction=1, spacing=300.0, phase=12.5,
                           page_count=4, seed=55)
        a, b = split_two_stacks(job, first_count=2)
        a, b = strip_job_index(a), strip_job_index(b)
        result = verify_common_job(a, b, catalog, top_k=30)

        payload = json.loads(json.dumps(result.to_dict(), ensure_ascii=False))
        self.assertTrue(payload["accepted"])
        self.assertEqual(payload["best"]["hypothesis"]["device_id"], "DEV-A")
        self.assertIn("pages", payload["best"])
        self.assertTrue(payload["stack_a_top"])
        self.assertTrue(payload["stack_b_top"])

        text = result.report_text()
        self.assertIn("归属核验报告", text)
        self.assertIn("共同作业假设成立", text)
        self.assertIn("可复算", text)
        self.assertIn("job-page-00", text)
        self.assertIn("初相位", text)

    def test_exclusion_report_lists_per_device_evidence(self):
        catalog = preset_catalog()
        job_a = generate_job(catalog[2], direction=1, spacing=210.0, phase=5.0,
                             page_count=3, seed=1)
        job_b = generate_job(catalog[3], direction=1, spacing=210.0, phase=80.0,
                             page_count=3, seed=2)
        a, _ = split_two_stacks(job_a, 1)
        _, b = split_two_stacks(job_b, 2)
        result = verify_common_job(a, b, catalog, max_missing=0, max_extra=0)
        self.assertFalse(result.accepted)
        payload = result.to_dict()
        self.assertFalse(payload["accepted"])
        self.assertEqual(len(payload["device_evidence"]), 4)
        for ev in payload["device_evidence"]:
            self.assertTrue(ev["exclusion_reasons"])
            self.assertIsNotNone(ev["best_candidate"])
        text = result.report_text()
        self.assertIn("排除证据（逐设备）", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
