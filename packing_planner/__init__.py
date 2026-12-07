"""装箱规划模块（离线安装盘内容选择）。

题面领域：多台边缘机共用一批离线安装盘；每个镜像层有原始版和若干字典压缩版，
压缩版解压时需要指定字典，字典本身还可能依赖其他字典。给定每台机器原有的不可
删除层、下载上限和临时空间，选择一套共享单盘分发内容，使所有机器按各自顺序装完，
并使盘上总字节最少。

本包的公开入口见 :mod:`packing_planner`。
"""

from __future__ import annotations

from .model import (
    ORIGINAL,
    DICT_COMPRESSED,
    ArtifactKey,
    Dictionary,
    Instance,
    LayerCatalog,
    Machine,
    PlannerError,
    CatalogError,
    InstanceValidationError,
    EnumerationLimitError,
    Variant,
)
from .simulator import (
    Failure,
    StepAccount,
    SimulationResult,
    simulate_machine,
)
from .solver import (
    DiskPlan,
    MachineDiagnosis,
    MachineOption,
    MachineReport,
    PlanResult,
    SolveStats,
    build_plan,
    diagnose_machine,
    enumerate_machine_options,
)
from .report import plan_to_dict, render_plan, render_machine_report
from . import synthetic

__all__ = [
    # model
    "ORIGINAL",
    "DICT_COMPRESSED",
    "ArtifactKey",
    "Dictionary",
    "Instance",
    "LayerCatalog",
    "Machine",
    "PlannerError",
    "CatalogError",
    "InstanceValidationError",
    "EnumerationLimitError",
    "Variant",
    # simulator
    "Failure",
    "StepAccount",
    "SimulationResult",
    "simulate_machine",
    # solver
    "DiskPlan",
    "MachineDiagnosis",
    "MachineOption",
    "MachineReport",
    "PlanResult",
    "SolveStats",
    "build_plan",
    "diagnose_machine",
    "enumerate_machine_options",
    # report
    "plan_to_dict",
    "render_plan",
    "render_machine_report",
    # synthetic data
    "synthetic",
]

__version__ = "1.0.0"
