"""wmmf —— 精确的加权最大最小公平速率分配库。

公开 API 速览::

    from wmmf import (
        Link, Flow,                      # 领域模型（数值自动转 Fraction）
        AllocationEngine,                # 有状态引擎：求解 + 更新单链路容量
        compute_allocation,              # 一次性求解（不可行时返回报告）
        allocate,                        # 一次性严格求解（不可行时抛异常）
        check_minimum_guarantees,        # 只做最低保证可行性检查
        AllocationResult, FlowAllocation, FeasibilityReport,
        MinViolation, FreezeConstraint, MinimumGuaranteeError,
        to_fraction,
    )

示例::

    links = [Link("L1", "10")]
    flows = [
        Flow("f1", ["L1"], weight=1, min_rate=0, max_rate="4"),
        Flow("f2", ["L1"], weight=1, min_rate=0, max_rate=100),
    ]
    result = compute_allocation(links, flows)
    print(result.rate_of("f1"), result.rate_of("f2"))   # 4 6
    print(result.allocation_of("f1").frozen_by)         # cap:4
    print(result.allocation_of("f2").frozen_by)         # link:L1

    engine = AllocationEngine(links, flows)
    engine.update_link_capacity("L1", 20)               # 扩容后重算
"""

from .model import (
    AllocationResult,
    FeasibilityReport,
    Flow,
    FlowAllocation,
    FreezeConstraint,
    Link,
    MinimumGuaranteeError,
    MinContribution,
    MinViolation,
    NumberLike,
    to_fraction,
)
from .engine import (
    AllocationEngine,
    allocate,
    check_minimum_guarantees,
    compute_allocation,
)

__version__ = "1.0.0"

__all__ = [
    # 模型与结果
    "Link",
    "Flow",
    "AllocationResult",
    "FlowAllocation",
    "FeasibilityReport",
    "MinViolation",
    "MinContribution",
    "FreezeConstraint",
    "MinimumGuaranteeError",
    # 引擎与函数
    "AllocationEngine",
    "compute_allocation",
    "allocate",
    "check_minimum_guarantees",
    # 工具
    "to_fraction",
    "NumberLike",
    "__version__",
]
