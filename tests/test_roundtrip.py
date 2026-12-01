"""用本地合成数据做“生成 → 核验 → 复算”往返验证。"""

import json
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution import (  # noqa: E402
    DeviceSpec,
    generate_job,
    preset_catalog,
    split_two_stacks,
    strip_job_index,
    verify_common_job,
)
from attribution.geometry import circular_distance  # noqa: E402


class TestSyntheticRoundTrip(unittest.TestCase):
    def _run_case(self, device, direction, spacing, phase, *, noise=0.0, error=None,
                   page_count=6, first_count=3, max_missing=0, max_extra=0, seed=1):
        job = generate_job(
            device,
            direction=direction,
            spacing=spacing,
            phase=phase,
            page_count=page_count,
            noise=noise,
            error=error,
            seed=seed,
        )
        a, b = split_two_stacks(job, first_count)
        # 证据只给两叠与栈内顺序（去掉真实 job_index），走默认首尾相接编号。
        a = strip_job_index(a)
        b = strip_job_index(b)
        result = verify_common_job(
            a, b, [device] if device is not None else preset_catalog(),
            max_missing=max_missing,
            max_extra=max_extra,
            top_k=50,
        )
        return job, result

    def test_exact_roundtrips_across_parameter_grid(self):
        catalog = preset_catalog()
        cases = [
            (catalog[0], 1, 300.0, 12.5),
            (catalog[0], 1, 297.0, 187.0),
            (catalog[1], 1, 297.0, 63.0),
            (catalog[1], -1, 250.0, 11.0),
            (catalog[2], 1, 210.0, 90.0),
            (catalog[3], 1, 210.0, 7.75),
        ]
        for device, s, d, theta in cases:
            with self.subTest(device=device.device_id, s=s, d=d, theta=theta):
                # 题面中进纸方向是设备的给定属性：把该用例设备的声明方向
                # 固定为生成方向，求解器只在该方向内搜索。
                fixed_device = replace(device, feed_direction=s)
                job, result = self._run_case(
                    fixed_device, s, d, theta, page_count=6, first_count=3, seed=7
                )
                self.assertTrue(result.accepted, msg=result.conclusion)
                h = result.best.hypothesis
                self.assertEqual(h.device_id, device.device_id)
                self.assertEqual(h.direction, s)
                self.assertAlmostEqual(h.spacing, d, places=9)
                self.assertLess(
                    circular_distance(h.phase, theta % device.drum_circumference,
                                     device.drum_circumference),
                    1e-6,
                )
                self.assertEqual(result.best.missing_count, 0)
                self.assertEqual(result.best.extra_count, 0)
                self.assertEqual(result.best.matched_count,
                                 sum(len(p.marks) for p in job.pages))

    def test_noisy_roundtrip_with_error_radius(self):
        dev = preset_catalog()[0]
        job, result = self._run_case(
            dev, 1, 300.0, 12.5, noise=0.2, error=0.35, seed=123
        )
        self.assertTrue(result.accepted, msg=result.conclusion)
        h = result.best.hypothesis
        self.assertEqual(h.device_id, "DEV-A")
        self.assertEqual(h.direction, 1)
        self.assertAlmostEqual(h.spacing, 300.0, places=9)
        self.assertLess(
            circular_distance(h.phase, 12.5, dev.drum_circumference), 0.15
        )
        # 每条匹配残差都在观测误差半径内（引擎已按此匹配，这里再独立复核）。
        for page in result.best.pages:
            for m in page.matches:
                self.assertLessEqual(m.residual, m.tolerance + 1e-9)
        self.assertEqual(result.best.extra_count, 0)
        self.assertEqual(result.best.missing_count, 0)

    def test_result_is_json_serializable_and_deterministic(self):
        dev = preset_catalog()[0]
        job = generate_job(dev, direction=1, spacing=300.0, phase=12.5,
                           page_count=5, seed=99)
        a, b = split_two_stacks(job, 2)
        a, b = strip_job_index(a), strip_job_index(b)
        r1 = verify_common_job(a, b, preset_catalog(), top_k=50)
        r2 = verify_common_job(a, b, preset_catalog(), top_k=50)
        d1 = json.dumps(r1.to_dict(), ensure_ascii=False, sort_keys=True)
        d2 = json.dumps(r2.to_dict(), ensure_ascii=False, sort_keys=True)
        self.assertEqual(d1, d2)  # 确定性：同输入同结果
        parsed = json.loads(d1)  # 必须是合法 JSON
        self.assertTrue(parsed["accepted"])
        self.assertEqual(parsed["best"]["hypothesis"]["device_id"], "DEV-A")

    def test_hypothesis_recompute_reproduces_report_predictions(self):
        dev = preset_catalog()[1]  # DEV-B，含反向方向候选
        job = generate_job(dev, direction=-1, spacing=250.0, phase=44.0,
                           page_count=4, noise=0.05, error=0.2, seed=5)
        a, b = split_two_stacks(job, 2)
        result = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertTrue(result.accepted, msg=result.conclusion)
        h = result.best.hypothesis
        # 用公开复算入口逐页重算，位置集合应与报告中的预测完全一致。
        for pr in result.best.pages:
            recomputed = h.recompute(dev, pr.job_index, pr.interval)
            self.assertEqual(
                sorted(round(p.position, 9) for p in recomputed),
                sorted(round(p["position"], 9) for p in pr.predicted),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
