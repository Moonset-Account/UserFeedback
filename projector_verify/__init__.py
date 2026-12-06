"""projector_verify —— 定频投影机屏摄条纹周期/亮拍数联合校验模块。

公开 API 速览::

    from projector_verify import (
        Case, Segment, Row, PeriodRange, BeatBounds, load_case,
        verify_case, inspect_candidate, predict_label,
    )

完整模型约定见模块文档与 README.md。仅依赖 Python 标准库。
"""

from __future__ import annotations

from .model import (
    BeatBounds,
    Case,
    CaseFormatError,
    PeriodRange,
    Row,
    Segment,
    case_from_dict,
    dump_case,
    load_case,
    normalize_label,
)
from .engine import (
    Candidate,
    CandidateLimitError,
    CandidateView,
    EquivalenceGroup,
    PeriodAnalysis,
    RowPrediction,
    VerificationReport,
    Verdict,
    analyze_period,
    best_phases,
    feasible_phases,
    inspect_candidate,
    observation_signature,
    phase_mismatches,
    phase_runs,
    predict_label,
    row_predictions,
    verify_case,
)
from .synthetic import (
    generate_case,
    generate_clip,
    narrative_alias_case,
    narrative_mismatch_case,
    narrative_same_device_case,
)

__version__ = "1.0.0"

__all__ = [
    # 数据模型 / IO
    "Row",
    "Segment",
    "Case",
    "PeriodRange",
    "BeatBounds",
    "CaseFormatError",
    "load_case",
    "case_from_dict",
    "dump_case",
    "normalize_label",
    # 引擎
    "Candidate",
    "CandidateView",
    "EquivalenceGroup",
    "PeriodAnalysis",
    "RowPrediction",
    "VerificationReport",
    "Verdict",
    "CandidateLimitError",
    "predict_label",
    "row_predictions",
    "phase_mismatches",
    "best_phases",
    "analyze_period",
    "feasible_phases",
    "phase_runs",
    "verify_case",
    "inspect_candidate",
    "observation_signature",
    # 合成数据
    "generate_clip",
    "generate_case",
    "narrative_same_device_case",
    "narrative_alias_case",
    "narrative_mismatch_case",
    "__version__",
]
