# 小型矩阵链规划器（matrix_chain_planner）

为计算引擎增加的**小型矩阵链规划器**：输入矩阵的行列数、底层缓冲标识、出现顺序、
允许的行列主序，以及各乘法内核支持的布局三元组与工作区；在固定内存上限下，
先最小化「乘加 + 复制」的给定总费用，再最小化峰值内存，返回：

- 括号化顺序（字符串 + 可遍历的决策树 + 实际执行步骤序列）；
- 每一步的内核、操作数/输出布局、MAC 数、复制元素数、工作区；
- 可逐段独立复算的**缓冲生灭表**（每段的 born/died/workspace/live/peak）；
- 每个底层缓冲的生命周期（出生段、最后读取段、死亡段、引用它的步骤）。

纯 Python 标准库实现，目标版本 Python 3.11.6，无第三方依赖、不联网。

## 运行测试

在本工作区根目录执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

实测（Python 3.11.6 / Darwin）：**30 个测试全部通过，约 2.5 秒**，原始输出见
[`validation-run.log`](validation-run.log)。

运行内置的「远端视图陷阱」演示（cap=45，打印完整计划与生灭表）：

```bash
python3 -m matrix_chain_planner --cap 45
```

原始演示输出见 [`demo-output.log`](demo-output.log)。`scripts/` 下另有几个
本地合成数据的探索/核验脚本（`show_trap.py`、`verify_scenarios.py`、
`find_strong_trap.py` 等），均只使用包自身与本地数据。

## 语义契约（建模约定）

内存单位为**标量元素数**（一个矩阵元素 = 1；内核工作区也以元素数给出）。

1. **链与形状**：`MatrixInput(i, rows, cols, buffer_id, allowed_layouts)` 按元组
   顺序即出现顺序；相邻矩阵必须满足 `cols_i == rows_{i+1}`，否则构造
   `PlanRequest` 即抛 `ValueError`。维度序列 `dims=[rows_0,...,rows_{n-1},cols_{n-1}]`，
   区间 `[l,r)` 的结果形状为 `(dims[l], dims[r])`。
2. **底层缓冲与转置视图**：`buffer_id` 相同的多个出现是同一底层缓冲的不同视图
   （例如 `A0=(2,3)` 行主序缓冲 `B0` 与 `A3=(3,2)` 的列主序转置视图共用 `B0`）。
   初始内存中每个 `buffer_id` 只计一次，大小取各视图足迹的最大值（也可用
   `buffer_sizes` 显式声明）。**转置视图不产生新缓冲、不花复制费用。**
3. **布局与真实复制**：`Layout.ROW_MAJOR("C")` / `Layout.COL_MAJOR("F")` 表示连续
   缓冲的物理主序。叶子出现只能以其 `allowed_layouts` 中的布局零成本直接参与；
   内核 `KernelSpec(supports={(la,lb,lc),...}, workspace=int|callable)` 声明它支持
   的操作数 A/B 与输出 C 的布局三元组。若某步内核要求的操作数布局与该值当前连续
   布局不一致，规划器插入一个**真实复制动作**：分配新的连续缓冲（大小=矩阵元素数）、
   复制全部元素、费用计该元素数；复制目标随即作为该乘法步的操作数。
4. **生灭与最后引用释放**：先对完整动作序列做 last-use 分析——每个缓冲在哪些段被
   读取；某缓冲在其**最后一次被读取的段结束后**才死亡（释放）。同 id 的不同视图的
   读取合并计算，因此远端视图可能被保留到很后的步骤。根结果缓冲存活到程序结束段。
5. **步骤内共存与峰值**：每个乘法段的峰值 = 段首存活缓冲之和 + 本步新输出大小 +
   内核工作区；即执行期间「输入 + 新输出 + 临时工作区」同时存活，完成后才按最后
   引用释放。复制段峰值 = 段首存活 + 复制目标大小（源已在段首存活中）。初始段
   （segment 0）出生全部输入缓冲，初始峰值即唯一缓冲大小之和。
6. **子树顺序**：每个内部节点枚举 `left_first=True/False`，即左右子树可任选先算；
   子树动作整体先于本节点的复制/乘法。
7. **目标与可行性**：候选计划必须满足 `peak <= memory_cap`（`None` 表示不限）。
   可行候选按 `(cost, peak_memory, candidate_key)` 字典序取最优；
   `cost = weights.mac * Σ p*q*r + weights.copy * Σ 复制元素数`
   （`CostWeights` 默认均为 1，即乘加次数与复制元素数按给定数量等权汇总，可用权重
   表达任意给定费率）。`candidate_key` 是确定性规范串，仅用于最终平局裁定。

搜索是**精确穷举**而非启发式：枚举所有括号化（Catalan(n−1)）× 每节点子树顺序 ×
内核/布局三元组 × 叶子布局选择，编译成动作序列后用同一套段回放计算费用与峰值。
适合题面所说的小型链（测试覆盖 n=2..5；选项较多时建议 n≤6，或用
`PlanRequest(max_candidates=...)` 设安全上限，结果会带 `candidates_truncated`）。

## 公开 API

```python
from matrix_chain_planner import (
    Layout, MatrixInput, KernelSpec, CostWeights, PlanRequest,
    find_plan, plan_chain, evaluate_choice,
    mac_min_cost, build_mac_optimal_trees, render_parenthesization,
    best_for_split_tree, enumerate_plans,
    Plan, PlanResult, MemoryTable, NoFeasiblePlanError,
)
from matrix_chain_planner.scenarios import remote_view_trap_request  # 内置合成场景
```

### 最小示例

```python
from matrix_chain_planner import (
    Layout, MatrixInput, KernelSpec, PlanRequest, find_plan,
)

R, F = Layout.ROW_MAJOR, Layout.COL_MAJOR
mats = (
    MatrixInput(0, 2, 3, "B0", frozenset({R}), name="A0"),
    MatrixInput(1, 3, 5, "B1", frozenset({R, F}), name="A1"),
    MatrixInput(2, 5, 3, "B2", frozenset({R, F}), name="A2"),
    MatrixInput(3, 3, 2, "B0", frozenset({F}), name="A3"),  # A0 的转置视图
)
kernel = KernelSpec(
    "k-trap",
    frozenset({(R, R, R), (R, F, R)}),   # (A 布局, B 布局, C 布局)
    workspace=lambda p, q, r: 0,         # 也可传固定 int
)
req = PlanRequest(mats, kernels=(kernel,), memory_cap=45)
result = find_plan(req)                  # PlanResult
plan = result.require()                  # 或 plan_chain(req)，无解时抛 NoFeasiblePlanError

print(plan.parenthesization)             # (A0*((A1*A2)*A3))
print(plan.total_macs, plan.total_copy_elements, plan.cost, plan.peak_memory)
# 75 0 75.0 45
print(plan.render())                     # 人类可读的步骤表 + 生灭表
assert plan.memory_table.replay().matches(plan.memory_table)
import json; json.dumps(plan.to_dict())  # 全部结果可 JSON 序列化
```

### 主要对象

- `PlanResult.status`：`"optimal"` / `"infeasible"`；`plan` 为最优 `Plan` 或 `None`；
  另有 `evaluated`、`feasible_count`、`min_peak_all`（所有候选的最小峰值，含超限者）、
  `min_cost_all`、`diagnostics`、`candidates_truncated`。
- `Plan`：`parenthesization`（括号化字符串）、`choice`（完整决策树）、
  `execution_sequence`（实际执行的 step_id 顺序）、`steps: tuple[StepInfo,...]`
  （每步布局/MAC/复制/工作区/峰值/存活量）、`memory_table: MemoryTable`、
  `total_macs`、`total_copy_elements`、`cost`、`peak_memory`、`feasible`、
  `candidate_key`、`to_dict()`、`render()`。
- `MemoryTable.segments: tuple[SegmentRecord,...]`：段 0=初始输入出生；
  中间段为 copy/mul；末段 `end` 释放残余结果。每条记录含 `born`
  （`BufferEvent(buffer_id,size,role)`）、`died`（`DeathEvent`）、`workspace`、
  `live_before/live_after`、`peak_in_segment/peak_so_far`、`live_buffer_ids_after`。
  `MemoryTable.lifecycle` 给出每个缓冲的 `born_segment/death_segment/read_segments`。
  `MemoryTable.replay()` 仅依据生灭/工作区事件重算轨迹；`verify()` 校验一致性。
- 经典 MAC DP 工具：`mac_min_cost(dims)`、`mac_dp(dims)`、
  `build_mac_optimal_trees(dims)`（所有 MAC 最优括号化）、
  `render_parenthesization(tree, labels)`、`best_for_split_tree(request, tree)`
  （固定括号化下的 `(最优可行, 忽略上限的最优)`）、`enumerate_plans(request)`。

## 验证范围（本地合成数据，无外部数据/联网）

测试全部基于手构的小型合成链，覆盖正常场景、题面边界与交错：

| 测试文件 | 覆盖内容 |
|---|---|
| `tests/test_chain_dp.py` | 经典 DP 已知值 `[10,30,5,60]→4500`；陷阱维度的两个 MAC 最优深括号化（72）；Catalan 括号化计数（n=2..5）；形状不兼容/空布局/负工作区/负 cap/单矩阵/缓冲尺寸冲突/保留前缀等输入校验；布局解析。 |
| `tests/test_memory_table.py` | n=2 正常链：MAC=48、输出+工作区入峰（36+8+12=56）、生灭段与 replay 一致；固定工作区 100 → 峰 112；**cap=56 恰可行 / cap=55 无解**的包含边界；同一 `B0` 被 A0/A2 转置视图共享只计一次（初始 15）且保留到最后一次读取段；布局不匹配触发真实复制（copy 段峰 28、mul 段峰 26、费用 24+8=32、源缓冲复制后即释放）；高复制权重下改选匹配内核免复制；全部候选表均可 replay/verify。 |
| `tests/test_planner.py` | **核心陷阱链**（见下）；n=5 五矩阵交错链与 cap=51/50 边界；同一平衡括号化的两种根侧顺序均被枚举且步骤顺序/B0 死亡段正确；结果确定性与 JSON 序列化；`python -m matrix_chain_planner` 子进程端到端自检；`max_candidates` 截断标志；无解时 `plan_chain` 抛 `NoFeasiblePlanError`。 |

### 核心覆盖：最省乘法的括号化因保留远端视图而不可执行

内置场景 `remote_view_trap_request`（维度 `[2,3,5,3,2]`，四矩阵）：

```
A0=(2,3) 缓冲 B0（行主序）
A1=(3,5) 缓冲 B1（15）
A2=(5,3) 缓冲 B2（15）
A3=(3,2) 缓冲 B0（列主序转置视图，B0=6）
初始唯一缓冲合计 36
```

- MAC 最优费用 **72**，对应两个深括号化 `(A0*(A1*(A2*A3)))` 与
  `(((A0*A1)*A2)*A3)`；穷举所有布局/内核/子树顺序后，二者**最佳峰值均为 46 > cap 45**
  而不可行；其生灭表显示共享远端缓冲 `B0` 被两个端点视图读取（read_segments=(1,3)），
  一直保留到最后一个乘法段才释放。
- 规划器在 cap=45 下选出费用 **75**（多 3 次 MAC）的
  `(A0*((A1*A2)*A3))`：先合并中部 A1·A2（段 1 峰 36+9=45，随即释放 B1/B2），
  再以 `C/F/C` 布局消费 A3 的 F 转置视图（段 2 峰 21），根步峰 16；**峰值恰为 45**。
- cap=44 时全部 1280 个候选均超限（全局最小峰 45），`find_plan` 返回
  `infeasible`，`plan_chain` 抛错。

另一个 n=5 交错场景 `interleaving_chain_request`（维度 `[2,3,3,5,3,2]`，
A0/A4 共享 B0）：三个 MAC=90 的最优括号化最佳峰 ≥52；cap=51 时规划器选择
MAC=93、峰=51 的 `((A0*A1)*((A2*A3)*A4))`，`B0` 在第 3 段（根步之前）完成最后
引用并释放；cap=50 无解（全局最小峰 51）。

以上数字均由实际执行与断言得到（见 `validation-run.log`）；探索脚本中曾用独立
轻量模拟器扫描维度，最终取值全部再经包内编译器与测试断言复核。

## 目录结构

```
matrix_chain_planner/
  model.py        # Layout / MatrixInput / KernelSpec / CostWeights / PlanRequest
  chain.py        # MAC DP、最优括号化、全部决策树枚举
  compile.py      # 决策树 -> 有序动作（含复制插入）-> Plan/StepInfo
  memory.py       # 缓冲生灭表、last-use 释放、段回放与校验
  planner.py      # find_plan / plan_chain / best_for_split_tree / enumerate_plans
  result.py       # Plan / PlanResult / StepInfo 与文本报告
  scenarios.py    # 本地合成场景（陷阱链、n=5 交错链、复制链、最小链）
  __main__.py     # python -m matrix_chain_planner --cap 45
tests/
  test_chain_dp.py
  test_memory_table.py
  test_planner.py
scripts/          # 本地探索/核验脚本（非测试必需）
validation-run.log  # 题面测试命令的真实输出
demo-output.log     # CLI 演示的真实输出
```

## 已知边界

- 穷举复杂度随括号化数与每节点选项数增长：`O(Catalan(n-1) · 2^(n-1) · K^(n-1) · n)`
  （`K` 为每节点内核三元组/叶子布局组合数），定位为小型链；大链请收窄内核/布局或
  设置 `max_candidates`（截断时结果标记 `candidates_truncated`，此时不保证全局最优）。
- 内存与费用均以标量元素为单位；若硬件按字节计，可把工作区/缓冲尺寸统一乘以
  元素字节数后传入同一 cap 语义（本规划器不假设具体 dtype 宽度）。
