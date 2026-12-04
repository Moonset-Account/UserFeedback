"""端到端示例：两台机器、两个轮次、交错测量下的版本差推断与补测规划。

运行（在仓库根目录）：
    python3 -I examples/usage_demo.py
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from benchmark_compare import (
    BenchmarkModel,
    Candidate,
    Observation,
)


def main() -> None:
    # 声明范围：基线 b_m in [0,100]，轮次偏移 o_r in [0,20]，版本差 d in [-50,50]
    model = BenchmarkModel(
        machine_ids=["m1", "m2"],
        round_ids=["r1", "r2"],
        baseline_min=0,
        baseline_max=100,
        offset_min=0,
        offset_max=20,
        diff_min=-50,
        diff_max=50,
    )

    observations = [
        Observation("m1", "r1", 90, treatment=False),
        Observation("m1", "r2", 100, err_low=2, err_high=2, treatment=True),
        Observation("m2", "r2", 85, treatment=False),
        Observation("m2", "r1", 93, treatment=True),
    ]

    result = model.analyze(observations)
    print("相容版本差区间: [%d, %d]，可唯一识别: %s" % (
        result.diff_min, result.diff_max, result.identifiable,
    ))
    print("下端点配置 d=%d: %s" % (
        result.low_witness.diff,
        {**result.low_witness.baselines, **result.low_witness.offsets},
    ))
    print("上端点配置 d=%d: %s" % (
        result.high_witness.diff,
        {**result.high_witness.baselines, **result.high_witness.offsets},
    ))

    candidates = [
        Candidate("m1", "r1", treatment=True),
        Candidate("m2", "r2", treatment=True),
        Candidate("m1", "r2", treatment=False),
    ]
    planning = model.plan_next(observations, candidates)
    print("\n补测选择:", planning.chosen)
    for evaluation in planning.evaluations:
        print(
            "  候选 %s: 合法结果数=%d, 最坏剩余宽度=%d, 最好剩余宽度=%d"
            % (
                evaluation.candidate,
                len(evaluation.legal_values),
                evaluation.worst_remaining_width,
                evaluation.best_remaining_width,
            )
        )


if __name__ == "__main__":
    main()
