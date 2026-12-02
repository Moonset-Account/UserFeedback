"""cardjoin —— 离线三列等值联接基数校验库。

公开 API 一览::

    from cardjoin import (
        Column, Marginal, TableStats, Predicate, JoinSpec, JoinRequest,
        analyze_join, analyze, check_table, enumerate_instances,
        InfeasibleStatsError, SpecError, ScaleLimitError, CardJoinError,
        JoinResult, Endpoint, SampleTable, SampleRow, JoinGroup,
        build_demo_request, render_report,
    )

库只依赖 Python 标准库，Python >= 3.11（开发与验证环境为 3.11.6）。
"""

from .model import (
    PROFILE_MAX_ALLOWED_ROWS,
    PROFILE_MAX_ROWS,
    PROFILE_MAX_VALUES_PER_COLUMN,
    CardJoinError,
    Column,
    Endpoint,
    InfeasibleStatsError,
    JoinGroup,
    JoinRequest,
    JoinResult,
    JoinSpec,
    Marginal,
    Predicate,
    SampleRow,
    SampleTable,
    SpecError,
    TableStats,
    ScaleLimitError,
)
from .engine import (
    FeasibilityReport,
    TableInstance,
    analyze,
    analyze_join,
    check_table,
    enumerate_instances,
    find_unsat_core,
    iter_compositions,
    composition_count,
    make_join_key,
    build_signature,
    join_cardinality,
    validate_request,
    validate_table,
)
from .demo import build_demo_request, build_null_demo_request, render_report, main

__version__ = "1.0.0"

__all__ = [
    # 规格模型
    "Column",
    "Marginal",
    "TableStats",
    "Predicate",
    "JoinSpec",
    "JoinRequest",
    # 结果模型
    "JoinResult",
    "Endpoint",
    "SampleTable",
    "SampleRow",
    "JoinGroup",
    "FeasibilityReport",
    "TableInstance",
    # 顶层函数
    "analyze_join",
    "analyze",
    "check_table",
    "enumerate_instances",
    "find_unsat_core",
    "iter_compositions",
    "composition_count",
    "make_join_key",
    "build_signature",
    "join_cardinality",
    "validate_request",
    "validate_table",
    # 错误
    "CardJoinError",
    "SpecError",
    "ScaleLimitError",
    "InfeasibleStatsError",
    # 轮廓常量与演示
    "PROFILE_MAX_ROWS",
    "PROFILE_MAX_VALUES_PER_COLUMN",
    "PROFILE_MAX_ALLOWED_ROWS",
    "build_demo_request",
    "build_null_demo_request",
    "render_report",
    "main",
    "__version__",
]
