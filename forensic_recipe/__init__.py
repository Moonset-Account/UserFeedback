"""forensic_recipe —— 墨迹配方同源性取证枚举模型（纯 Python 标准库）。

公开 API
--------
数据模型:
    CaseData, CaseConfig, Colorant, Paper, Record, Recipe, Calibration
    STATUS_NECESSARILY_SAME / STATUS_POSSIBLY_SAME /
    STATUS_NECESSARILY_DIFFERENT / STATUS_CONTRADICTION / STATUS_ZH

正演与判定:
    forward_reading, evaluate_record, record_compatible

枚举与分析:
    enumerate_recipes, enumerate_calibrations
    analyze_case -> AnalysisResult
    fit_ink_standalone, fit_ink_under_calibration, StandaloneFit

IO 与合成数据:
    load_case, case_from_dict, case_to_dict, save_case
    synthetic.build_scenario, synthetic.SCENARIO_NAMES,
    synthetic.generate_all

命令行:
    python3 -m forensic_recipe.cli <case.json> [--json] [--out report.json]
    python3 -m forensic_recipe.synthetic --out data/synthetic
"""

from .model import (
    STATUS_CONTRADICTION,
    STATUS_NECESSARILY_DIFFERENT,
    STATUS_NECESSARILY_SAME,
    STATUS_POSSIBLY_SAME,
    STATUS_ZH,
    Calibration,
    CaseConfig,
    CaseData,
    Colorant,
    Paper,
    Recipe,
    Record,
    ROLE_CALIBRATION_CARD,
    ROLE_UNKNOWN_INK,
    evaluate_bands,
    evaluate_record,
    forward_reading,
    record_compatible,
)
from .enumeration import (
    AnalysisResult,
    CalibrationEvaluation,
    ContradictionDiagnosis,
    StandaloneCombo,
    StandaloneFit,
    Witness,
    analyze_case,
    enumerate_calibrations,
    enumerate_recipes,
    fit_ink_standalone,
    fit_ink_under_calibration,
    render_text_report,
)
from .io import (
    CaseFormatError,
    case_from_dict,
    case_to_dict,
    load_case,
    save_case,
    save_result,
)

__version__ = "1.0.0"

__all__ = [
    # constants
    "STATUS_CONTRADICTION",
    "STATUS_NECESSARILY_DIFFERENT",
    "STATUS_NECESSARILY_SAME",
    "STATUS_POSSIBLY_SAME",
    "STATUS_ZH",
    "ROLE_CALIBRATION_CARD",
    "ROLE_UNKNOWN_INK",
    # model
    "Calibration",
    "CaseConfig",
    "CaseData",
    "Colorant",
    "Paper",
    "Recipe",
    "Record",
    # forward / compatibility
    "evaluate_bands",
    "evaluate_record",
    "forward_reading",
    "record_compatible",
    # enumeration / analysis
    "AnalysisResult",
    "CalibrationEvaluation",
    "ContradictionDiagnosis",
    "StandaloneCombo",
    "StandaloneFit",
    "Witness",
    "analyze_case",
    "enumerate_calibrations",
    "enumerate_recipes",
    "fit_ink_standalone",
    "fit_ink_under_calibration",
    "render_text_report",
    # io
    "CaseFormatError",
    "case_from_dict",
    "case_to_dict",
    "load_case",
    "save_case",
    "save_result",
    "__version__",
]
