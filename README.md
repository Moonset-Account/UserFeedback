# NUMA 节点内容器 cpuset 重新布局模块

同一 NUMA 节点上的低延迟容器请求**完整物理核**：每个物理核的两个同核
硬件线程（兄弟线程）必须一并分配。当节点的一部分核要转为**隔离核**时，
本模块在节点内重新规划容器绑定，返回逐步的 CPU 集合变更与无法安置的容器。

## 设计约束（题面映射）

1. **整核绑定**：容器 cpuset 永远是完整兄弟线程对 `(2c, 2c+1)`，半核不合法。
2. **原位保留**：绑定核未被隔离的容器不产生任何步骤，保持原绑定。
3. **先取得后释放**：待搬迁容器先在合规目的核上取得完整兄弟线程，再在
   同一步释放旧核；步骤固定拆成 `PAUSE → SWITCH → RESUME` 三个原子步。
4. **预留归属**：每个核带声明的预留单元（`reservation`），容器只能使用
   本单元预留核或公共池核（`reservation is None`）；抢占同样受该规则过滤。
5. **暂停预算**：一次搬迁有 PAUSE 后、SWITCH 后两个暂停检查点
   （`PAUSE_STEPS_PER_MOVE = 2`）。`max_pause_steps < 2` 的容器不可搬迁，
   也不可作为抢占受害者（不可抢占）。
6. **逐步不共核**：每个检查点上，任意两个**可运行**容器不得共用同一核/
   同一硬件线程（暂停态持有核不计入可运行集合）。
7. **容量够但兄弟核凑不齐**：当合规目的核全部被不可抢占容器整核占用时，
   即使节点空闲硬件线程总数足够，也宣告 `NO_FULL_SIBLING_PAIR`。

## 目录结构

```
numa_relayout/
  __init__.py     # 公开 API 汇总
  model.py        # Core / Container / NodeConfig / Step / Unplaceable 等领域模型与输入校验
  planner.py      # relayout()：MRV 回溯搜索 + 抢占链拓扑排序 + 原子步骤生成
  verifier.py     # verify_plan()：独立逐步重放校验器（不依赖规划器结论）
tests/
  test_planner.py            # 搬迁/原位保留/抢占链/预留/暂停预算主场景
  test_scattered_siblings.py # 题面专项：容量够但完整兄弟核对凑不齐
  test_edge_interleaving.py  # 抢占环、合法/超预算步骤交织、部分安置成功
  test_verifier.py           # 校验器负向用例（篡改方案必须被抓到）
  test_validation.py         # 输入校验 + 200 组随机节点性质测试
  helpers.py                 # 合成节点构造与第二套独立重放断言
demo/
  demo_relayout.py            # 三个端到端合成场景演示
```

## 公开 API

```python
from numa_relayout import (
    # 输入模型
    Core,            # Core(core_id, thread_a, thread_b, reservation=None)
    Container,       # Container(container_id, unit, bound_core, max_pause_steps)
    NodeConfig,      # NodeConfig(cores, containers, isolated_cores=frozenset())
    # 输出模型
    Step, StepKind,  # Step(step_index, kind, container_id, cpuset,
                     #      acquired_core, released_core)；StepKind.PAUSE/SWITCH/RESUME
    Unplaceable, UnplaceableReason,
    PAUSE_STEPS_PER_MOVE,
    # 规划与校验
    relayout,        # relayout(config) -> PlanResult
    PlanResult,      # steps, unplaceable, final_bindings, final_occupancy, isolated_cores
    verify_plan,     # verify_plan(config, plan) -> tuple[Violation, ...]，空元组=合规
    Violation,
)
```

线程编号采用合成约定：核 `c` 的兄弟线程固定为 `2c` 与 `2c+1`，
`Core` 构造期即强制校验该兄弟关系。

### 规划器行为摘要

- 只为**被隔离核驱逐**的容器和抢占链上的受害者分配目的核；其余容器原位保留。
- 目的核分配使用 MRV 回溯：候选核最少的容器先决策，环式等待就地剪枝；
  抢占一个可暂停容器会把它级联加入待搬迁集合。
- 步骤按抢占依赖拓扑排序生成：受害者先完成 `PAUSE→SWITCH→RESUME`，
  抢占者才开始，保证 SWITCH 取得目的核时该核已无任何持有者。
- 无法安置原因：`NO_COMPLIANT_CORE`、`NO_FULL_SIBLING_PAIR`、
  `PAUSE_BUDGET_EXCEEDED`、`PREEMPTION_CYCLE`。

### 校验器复核的不变量

整核兄弟对、可运行容器不共线程、先取得后释放（目的核无他人持有）、
预留归属、禁止落到隔离核、连续暂停步数不超预算、PAUSE/SWITCH/RESUME
三元组完整、终态绑定与占用表自洽。校验器独立重放，不读取规划器内部状态。

## 运行方法

要求 Python 3.11+，仅使用标准库，无需安装依赖、无需联网。

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 端到端合成场景演示（-I 隔离模式，不加载工作区中的任何旁路模块）
python3 -I demo/demo_relayout.py
```

## 验证范围（实测证据）

测试共 40 个用例，`python3 -m unittest discover -s tests -v` 全绿，覆盖：

| 类别 | 覆盖点 |
| --- | --- |
| 正常搬迁 | 隔离驱逐→空闲核；PAUSE/SWITCH/RESUME 步骤语义与元数据；暂停恰为 2 步 |
| 原位保留 | 未受影响绑定零步骤；无隔离时整个方案为空 |
| 抢占链 | 两级/四级链，受害者先动的拓扑序；每容器恰好一次完整搬迁 |
| 预留归属 | 跨单元核不被选为目的核、不被抢占；本单元预留核可用；无合规核时 `NO_COMPLIANT_CORE` |
| 暂停预算 | 预算 0/1 不可搬迁（边界），预算 2 恰好可行；冻结受害者阻断抢占 |
| 兄弟核凑不齐 | 线程总数足够但合规整核被冻结容器/跨单元预留占住 → `NO_FULL_SIBLING_PAIR`；可暂停对照链可腾出整核 |
| 抢占环 | 无空闲核的两核节点产生不可线性化链 → `PREEMPTION_CYCLE`，且无步骤 |
| 步骤交织 | 手工合法交织序列通过校验；同一交织在小预算下触发 `PAUSE_BUDGET_EXCEEDED` |
| 部分成功 | 一个容器 unplaceable 不阻断其余容器搬迁，校验器仍全绿 |
| 校验器负向 | 篡改方案分别触发 RUNNABLE_SHARE、ACQUIRE_WHILE_HELD、HALF_OR_UNKNOWN_CORE、RESERVATION_MISMATCH、MOVE_ONTO_ISOLATED、PAUSE_BUDGET_EXCEEDED、BAD_MOVE_TRIPLE |
| 输入校验 | 非兄弟线程对、重复线程/核 id、未知隔离核、初始共核、跨单元初始绑定、负预算均被拒绝 |
| 随机性质 | 200 组随机合成节点（1–8 核、随机预留/绑定/预算/隔离集合），规划结果 100% 通过独立校验器，被驱逐容器全部被处理（搬迁或显式 unplaceable） |

此外 `tests/helpers.py` 内置第二套与校验器独立的检查点重放，
在每个检查点直接断言“cpuset 是完整兄弟对 + 可运行容器不共线程”。
