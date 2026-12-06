"""核心算法正确性：与独立暴力预言机在随机/穷尽小案例上逐项比对。"""

from __future__ import annotations

import random
import sys
import unittest
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from oracle import brute_force, candidate_key_set  # noqa: E402

from projector_verify import (  # noqa: E402
    BeatBounds,
    Case,
    PeriodRange,
    Segment,
    analyze_period,
    feasible_phases,
    generate_clip,
    verify_case,
)


def _compare_with_oracle(testcase: unittest.TestCase, case: Case) -> None:
    """引擎候选集合与每个候选的逐段可行相位必须与暴力预言机完全一致。"""
    expected = brute_force(case)
    report = verify_case(case)
    actual_keys = candidate_key_set(report)
    testcase.assertEqual(
        actual_keys,
        set(expected.keys()),
        msg=(
            f"候选集合不一致\n case={case.name}\n "
            f"engine-only={sorted(actual_keys - set(expected))[:10]}\n "
            f"oracle-only={sorted(set(expected) - actual_keys)[:10]}"
        ),
    )

    # 逐候选、逐段比对全部可行相位（走公开分析 API）
    for (p, k), oracle_phases in expected.items():
        for segment in case.datasets():
            analysis = analyze_period(segment, p, case.beat_bounds)
            engine_phases = feasible_phases(analysis, k)
            testcase.assertEqual(
                engine_phases,
                oracle_phases[segment.name],
                msg=f"相位不一致 P={p} K={k} seg={segment.name}",
            )

    # with_phases=True 时 Candidate.phases 也应与预言机一致
    report_full = verify_case(case, with_phases=True)
    testcase.assertEqual(len(report_full.candidates), len(expected))
    for cand in report_full.candidates:
        key = (cand.period, cand.beats)
        testcase.assertIsNotNone(cand.phases)
        for name, phases in expected[key].items():
            testcase.assertEqual(cand.phases[name], phases,
                                 msg=f"with_phases 不一致 {cand.candidate_id} {name}")


class OracleCrossCheckTests(unittest.TestCase):
    def test_random_consistent_bundles_match_brute_force(self):
        """由真实 (P,k,跨零相位) 生成的随机三段案件：必须与暴力解完全相同。"""
        rng = random.Random(48804)
        for iteration in range(40):
            p_true = rng.randint(6, 18)
            k_true = rng.randint(1, p_true - 1)
            lo = max(1, p_true - rng.randint(0, 4))
            hi = p_true + rng.randint(0, 6)
            beat_lo = rng.choice([1, 1, 1, 2])
            beat_hi = rng.choice([None, None, p_true, rng.randint(k_true, p_true)])
            bounds = BeatBounds(beat_lo, beat_hi)

            segments = []
            calibration = None
            for name, role, seed in (
                ("clip_a", "segment", 1000 + iteration),
                ("clip_b", "segment", 2000 + iteration),
                ("calibration", "calibration", 3000 + iteration),
            ):
                clip = generate_clip(
                    name,
                    period=p_true,
                    beats=k_true,
                    phase=rng.randrange(p_true),  # 随机起相，常落在跨零位置
                    n_rows=rng.randint(15, 45),
                    span_periods=rng.uniform(2.0, 8.0),
                    jitter_us=rng.choice([0, 0, 1]),
                    occlusion_rate=rng.choice([0.0, 0.0, 0.15, 0.3]),
                    occlusion_flip_label=True,
                    seed=seed,
                    role=role,
                    time_mode=rng.choice(["stratified", "grid", "window"]),
                )
                if role == "calibration":
                    calibration = clip.segment
                else:
                    segments.append(clip.segment)

            case = Case(
                name=f"random_consistent_{iteration}",
                period_range=PeriodRange(lo, hi),
                segments=segments,
                calibration=calibration,
                beat_bounds=bounds,
            )
            _compare_with_oracle(self, case)

    def test_random_arbitrary_labels_match_brute_force(self):
        """随机明暗标签（含大量矛盾/空解）：枚举结果也必须与暴力解一致。"""
        rng = random.Random(99173)
        for iteration in range(25):
            lo = rng.randint(1, 6)
            hi = rng.randint(lo, lo + rng.randint(2, 8))
            segments = []
            calibration = None
            for name, role, seed in (
                ("a", "segment", 700 + iteration),
                ("b", "segment", 800 + iteration),
                ("cal", "calibration", 900 + iteration),
            ):
                local_rng = random.Random(seed)
                n = local_rng.randint(8, 30)
                times = [local_rng.randint(0, hi * 3) for _ in range(n)]
                labels = [local_rng.choice([True, False]) for _ in range(n)]
                occluded = [
                    local_rng.random() < 0.2 for _ in range(n)
                ]
                seg = Segment.from_arrays(
                    name, times, labels, occluded, role=role
                )
                if role == "calibration":
                    calibration = seg
                else:
                    segments.append(seg)
            case = Case(
                name=f"random_arbitrary_{iteration}",
                period_range=PeriodRange(lo, hi),
                segments=segments,
                calibration=calibration,
            )
            _compare_with_oracle(self, case)

    def test_exhaustive_tiny_label_patterns(self):
        """对固定小时间点集枚举全部 2^5 种明暗序列，逐案与暴力预言机比对。"""
        times = [0, 1, 2, 3, 4]
        for bits in product([False, True], repeat=len(times)):
            seg = Segment.from_arrays("tiny", times, list(bits))
            case = Case(
                name=f"exhaustive_{bits}",
                period_range=PeriodRange(2, 7),
                segments=[seg],
            )
            _compare_with_oracle(self, case)

    def test_exhaustive_tiny_patterns_with_occlusion(self):
        """同样的穷尽比对，但把第 2、4 行标为遮挡（标签随机仍应被忽略）。"""
        times = [0, 1, 2, 3, 4]
        occluded = [False, True, False, True, False]
        for bits in product([False, True], repeat=len(times)):
            # 遮挡行上的标签取反，若实现错误地纳入判定就会与预言机分歧
            labels = [
                (not bits[i]) if occluded[i] else bits[i] for i in range(5)
            ]
            seg = Segment.from_arrays(
                "tiny_occ", times, labels, occluded=occluded
            )
            case = Case(
                name=f"exhaustive_occ_{bits}",
                period_range=PeriodRange(2, 7),
                segments=[seg],
            )
            _compare_with_oracle(self, case)


if __name__ == "__main__":
    unittest.main(verbosity=2)
