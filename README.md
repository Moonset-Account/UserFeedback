# blocksolve — 精确有理数分块上三角求解器与有限工作槽重算计划

本工作区实现题面要求的“数值引擎”：

1. 按块求解**块上三角方程组** `A X = B`，所有运算在 `fractions.Fraction`
   精确有理数上完成（无浮点）；对角块由调用方保证可逆，实现仍会在构造时用
   精确行列式/消元校验。
2. 输入为各块整数系数矩阵、若干右端列（`q` 列）与块级稀疏结构；
   **零系数块（`None` 或全零矩阵）不产生依赖边**。
3. `SolverExecutor` 计算调用方请求的分量（可按块或按 `(块, 块内行, 右端列)`
   三元组选择），并在**有限工作槽 `K`** 下给出可执行的重算计划：
   - 块 `i` 只有在其全部有效依赖块 `deps[i]` 的结果**同时位于槽中**时才能求解；
   - 求解结果写入一个槽，因此求解前还需要一个空槽（峰值条件
     `|resident| < K`）；
   - `release` 动作以零次块求解代价释放槽位；已逐项输出给调用方的块，之后仍可
     被释放并**重算**，以满足后续块的依赖；
   - 每个求解步都输出 `released`（本步释放的块）与 `retained`（步末槽中保留
     的块）等完整轨迹。
4. 对**小实例**，`plan_recomputation` 在 `(在槽集合, 曾求解集合)` 状态图上做
   精确 Dijkstra 搜索，以“块求解次数”为第一目标、动作总数为并列次序，返回
   **证明最优**的最小求解次数计划；另有确定性的 `greedy_plan` 启发式兜底。

仅使用 Python 3.11 标准库，无第三方依赖、无网络访问。

---

## 1. 运行方法

环境：Python 3.11.6（`python3 --version` 已实测为 3.11.6）。

运行全部测试（题面指定命令，在仓库根目录执行）：

```bash
python3 -m unittest discover -s tests -v
```

实测结果见下文“验证范围”。

命令行演示（内置合成交错/重算场景，无需任何输入文件）：

```bash
python3 -m blocksolve demo
```

求解 JSON 输入并输出计划与精确解：

```bash
python3 -m blocksolve solve examples/recompute_demo.json --trace
python3 -m blocksolve solve examples/recompute_demo.json --slots 4 --out result.json
python3 -m blocksolve solve examples/shared_diamond_infeasible.json   # K=3 全局不可行，退出码 2
```

`requirements.txt` 仅为说明文件：本项目不需要安装任何依赖。

---

## 2. 输入数据模型

- `n`：块数；所有块为统一的 `d × d` 方阵（标量块即 `d=1`）。
- `blocks`：`n × n`，每个元素为 `null`（零块）或一个 `d × d` 整数矩阵。
  系统必须为块上三角：`j < i` 的位置必须是零块，否则抛 `InvalidSystemError`。
- 右端项二选一：
  - `rhs_blocks`：`n` 个 `d × q` 矩阵（每个块行一个，列为若干右端列）；
  - `rhs_columns`：`q` 个长度 `n*d` 的扁平整数向量，按块主序排列
    （块 `i` 局部行 `r` 位于下标 `i*d + r`）。
- `dependencies`（可选）：块级稀疏结构，即每个块声明的依赖块 id 列表。
  有效依赖边 = **声明结构 ∩ 系数非零的离对角块**；未提供 `dependencies` 时，
  直接由所有非零离对角系数块导出边。任何全零/`None` 系数块都会被丢弃，
  即使稀疏清单列出了它。
- `requests`（JSON 可选）：整数表示一个块；列表元素为块 id（整数）或
  `[block, row, rhs_column]` 三元组；单个三元组需写成 `[[0, 0, 0]]`。
- `slots`（JSON 可选）：给定则输出有限槽计划，否则做不限槽的直接回代。

`examples/recompute_demo.json` 是一个被测试固化的最小重算夹具：

```
边（i 依赖 j）: 0→1, 0→3, 1→2, 1→4, 2→3
K=3 时精确最优 = 6 次块求解（5 个块，块 3 被求解两次）；K=4 时 = 5 次（每块一次）。
```

---

## 3. 公开 API

包入口 `blocksolve` 导出的主要名字：

| API | 作用 |
| --- | --- |
| `BlockSystem(blocks, rhs_blocks, dependencies=None, ...)` | 构造并校验块系统，导出 `deps`、`closure`、`compute_block` 等 |
| `BlockSystem.from_columns(...)` / `from_dict(data)` / `to_dict()` | 扁平右端列 / JSON 友好映射的构造与序列化 |
| `BlockSystem.parse_requests(requests)` | 归一化请求为 `tuple[Component, ...]` |
| `BlockSystem.solve_requested(requests=None)` / `solve_all()` | 不限槽的精确块回代，只解请求的依赖闭包 |
| `BlockSystem.minimum_slots_needed(requests)` | 局部必要槽数 `1 + max_i |deps[i]|`（必要非充分） |
| `Component(block, row, column)` | 一个标量分量的坐标（可排序、可作 dict 键） |
| `Solution.components: dict[Component, Fraction]` | 精确结果；`Solution.get(b,r,c)`、`.to_dict()`（分数串如 `"7/24"`） |
| `plan_recomputation(system, requests=None, slots=K, *, max_states=...)` | **精确最小求解次数计划**（小实例） |
| `greedy_plan(system, requests=None, slots=K)` | 确定性需求驱动启发式计划（合法但不保证最优） |
| `RecomputePlan` | 计划：`actions`、`steps`、`solve_count`、`release_count`、`min_solves`、`optimal`、`to_dict()`、`trace_lines()` |
| `PlanAction(kind, block)` | 原子动作 `("solve", b)` / `("release", b)` |
| `StepTrace` | 每步轨迹：`executed / released / resident_before / resident_at_execute / retained / dependencies / delivered_blocks` |
| `execute_plan(system, plan, requests=None, *, cross_check=True)` | 用精确有理数执行计划，返回 `ExecutionResult`（含每步矩阵与输出） |
| `SolverExecutor(system)` | 门面：`.plan(...)`、`.run(plan, ...)`、`.solve(requests, slots=None)`、`.plan_and_run(...)` |
| `errors.*` | `SlotCapacityError`、`SingularDiagonalError`、`InvalidSystemError`、`ComponentRequestError`、`PlanExecutionError`、`PlanSearchLimitError` |

### 3.1 直接精确求解（不限槽）

```python
from blocksolve import BlockSystem

blocks = [
    [[[2]], [[1]], None],   # 2 x0 + x1        = ...
    [None, [[3]], [[1]]],   #      3 x1 + x2  = ...
    [None, None, [[4]]],    #             4 x2 = ...
]
rhs_blocks = [[[1]], [[2]], [[3]]]
system = BlockSystem(blocks, rhs_blocks)

solution = system.solve_requested([0])          # 只解 {0,1,2} 闭包
print(solution.get(0))                         # Fraction(7, 24)
print(solution.get(1), solution.get(2))        # 5/12  3/4
```

### 3.2 有限槽重算计划与逐步轨迹

```python
from blocksolve import plan_recomputation, execute_plan, Component

plan = plan_recomputation(system, requests=[0], slots=2)
assert plan.min_solves == 3 and plan.solve_count == 3
for line in plan.trace_lines():
    print(line)
# step 1: solve block 2 deps=[]    | release []    | retain [2]
# step 2: solve block 1 deps=[2]   | release []    | retain [1, 2]
# step 3: solve block 0 deps=[1]   | release [2]    | retain [0, 1] | output [0]

result = execute_plan(system, plan, [0])
print(result.outputs[Component(0, 0, 0)])       # 7/24
```

也可以一步完成规划+执行：

```python
from blocksolve import SolverExecutor
executor = SolverExecutor(system)
solution = executor.solve([(0, 0, 0)], slots=3)   # 规划并执行，返回 Solution
plan, result = executor.plan_and_run([0, 3], slots=3)
```

### 3.3 不可行与搜索预算

```python
from blocksolve import SlotCapacityError
try:
    plan_recomputation(diamond_system, [0], slots=3)
except SlotCapacityError as exc:
    print(exc)          # 精确搜索耗尽所有合法序列：K=3 即使重算也无解
```

局部界 `K >= 1 + max|deps[i]|` 只是**必要**条件。例如
`examples/shared_diamond_infeasible.json` 的依赖图
`0→{1,2}, 1→{3,4}, 2→{3,4}` 在 `K=3` 时满足局部界，但两个子块同时产出时
共享的 `{3,4}` 与子块、根块的槽位压力无法靠重算化解，精确搜索判定不可行；
`K=4` 时每块恰好求解一次（最优 5 次）。

---

## 4. 规划算法与语义约定

**槽位语义（本实现采用的明确契约）**：每个槽保存一个块的完整 `d×q` 精确
结果矩阵；一个 `solve i` 原子动作合法当且仅当

```
deps[i] ⊆ resident            # 依赖结果同时在槽
i ∉ resident                  # 不重复求解已在槽的块
|resident| < K                # 新结果需要一个空槽
```

`release j` 仅要求 `j ∈ resident`，代价为 0 次块求解。计划目标是让所有
请求块至少被求解一次（其传递闭包中的块必然被求解）。已交付分量不锁定槽位：
执行器在块**首次**求解时捕获请求分量；之后该块被释放并再次求解时，得到相同
精确值并可继续作为后续依赖。

**精确优化器**：状态为位掩码 `(S, M)`，`S` 为在槽块集合（`|S|≤K`），
`M` 为曾求解块集合；边权为词法序 `(块求解数, 动作数)`，求解动作加
`(1,1)`、释放动作加 `(0,1)`。Dijkstra 首次弹出满足 `请求块 ⊆ M` 的状态即
得到全局最小块求解次数（同解数下取动作更少的确定性轨迹），并回溯动作序列。
随后把“释放突发 + 一次求解”归组为一个 `StepTrace`，并用
`tests/oracle.py` 中独立的 `frozenset` Dijkstra 参考实现交叉验证。

**规模与兜底**：状态数约为 `Σ_{|S|≤K} C(m,|S|)·2^{m-|S|}`（`m` 为闭包块数），
面向题面所说的“小实例”。默认状态预算 `max_states=2_000_000`，超出抛
`PlanSearchLimitError`；更大实例可用 `greedy_plan`（降序扫描 + 递归确保依赖
+ 最远下次使用驱逐策略），它只保证产出合法可执行计划，不保证最优。

**执行器校验**：`execute_plan` 重放原子动作时再次检查依赖同槽、空槽、
已驻留等条件，并逐步核对轨迹 `retained` 与实际槽集合；默认
`cross_check=True` 还会把交付分量与不限槽直接求解逐一比较，不一致即抛
`PlanExecutionError`。

---

## 5. 目录结构

```
blocksolve/            # 库包（仅标准库）
  __init__.py          # 公开 API 导出
  errors.py            # 异常类型
  rational.py          # Fraction 矩阵运算、精确高斯消元、Bareiss 行列式
  system.py            # BlockSystem / Component / Solution：建模、依赖、直接求解
  planner.py           # plan_recomputation（精确）/ greedy_plan / 轨迹构造
  executor.py          # SolverExecutor / execute_plan / ExecutionResult
  demo.py              # 内置合成重算场景
  cli.py / __main__.py # python -m blocksolve
examples/
  recompute_demo.json              # K=3 重算夹具（最优 6 次求解，q=2）
  shared_diamond_infeasible.json   # K=3 全局不可行边界（K=4 可行）
  chain_direct.json                # 无槽限制的 3 块链 direct 模式（x0=7/24）
tests/
  oracle.py            # 独立参考：稠密 Gauss-Jordan 全矩阵求解 + frozenset 暴力最优
  fixtures.py          # 具名合成夹具与随机系统生成器
  test_rational.py     # 精确有理核
  test_system.py       # 建模/依赖规则/校验/请求/IO/随机块系统对稠密 oracle
  test_planner.py       # 最优性对拍、轨迹不变量、边界/不可行/确定性/贪心
  test_executor.py      # 执行、逐项输出与重算、防御性校验
  test_scenarios.py     # K=1、输出后重算、零系数、多行列交错等端到端场景
  test_cli.py           # CLI 子进程测试
  test_package.py       # 公开 API 表面
README.md
requirements.txt       # 注明无第三方依赖
```

---

## 6. 验证范围（均为本地合成数据与离线功能测试）

实际执行 `python3 -m unittest discover -s tests -v`（Python 3.11.6，
本机末次运行汇总为 `Ran 72 tests ... OK`；耗时随机器与 CLI 子进程启动
波动）：

```
Ran 72 tests ...
OK
```

72 个测试全部通过，覆盖：

- **精确算术**：手算分数系统（含需要行交换的零主元）、多右端列、扁平向量
  右端、奇异检测、Bareiss 行列式、精确矩阵乘法。
- **块求解正确性**：3 块标量链手算值 `x2=3/4, x1=5/12, x0=7/24`；
  `d=2, q=2` 块系统与 20 个种子随机块系统，逐分量对比 `tests/oracle.py`
  的独立稠密精确求解（展开为 `n*d` 阶矩阵后独立 Gauss-Jordan）。
- **零系数规则**：显式稀疏清单列出但系数全零的边被丢弃；`None` 与全零矩阵
  等价；声明结构与非零系数取交集；零块不抬高槽位需求。
- **规划最优性**：具名夹具的最优值与独立 `frozenset` Dijkstra 完全一致
  （链 K=2 → 3；重算夹具 K=3 → 6 且块 3 恰重算一次、K=4 → 5；
  菱形 K=3 → `None` 不可行、K=4 → 5）；60 个种子随机小系统在
  `K=need` 与 `K=need+1` 下精确规划与暴力 oracle 求解次数逐一相等；
  40 个种子上贪心计划合法且求解数不小于精确最优；具名夹具上贪心在重算
  场景 K=3 同样得到 6 次求解并被执行器验证（输出 `0:0:0=1`、
  `0:0:1=-1/360`），菱形 K=4 得到正确手算值 `x0=27/8`，菱形 K=3 则明确抛
  `SlotCapacityError`。
- **轨迹不变量**：每个计划逐步校验
  `resident_at_execute = resident_before - released`、
  `retained = resident_at_execute ∪ {executed}`、
  所有依赖在执行时同槽、`|retained| ≤ K`、计数与动作一致
  （`tests/oracle.py: legal_trace_invariants`）。
- **题面交错/边界场景**：`K=1` 对 4 个独立对角块逐块释放清扫
  （轨迹 `released=[(),(0,),(1,),(2,)]`）；请求 `[0,3]` 时块 3 在第 1 步
  输出、第 5 步重算以服务块 0；全系统请求在 K=3 下结果与稠密 oracle 一致；
  `d≤2, q≤2` 的随机紧槽计划全部分量对拍稠密解。
- **执行器与 CLI**：计划执行的内置交叉校验；篡改槽位/缺失依赖/释放不在槽
  块均抛 `PlanExecutionError`；8 个 CLI 子进程测试覆盖 `demo`、JSON 求解、
  不限槽 direct 模式、`--slots` 覆盖、`--trace`、`--out`、不可行退出码 2、
  缺文件退出码 2。

开发期还做过两类额外的离线探索核对（脚本为临时脚手架，未纳入仓库）：
对 1200 个随机有序稀疏配置，精确规划与独立 oracle 的最小求解数零分歧、
贪心计划全部可执行；对 `n≤5` 的全部 `2^10` 种上三角边集与请求子集做
穷举扫描，定位了上述最小重算夹具（n=5，K=3，最优 6 次）与 K=3 全局不可行
菱形，并据此固化为仓库内的回归测试。

未覆盖/限制（如实说明）：未对接任何真实账户、设备或外部系统；未运行也未
生成任何攻击/利用载荷；未安装第三方依赖；精确搜索的指数状态空间只保证
小实例最优，超大实例应使用 `greedy_plan` 或提高/设置 `max_states`；
当前实现要求各块尺寸统一（题面“各块整数系数”按统一块维建模，标量块为
`d=1`）。
