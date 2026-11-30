# 两节点重叠推理轨迹规划器

一个**不加载任何真实模型**的离线轨迹规划器。它在两台推理节点（每台两个计算槽）
和一条单时隙只能传一份数据的双向共享链路之上，针对至多 10 个整数时隙步、至多
20 个整数时隙的时间窗，找出**最早完成（minimum makespan）的合法轨迹**，并独立
回放逐节点显存与链路占用。

所有数据均为本地合成的整数规模描述，标准库实现，无第三方依赖。

## 资源与语义模型

| 资源 | 规则 |
| --- | --- |
| 计算槽 | 每节点 2 个槽；同节点两个请求可各占一槽，不同节点可同时计算 |
| 链路 | 单条双向共享通道，同一时隙只传一份数据，传输固定占用 `link_time` 个时隙 |
| 权重分片 | 按 `(名称, 版本, 精度)` 区分变体；常驻起始节点，经链路拉取后在目标节点永久驻留；同版本同精度的多个步复用同一副本，只传一次 |
| 激活张量 | 步完成后在生产节点生成；仅当存在异节点消费者时才经链路复制；读端副本留存到该节点最后一个消费者完成 |
| 融合 | 同节点依赖链可声明为一个融合活动，内部边不物化张量、不占用链路；工作区 = 各成员工作区之和 + 融合临时工作区 |
| 显存 | 驻留权重 + 在读张量（按消费者完成时刻释放）+ 运行中活动的临时工作区，任意整数时隙不得超过节点上限 |

时间采用半开整数区间 `[start, finish)`；所有时刻、耗时、规模均为非负/正整数。

## 公开 API

```python
from planner import (
    Problem, StepSpec, WeightSpec, WeightRef, FusionSpec,
    solve_problem, greedy_problem, MAX_HORIZON, MAX_STEPS,
)

problem = Problem.build(
    weights=[WeightSpec("w1", size=10, version="v1",
                        precision="fp16", home_node=0)],
    steps=[
        StepSpec("a", node=0, duration=2, version="v1", precision="fp16",
                 output_size=4),
        StepSpec("b", node=1, duration=3, version="v1", precision="fp16",
                 requires=(WeightRef("w1", "v1", "fp16"),),
                 deps=("a",), workspace=2),
    ],
    node_memory=(64, 64),   # 两节点各自显存上限
    link_time=2,           # 单次链路传输时隙
    fusions=[],            # 可选 FusionSpec(("a", "b"), workspace=...)
    horizon=20,            # <= MAX_HORIZON
)

result = solve_problem(problem)        # 穷举最优
# result.feasible / result.makespan / result.segments / result.transfers
result.replay.assert_valid()           # 独立回放的端到端合法性保证
print(result.timeline_text())          # 逐槽计算/链路/显存文本

baseline = greedy_problem(problem)     # 确定性贪心基线（复用度优先传输）
```

### 数据结构

- `WeightSpec(name, size, version, precision, home_node)`
- `WeightRef(name, version, precision)`
- `StepSpec(step_id, node, duration, version, precision, requires=(), deps=(), output_size=0, workspace=0)`
- `FusionSpec(members, workspace=0)`：`members` 必须是同节点、相邻直接依赖的链
- 返回值 `PlanResult`：
  - `feasible: bool`、`makespan: int | None`
  - `segments: list[Segment]`：`activity_id, kind, node, slot, start, finish, workspace, members, weight_labels, external_tensors`
  - `transfers: list[Transfer]`：`label, kind("weight"/"tensor"), source, target, start, finish, size`
  - `replay: Replay | None`：含每节点逐时隙显存 `node_memory[n].level`、峰值 `peak/peak_slot`、
    权重/张量/工作区占用区间，以及每槽 `slot_usage` 和链路 `link_usage`
- 标签辅助：`weight_label(name, version, precision)`、`tensor_label(step_id)`

`Problem.build` 会完整校验：步数量与时间窗边界、未知权重/依赖引用、自依赖与环、
融合跨节点/断链、重复权重变体、初始驻留即超显存等，非法输入抛 `ValueError`。

## 搜索方法

- **事件驱动分支定界 DFS**：仅在“静止决策点”分支，动作包括启动可运行活动的任意
  合法子集（受两槽与显存门控）、同时起一条链路传输、纯传输、以及等待下一完成事件。
- **精确显存门控**：用增量（delta）时间线重建两节点逐时隙占用，未调度消费者的张量
  按最早可能释放时刻乐观处理（不会低估峰值）。
- **支配记忆化**：同一驻留/运行状态只保留最早到达时刻；后续更晚到达的相同状态被支配。
  门控只依赖当前驻留、在读副本与运行中活动，因此该剪枝不影响最优性。
- **可采纳下界**：剩余 DAG 关键路径、链路必需传输串行量、每节点两槽工作量三者取 max，
  用于分支定界剪枝。
- 独立的 `replay` 不读取搜索内部计数，只凭 `Problem` 与提交的区间重建全部时间线并核对：
  槽位互斥、链路串行、依赖先产后消、读端留存、权重到场时刻、融合连续性与内部边不传输、
  显存上限、时间窗边界。

## 贪心基线与关键路径反例

`greedy_problem` 在链路空闲时总是先传**待需活动数最多**（最可复用）的张量。
`tests/factories.py::counterexample_problem` 构造了题面要求的反例并由
`CounterexampleTest` 固化断言：

- 张量 `t:A` 有两个节点 1 消费者（公共、可复用），张量 `t:B` 只有一个消费者但喂养
  耗时 4 的关键活动 `P` 与后继 `Z`；
- 贪心先传 `t:A`，堵住链路，makespan = **11**；
- 最优解先传关键张量 `t:B`，`P` 在时隙 4 立即启动，makespan = **9**；
- 两条轨迹都通过独立 replay 合法性校验。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

要求 Python 3.11+（开发环境为 3.11.6），无需安装任何依赖。

## 验证范围

实测证据（`python3 -m unittest discover -s tests -v`，26 个测试全部通过）：

- 模型校验：未知引用、自依赖、环、步/时间窗边界、融合结构、初始显存溢出、重复权重变体
- 正常调度：单步即时执行；两节点四槽全并行；跨节点权重拉取与版本/精度区分；同分片只传一次
- 融合：合并工作区与总时长、内部边不传输不物化、外部边仍跨节点
- 依赖与留存：同节点依赖零传输；读端张量留存到最后一个消费者完成；显存上限强制串行
- 链路：单通道串行无重叠；传输与异节点独立计算并行；零尺寸载荷仍占链路但不占显存
- 边界：时间窗不足/工作区超 cap 返回不可行；交替链串行；结果确定性
- 反例：贪心 11 vs 最优 9，并断言各自首传张量与关键活动启动时刻
- 最优性交叉验证：40 个随机小实例上与独立暴力枚举（不同的枚举实现）逐例一致，含不可行判定
- 回放防御：伪造链路重叠传输时 replay 明确报 `link overlap`
- 规模：30 个随机 10 步图实测最差求解约 2.3 秒（时间窗 20），可行解全部通过 replay

## 目录结构

```
planner/
  model.py    输入模型与校验
  engine.py   活动/传输建模、事件 DFS、显存门控、贪心基线
  replay.py   独立回放与合法性/显存/链路核对
  planner.py  公开门面 solve_problem / greedy_problem / PlanResult
tests/
  factories.py 合成实例（含关键路径反例）
  test_model.py    输入校验
  test_planner.py  调度、回放、反例与暴力交叉验证
```
