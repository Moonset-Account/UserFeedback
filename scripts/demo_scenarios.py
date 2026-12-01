#!/usr/bin/env python3
"""本地合成场景演示：运行设备归属核验库的典型与边界场景。

用法（在仓库根目录）::

    python3 scripts/demo_scenarios.py

全部数据由 attribution.synthetic 在本地按同一几何模型生成，不联网、
不读取任何外部材料。脚本内含关键结论断言，失败时以非零码退出。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution import (  # noqa: E402
    DeviceSpec,
    Mark,
    PageObservation,
    Stack,
    analyze_stack,
    generate_job,
    preset_catalog,
    split_two_stacks,
    strip_job_index,
    verify_common_job,
)


def line(title: str) -> None:
    print("\n" + "#" * 76)
    print(f"# {title}")
    print("#" * 76)


def main() -> int:
    catalog = preset_catalog()

    # 场景 1：两叠纸来自同一连续作业（干净、零误差），严格按给定两叠顺序编号。
    line("场景 1：正常场景 —— 两叠同一连续作业（6 页，A 3 页 / B 3 页）")
    dev_a = catalog[0]
    job = generate_job(dev_a, direction=1, spacing=300.0, phase=12.5,
                       page_count=6, seed=2026)
    a, b = split_two_stacks(job, first_count=3)
    a_ordered, b_ordered = strip_job_index(a), strip_job_index(b)
    res1 = verify_common_job(a_ordered, b_ordered, catalog, max_missing=0, max_extra=0)
    print(res1.report_text())
    assert res1.accepted, "场景 1 应接受共同作业假设"
    h = res1.best.hypothesis
    assert (h.device_id, h.direction, h.spacing, h.gap) == ("DEV-A", 1, 300.0, 3)
    assert abs(h.phase - 12.5) < 1e-9

    # 场景 2：带测量误差、漏记与多记，预算按整个作业合计。
    line("场景 2：噪声 + 作业合计漏记/多记预算")
    job2 = generate_job(dev_a, direction=1, spacing=300.0, phase=12.5,
                        page_count=6, noise=0.2, error=0.35, seed=7,
                        miss_probability=0.15, extra_count=1, extra_error=0.2)
    a2, b2 = split_two_stacks(job2, first_count=3)
    res2 = verify_common_job(a2, b2, catalog, max_missing=6, max_extra=6)
    print(res2.conclusion)
    print(f"  最佳计数：匹配 {res2.best.matched_count}，漏记 {res2.best.missing_count}，"
          f"多记 {res2.best.extra_count}，最大残差 {res2.best.max_residual:.4f}")
    assert res2.accepted
    assert res2.best.hypothesis.device_id == "DEV-A"

    # 场景 3：单页歧义 —— 一张纸可匹配多台设备。
    line("场景 3：单页歧义（同一观测痕迹可被两台不同周长设备解释）")
    p_long = DeviceSpec("P-LONG", 240.0, (60.0,), (297.0,))
    p_short = DeviceSpec("P-SHORT", 120.0, (60.0,), (297.0,))
    page = PageObservation("single", (40.0, 160.0), (Mark(100.0, 0.2),))
    single = analyze_stack(Stack("ONE-PAGE", (page,)), [p_long, p_short])
    for c in single:
        print(f"  {c.hypothesis.device_id}: 差异={c.discrepancy} "
              f"(漏{c.missing_count}/多{c.extra_count}) θ={c.hypothesis.phase:.3f}")
    assert {c.hypothesis.device_id for c in single if c.discrepancy == 0} == {
        "P-LONG", "P-SHORT"
    }

    # 场景 4：跨叠相位被任意重置（两独立作业伪装成两叠）-> 排除并给证据。
    line("场景 4：反例 —— 同设备同间隔但跨叠起始相位被重置")
    job_a = generate_job(dev_a, direction=1, spacing=300.0, phase=10.0,
                         page_count=4, seed=4)
    job_b = generate_job(dev_a, direction=1, spacing=300.0, phase=113.0,
                         page_count=4, seed=5)
    ra, _ = split_two_stacks(job_a, 2)
    _, rb = split_two_stacks(job_b, 2)
    ra, rb = strip_job_index(ra), strip_job_index(rb)
    res4 = verify_common_job(ra, rb, [dev_a], max_missing=0, max_extra=0)
    print(res4.report_text())
    assert not res4.accepted

    # 场景 5：缺页 —— A 为 k=0,1，B 为真实 k=5,6（中间缺 3 页），
    # 证据只给栈内顺序，用有限 gap 候选搜索恢复 G=5（d=297 与 C=200 互素）。
    line("场景 5：缺页与叠间定位搜索（gap_candidates=(4,5,6)）")
    dev5 = catalog[0]
    job5 = generate_job(dev5, direction=1, spacing=297.0, phase=37.0,
                        page_count=7, seed=6)
    a5, b5 = split_two_stacks(job5, first_count=2, drop_page_indexes={2, 3, 4})
    a5n, b5n = strip_job_index(a5), strip_job_index(b5)
    res5 = verify_common_job(a5n, b5n, [dev5], max_missing=0, max_extra=0,
                             gap_candidates=(4, 5, 6))
    print(res5.conclusion)
    print(f"  恢复 G={res5.best.hypothesis.gap}，θ={res5.best.hypothesis.phase:.6f}，"
          f"差异={res5.best.discrepancy}")
    assert res5.accepted and res5.best.hypothesis.gap == 5

    line("全部演示场景断言通过：DEMO OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
