"""ringplanner —— 环形槽位受限执行器的最小轮换计划生成模块。

题面模型
--------
* 向量长度为 ``n_slots`` 个环形槽位，初始密文向量以命名根项 ``input`` 给出。
* 允许的原子操作只有三种：
  - ``rotate``：把整个向量按某个已授权轮换钥循环移动一个固定槽位移；
  - ``mask``：按给定 0/1 掩码逐槽保留（掩码为 0 的槽清零）；
  - ``add``：把若干已命名向量逐槽整数相加。
* 候选产生式是有限列表，每个产生式产出一个命名中间项；每一步只能引用
  根向量或更早（依赖无环）的已命名中间项。同一目标名可以有多个可选实现。
* 契约要求：每个公开输出在指定槽位上的整数值等于约定线性和（以输入槽位
  变量为基的整数系数向量），而该结果向量的其余槽位符号上必须为零。
* 在至多 12 个候选产生式的范围内，穷举所有合法“目标实现选择”，求轮换
  次数最少的计划；同一中间项只产出一次，其轮换代价只计一次。

公开 API 见 ``ringplanner`` 包导出与 README。
"""

from __future__ import annotations

__version__ = "1.0.0"

from .model import (
    CandidateLimitExceeded,
    OutputCheck,
    PlanSpecError,
    Production,
    RotationKey,
    Spec,
    load_spec,
    spec_from_dict,
    spec_to_dict,
)
from .symbolic import (
    ContractReport,
    OutputCheckResult,
    SymVec,
    check_symbolic_contract,
    run_symbolic,
)
from .executor import (
    ConcreteReport,
    ReplayResult,
    concrete_env,
    execute_steps,
    replay_plan,
    verify_plaintext,
)
from .planner import Plan, PlanResult, plan
from .synthetic import (
    random_circuit_spec,
    synthetic_plaintext,
)
from .scenarios import (
    GROUP_PLAINTEXT,
    SHARING_PLAINTEXT,
    group_sum_spec,
    sharing_spec,
)

__all__ = [
    "__version__",
    "CandidateLimitExceeded",
    "OutputCheck",
    "PlanSpecError",
    "Production",
    "RotationKey",
    "Spec",
    "load_spec",
    "spec_from_dict",
    "spec_to_dict",
    "ContractReport",
    "OutputCheckResult",
    "SymVec",
    "check_symbolic_contract",
    "run_symbolic",
    "ConcreteReport",
    "ReplayResult",
    "concrete_env",
    "execute_steps",
    "replay_plan",
    "verify_plaintext",
    "Plan",
    "PlanResult",
    "plan",
    "random_circuit_spec",
    "synthetic_plaintext",
    "group_sum_spec",
    "sharing_spec",
    "GROUP_PLAINTEXT",
    "SHARING_PLAINTEXT",
]
