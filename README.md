# 内存受限公共表达式图的批计算规划器

为一个小型（至多 10 个纯节点）公共表达式 DAG 规划总耗时最小的动作序列：
在给定内存上限下，决定每个中间结果何时驻留、何时落盘、何时读回、何时
释放或重新计算，并提供逐步回放以核验每一步的内存驻留量。

## 语义约定

每个 `Node` 描述一个纯计算节点，固定给出：

| 字段 | 含义 |
| --- | --- |
| `parents` | 直接父节点名称（公共子表达式可被多个节点共享） |
| `size` | 结果大小（正实数） |
| `exec_cost` | 计算耗时 |
| `write_cost` | 写入临时盘的代价 |
| `read_cost` | 从临时盘读回的代价 |

每个节点在任一时刻处于四种状态之一：

- `ABSENT`：内存与盘上都没有；
- `MEMORY`：仅驻留内存；
- `DISK`：仅盘上有一份；
- `BOTH`：内存与盘上各一份。

四类原子动作：

| 动作 | 前置条件 | 驻留量变化 | 代价 |
| --- | --- | --- | --- |
| `compute` | 节点 `ABSENT`，且所有父结果驻留内存 | 瞬时增加 `size`（父结果与新结果**同时**在内存） | `exec_cost` |
| `spill` | 节点驻留内存 | 不变（盘上新增一份，内存保留） | `write_cost` |
| `read` | 节点 `DISK` 且不在内存 | 增加 `size` | `read_cost` |
| `release` | 节点驻留内存 | 减少 `size`；无盘副本则回到 `ABSENT`（可重算），有则变 `DISK` | `0` |

规则要点：

- `compute` 的**瞬时峰值** = 当前驻留量 + 新节点大小，必须不超过内存上限；
- `read` 后的驻留量同样不得超过上限；
- 已落盘的一份副本可被**多次读取**，`release` 不会删除盘副本；
- 释放为 `ABSENT` 后再次需要时只能重新 `compute`（重算路线）；
- 所有代价非负，故用 Dijkstra 在状态空间上求最短路径；
- 等价最优解按 `(累计代价, 入队次序)` 稳定地任取一条。

状态用每节点 2 bit 的整数打包，10 个节点的状态空间上限为 4^10 ≈ 1.05e6，
实测 10 节点稠密 DAG 规划在毫秒级完成。

## 规划目标（两种 goal）

- `goal="resident"`（默认）：序列结束时所有 `outputs` 结果驻留内存，
  供后续算子直接消费；
- `goal="written"`：序列结束时所有 `outputs` 在临时盘上各有一份
  （即"最终写出"），不要求结束驻留。

## 不可执行 vs 代价高

规划器在搜索前做结构性预检，区分两类内存不足：

1. **不可执行（`feasible=False`）**：某个必要节点即使在最有利条件下
   （仅自身与全部父节点驻留）也无法计算，或 `resident` 目标下输出结果
   总大小超过上限。此时任何 IO 都无济于事，`PlanResult.reason` 给出
   中文诊断，`blocker` 给出肇事节点名（或 `"outputs"`）。
2. **代价高但可执行（`feasible=True`）**：节点都算得出来，只是紧内存
   迫使规划器付出落盘/读回/重算的额外耗时。`total_cost` 如实反映代价，
   且必然不低于内存充裕时的最优值。

## 公开 API

```python
from batch_planner import Graph, Node, plan, replay_plan, PlanViolation

graph = Graph([
    Node("X", size=2, exec_cost=5, write_cost=1, read_cost=1),
    Node("Y", size=3, exec_cost=1, write_cost=1, read_cost=1,
         parents=("X",)),
])

result = plan(graph, memory_limit=5, outputs=("Y",), goal="written")
if not result.feasible:
    print(result.blocker, result.reason)
else:
    print(result.total_cost)          # 最优总耗时
    print(result.actions)             # tuple[Action, ...]
    for step in result.replay:        # 逐步回放核验记录
        print(step.index, step.action, step.peak_resident,
              step.resident_after, step.within_limit)
```

主要对象：

- `Node(name, size, exec_cost, write_cost, read_cost, parents=())`：
  不可变（frozen dataclass），构造时校验数值与父节点。
- `Graph(nodes)`：校验重名、未知父节点、环，并提供拓扑序与祖先闭包。
- `plan(graph, memory_limit, outputs=None, goal="resident") -> PlanResult`：
  返回最优规划；`outputs` 缺省为全部节点。
- `replay_plan(graph, memory_limit, actions, outputs=None, goal="resident")`
  ：独立回放任意动作序列，逐步核验前置条件与驻留量，违规抛
  `PlanViolation`，正常返回 `list[StepRecord]`。`plan()` 内部已用它回放。
- `PlanResult`：`feasible / actions / total_cost / replay / peak_resident /
  reason / blocker`。
- `StepRecord`：`index / action / resident_before / resident_after /
  peak_resident / memory_limit / step_cost / cumulative_cost / within_limit`。
- 状态与动作常量：`ABSENT / MEMORY / DISK / BOTH`、
  `COMPUTE / SPILL / READ / RELEASE`、`GOAL_RESIDENT / GOAL_WRITTEN`。

## 运行方法

```bash
# 运行全部测试（标准库，无第三方依赖）
python3 -m unittest discover -s tests -v

# 端到端演示（廉价/昂贵 IO、充裕内存、结构性不可执行四种情形）
python3 demo.py
```

要求 Python 3.11+，仅使用标准库。

## 验证范围

测试位于 `tests/`，共 54 个用例，全部基于本地合成数据：

- `test_model.py`：节点数值/父节点校验、frozen 语义、图的重名/未知父/
  自环/两节点环检测、拓扑序与祖先闭包。
- `test_planner_basic.py`：链式与菱形 DAG 的最优序列、共享子表达式只
  计算一次、输出子集、空输出、两种 goal 语义、参数校验、零代价释放。
- `test_planner_memory.py`：
  - 同一拓扑下廉价 IO 走 `spill`+`read`、昂贵 IO 走重算的权衡对照；
  - 汇聚拓扑中共享父节点被强制驱逐后再复用；
  - 一份落盘副本写后读、跨多次释放复用；
  - 结构性不可执行（含零内存）与"可行但昂贵"的明确区分；
  - `resident` 因输出总量超限失败而 `written` 仍可行；
  - 回放中每个 `compute` 的峰值恰为"父结果 + 新结果 + 其余驻留项"。
- `test_replay.py`：父节点未驻留、compute/read 越界、对无副本节点
  spill/read、释放不存在节点、未知动作/节点、两种 goal 未达成等
  `PlanViolation` 检测；规划结果的独立二次回放一致性。
- `test_crosscheck.py`：
  - 60 个固定随机种子的随机 DAG（2–6 节点），与一份**独立编写**的
    参考 Dijkstra（状态元组枚举，不共享生产代码的转移逻辑）逐场景对账，
    实测覆盖 28 个可行 + 32 个不可行场景，最优代价零偏差；
  - 最优解的确定性（等价最优稳定任取一条）；
  - 10 节点稠密 DAG 与 10 节点宽图的性能（30 秒预算内，实测约毫秒级）
    及与参考实现对账。

所有最优值断言均有手工下界核算或独立参考实现对账支撑；每个可行规划都
经过 `replay_plan` 逐步核验，断言每一步 `within_limit`。
