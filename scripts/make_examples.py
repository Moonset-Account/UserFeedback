#!/usr/bin/env python3
"""生成 examples/ 下的合成示例案件（离线、确定性、仅用于文档与手工演示）。

运行：``python3 scripts/make_examples.py``
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from projector_verify.model import dump_case  # noqa: E402
from projector_verify.synthetic import generate_case  # noqa: E402


def main() -> int:
    examples = ROOT / "examples"
    examples.mkdir(exist_ok=True)

    # 稠密余数覆盖：真实 P=100µs、k=37，三段独立跨零相位；
    # 候选范围 [90,110] 内唯一恢复 (100,37) 与唯一相位。
    dense_case, clips = generate_case(
        period_range=(90, 110),
        period=100,
        beats=37,
        n_rows=700,
        span_periods=14.0,
        occlusion_rate=0.0,
        seed=7,
        wrap_phases=True,
    )
    dense_case.name = "example_same_device_unique"
    path = examples / "case_same_device.json"
    dump_case(dense_case, path)
    print(f"wrote {path}")
    for clip in clips:
        print(
            f"  {clip.segment.name}: true P={clip.true_period} "
            f"K={clip.true_beats} phase={clip.true_phase}"
        )

    # 带少量遮挡的真实 µs 尺度聚焦案件：展示稀疏采样下的多候选/别名报告。
    real_case, _ = generate_case(
        period_range=(16640, 16690),
        period=16667,
        beats=4200,
        n_rows=260,
        span_periods=8.0,
        occlusion_rate=0.06,
        seed=20261207,
        wrap_phases=True,
    )
    real_case.name = "example_real_scale_ambiguous"
    path2 = examples / "case_real_scale.json"
    dump_case(real_case, path2)
    print(f"wrote {path2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
