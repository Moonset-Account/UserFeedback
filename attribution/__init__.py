"""复印件周期浅痕 · 设备归属核验库。

公开 API 速览::

    from attribution import (
        DeviceSpec, Mark, PageObservation, Stack,
        verify_common_job, analyze_stack, analyze_pages,
        predict_positions, circular_distance, mod_circle,
        preset_catalog, generate_job, simulate_page, split_two_stacks,
    )

典型用法见 README.md 与 scripts/demo_scenarios.py。
"""

from .model import (
    DIRECTION_FORWARD,
    DIRECTION_REVERSE,
    DeviceSpec,
    Mark,
    PageObservation,
    Stack,
)
from .geometry import (
    PredictedMark,
    circular_distance,
    circular_mean,
    implied_phase,
    mod_circle,
    predict_positions,
)
from .matching import Pair, match_observations, hungarian_min_assignment
from .engine import (
    CandidateReport,
    DeviceExclusion,
    Hypothesis,
    PageReport,
    VerificationResult,
    analyze_pages,
    analyze_stack,
    evaluate_hypothesis,
    render_report,
    search_candidates,
    verify_common_job,
)
from .synthetic import (
    GeneratedJob,
    generate_job,
    preset_catalog,
    simulate_page,
    split_two_stacks,
    strip_job_index,
)

__version__ = "1.0.0"

__all__ = [
    # 数据模型
    "DeviceSpec",
    "Mark",
    "PageObservation",
    "Stack",
    "DIRECTION_FORWARD",
    "DIRECTION_REVERSE",
    # 几何与复算
    "PredictedMark",
    "predict_positions",
    "mod_circle",
    "circular_distance",
    "circular_mean",
    "implied_phase",
    # 匹配
    "Pair",
    "match_observations",
    "hungarian_min_assignment",
    # 引擎与结果
    "Hypothesis",
    "CandidateReport",
    "PageReport",
    "DeviceExclusion",
    "VerificationResult",
    "verify_common_job",
    "analyze_stack",
    "analyze_pages",
    "search_candidates",
    "evaluate_hypothesis",
    "render_report",
    # 合成数据
    "preset_catalog",
    "generate_job",
    "simulate_page",
    "split_two_stacks",
    "strip_job_index",
    "GeneratedJob",
    "__version__",
]
