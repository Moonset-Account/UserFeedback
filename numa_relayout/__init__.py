"""NUMA 节点内低延迟容器 cpuset 重新布局模块。

公开 API 见 :mod:`numa_relayout.planner` 与 :mod:`numa_relayout.verifier`。

核心约定
--------
* 一个节点由若干物理核（core）组成，每个物理核恰好有两个同核硬件线程
  （sibling threads），低延迟容器必须整核绑定，即 cpuset 始终是
  ``{core_id * 2, core_id * 2 + 1}`` 这样的完整兄弟线程对。
* 每个核可以带一个声明的预留归属 ``reservation``：归属某个单元（unit）
  或为 ``None``（公共池）。容器只能使用归属本单元或公共池的核；
  抢占在规划器中按该归属规则过滤，验证器对每一步独立复核。
* 被隔离的核（``isolated_cores``）不再可用，上面的绑定必须搬迁。
* 搬迁遵守 "先取得合规目的核，再释放旧核"（acquire-before-release），
  一次搬迁拆成 PAUSE / SWITCH / RESUME 三个原子步骤，其中容器在
  PAUSE 与 SWITCH 两个检查点处于暂停态，故每次搬迁固定消耗
  :data:`~numa_relayout.model.PAUSE_STEPS_PER_MOVE` 个暂停步。
"""

from numa_relayout.model import (
    PAUSE_STEPS_PER_MOVE,
    Container,
    Core,
    NodeConfig,
    Step,
    StepKind,
    Unplaceable,
    UnplaceableReason,
)
from numa_relayout.planner import PlanResult, relayout
from numa_relayout.verifier import Violation, verify_plan

__all__ = [
    "PAUSE_STEPS_PER_MOVE",
    "Container",
    "Core",
    "NodeConfig",
    "Step",
    "StepKind",
    "Unplaceable",
    "UnplaceableReason",
    "PlanResult",
    "relayout",
    "Violation",
    "verify_plan",
]
