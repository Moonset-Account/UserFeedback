"""小规模发布计划器。

把副本版本升级建模为有向图上的规划问题：

* 每个稳定状态是所有副本当前版本的组合（所有副本在线）；
* 一次切换 = 把一个副本离线、沿一条有向升级/回退边改版本、再上线；
* 切换前的稳定状态与切换中的离线状态都必须存在满足读写要求的
  可互通副本组（方向通信矩阵上的双向连通团）；
* 每个稳定状态还必须能在限定步数内，沿声明过的有向边退回应急版本组合。

在稳定状态空间上做 BFS 即可得到最短安全计划；回退距离通过在反转
图上从应急组合做 BFS 精确计算，因此三个版本两两部分兼容时，必须逐对
检查候选组中 *所有* 有序版本对，新旧版本之间的单次检查不足以放行。
"""

from .model import (
    CompatibilityMatrix,
    InvalidProblemError,
    NoSafePlanError,
    PlanResult,
    PlanStep,
    ReadWriteRequirement,
    ReleaseProblem,
    ReplicaSpec,
    RollbackStep,
)
from .planner import communicable_groups, has_quorum, plan_release

__all__ = [
    "CompatibilityMatrix",
    "InvalidProblemError",
    "NoSafePlanError",
    "PlanResult",
    "PlanStep",
    "ReadWriteRequirement",
    "ReleaseProblem",
    "ReplicaSpec",
    "RollbackStep",
    "communicable_groups",
    "has_quorum",
    "plan_release",
]
