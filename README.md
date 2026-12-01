# demand_scheduler — 按通知分叉的机房需量调度库

面向值班系统的纯 Python（标准库）调度库：输入各采样段负载、分时电价、离散电池
容量/充放电速率/转换损耗、开始前两段既有取电，以及可能在不同边界才公布的限电
通知；在 **不预知未来通知** 的前提下，为至多 12 段、8 条情景求一个**最坏总费用
最低**的、按通知分叉的充放电动作表，并输出最坏账单与逐段荷电。

- Python：3.11.6（仅用标准库 `fractions` / `dataclasses` / `itertools` /
  `unittest` 等，**无第三方依赖、无需联网、无需安装**）
- 求解是离散动作空间上的**精确** minimax 动态规划（整数缩放 + `Fraction` 复核），
  不是启发式；极小实例另用全枚举交叉验证最优性。

## 1. 问题模型与关键规则

设规划期为 `T` 个等长采样段 `t = 0..T-1`（题面上限 `T=12`），每条情景是一条
通知轨迹（上限 8 条）。

- **能量单位**：`loads[t]` 与网格取电 `g[t]` 为每段能量（kWh；`soc_step_kwh=1`
  时数值即 kWh）。段长 `segment_hours`（默认 1 小时）。
- **离散电池**：SOC 为整数步，取值 `0..capacity_steps`；决策 `u` 为每段整数
  步变化：`u>0` 充电（电池侧存入 `u` 步，电网耗电 `u*soc_step_kwh/charge_efficiency`），
  `u<0` 放电（电池侧减少 `-u` 步，向负载交付 `-u*soc_step_kwh*discharge_efficiency`），
  SOC 转移恒为 `soc_end = soc + u`。约束充放电速率、容量上下限；模型不允许倒送
  （`g[t] >= 0`，放电不超过段负载）。物理 kWh/kW 可经
  `BatterySpec.from_kwh(...)` 换算成离散步。
- **电费**：`energy_cost = Σ_t price[t] * g[t]`。
- **需量费（只收一次）**：取所有**在规划期内结束**的连续三段窗平均取电量的
  最大值 `D`，`demand_charge = demand_price * (D / segment_hours)`
  （`demand_price` 单位 元/kW）。开始前两段既有取电 `pre_draws=[g_{-2}, g_{-1}]`
  按时间顺序拼在序列最前，因此：
  - 结束于 `t=0` 的窗 = `mean(g_{-2}, g_{-1}, g_0)`；
  - 结束于 `t=1` 的窗 = `mean(g_{-1}, g_0, g_1)`；
  - 结束于 `t=e>=2` 的窗 = `mean(g_{e-2}, g_{e-1}, g_e)`。
  共 `T` 个窗，最大值只乘一次需量单价。
- **限电通知** `Notice(notice_id, arrive_at, start, end, grid_cap)`：
  在边界 `arrive_at`（即第 `arrive_at` 段决策前）公布，对 `start..end` 段施加
  网格取电上限 `grid_cap`。调度第 `t` 段时只能使用 `arrive_at <= t` 的通知。
- **共同前缀（非预期性）**：在同一深度 `t`，已收到通知签名相同的情景属于同一
  信息节点，该段必须使用同一个 `u`。库据此构造情景信息树（森林：`arrive_at=0`
  的不同通知历史会形成多个根节点），DP 在每个节点只选一个动作，在子节点间取
  `max`（最坏情景），在本节点动作间取 `min`。
- **限电期间不丢负载**：模型没有切负载变量，每个候选动作都按
  `g = load + 充电电网能耗 - 放电交付` 满足全量供电；违反限电上限/SOC/速率的
  动作直接不可行。若不存在可行策略，`solve` 抛出 `InfeasibleError`
  （含违例明细）。
- **检修结束最低电量**：`make_problem(..., maintenance_end=m,
  maintenance_min_soc=k)` 在正常情景（`kind="normal"`）所在的 `m` 段末节点
  附加 `soc_end >= k` 约束；若该节点与其他情景共享，则共享动作同样受此约束。

目标：`min_{通知分叉策略} max_{情景 s} (电费_s + 需量费_s)`。

## 2. 公开 API

```python
from demand_scheduler import (
    make_problem, make_notice, BatterySpec, Scenario,
    solve, solve_clairvoyant, evaluate_sequence, evaluate_tree_policy,
    demand_peak, demand_charge, window_reports,
    brute_force_optimum, build_showcase_problem, run_showcase,
    InfeasibleError, ValidationError,
)

bat = BatterySpec(capacity_steps=14, initial_soc=2,
                  charge_rate_steps=4, discharge_rate_steps=7,
                  charge_efficiency=0.9, discharge_efficiency=0.9)

na = make_notice("NA", arrive_at=1, start=2, end=4, grid_cap=8)
nb = make_notice("NB", arrive_at=1, start=5, end=6, grid_cap=5)

problem = make_problem(
    loads=[5, 4, 10, 9, 10, 9, 9],
    prices=["0.30", "0.20", "0.70", "0.90", "0.90", "1.30", "1.30"],
    battery=bat,
    scenarios=[
        Scenario("world_a", kind="curtailment", notices=(na,)),
        Scenario("world_b", kind="curtailment", notices=(nb,)),
    ],
    pre_draws=[12, 8],      # 开始前两段 g_{-2}, g_{-1}
    demand_price="10",      # 元/kW（segment_hours=1 时即对三段均值计费）
    segment_hours=1,
    maintenance_end=None,   # 或例如 2 + maintenance_min_soc=7
)

sol = solve(problem, clairvoyant=True)   # clairvoyant 可选：逐情景预知最优
print(sol.worst_bill, sol.worst_scenario_id)
print(sol.render_report())               # 分叉树 + 动作表 + 账单 + 逐段荷电
print(sol.to_json())                      # 完整 JSON 安全字典
```

主要返回对象：

- `Solution.action_rows`：按段排序的动作表行 `ActionRow`（段、节点、通知分叉
  标签、适用情景、`u`、充放方式、网格取电、段初/段末 SOC、上限、检修下限）。
- `Solution.policy_action: {node_id: u}`：每个信息节点的共享动作（可直接交给
  值班系统执行/回放）。
- `Solution.scenario_results[sid]`：`ScenarioResult`，含 `traces`（逐段
  `SegmentTrace`：动作、SOC、`grid_draw`、电费、该段结束窗均值、运行需量峰值、
  该情景当时上限）、`soc_at_end`、`grid_draws`、`energy_cost`、
  `demand_peak_mean`、`demand_charge`、`total_bill`、`feasible/violations`。
- `Solution.worst_bill / worst_scenario_id / dp_worst_bill / stats`。
- `Solution.clairvoyant[sid]`：每条情景在**全知**（其全部通知视同 t=0 已知）
  下的最优账单与动作序列——即现场受共同前缀约束永远拿不到的更便宜计划。
- `Solution.showcase_check`（由 `compute_showcase_check` / `run_showcase`
  填充）：逐情景预知差额、共同前缀冲突段、以及“按某一侧预知序列盲目开环执行”
  在其他情景下的可行性/账单。
- 工具函数：`window_reports / demand_peak / demand_charge`（需量窗）、
  `evaluate_tree_policy(problem, {node_id:u})`（核验任意动作表）、
  `evaluate_sequence(problem, actions)`（开环序列跨情景核验）、
  `brute_force_optimum(problem)`（极小实例全枚举对照）。
- 异常：`ValidationError`（输入不一致）、`InfeasibleError`（无可行策略，带
  `violations`）。

## 3. 运行方法

在工作区根目录（本 README 所在目录，`demand_scheduler/` 的父目录）执行：

```bash
# 全部测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 只跑某个模块
python3 -m unittest tests.test_showcase_gap -v

# 运行“无法提前选边”的标准算例，打印完整报告与核对结果
python3 examples/run_showcase.py
# 或
python3 -m demand_scheduler.showcase
```

仅需 Python 3.11（实测 3.11.6）与标准库；不需要 `pip install`、不需要网络。

## 4. 验证范围与实测证据（本地合成数据）

所有验证均为本地合成数据，未读取任何凭据、未访问网络、未安装依赖。最近一次
完整运行：

```
$ python3 -m unittest discover -s tests -v
Ran 49 tests in 2.420s
OK
```

49 个测试分布在 7 个文件：

| 测试文件 | 覆盖内容 |
|---|---|
| `tests/test_demand.py` (7) | 前两段既有取电进入第一/第二窗、窗索引与均值、最大值只取一次、`segment_hours` 功率换算、T=1/T=2 边界 |
| `tests/test_engine_basic.py` (6) | 手算套利最优（16.8=84/5，SOC 轨迹精确）、零速率直通、T=1 唯一窗含两段前置取电、浮点输入+JSON、**极小分叉实例 DP 与 4⁵=1024 种节点动作全枚举最优完全一致**、动作表覆盖全部节点 |
| `tests/test_model_validation.py` (9) | 长度/数量/重复 id/越界/负值/电池边界/效率范围/小数精确 `Fraction`/kWh 换算 |
| `tests/test_nonanticipativity.py` (6) | 根节点全员同动作、同节点同动作、动作表按段划分情景、通知到达边界驱动树分裂、t 决策不使用未到达通知、`arrive_at=0` 形成多根 |
| `tests/test_curtailment_boundaries.py` (11) | 紧限电下预充放电且不丢负载（唯一强制轨迹 `[+4,+4,+4,-6,-6,-6]`、段末 SOC `[10,14,18,12,6,0]`、限电段 g=43/10）、不可行实例抛错、检修末电量下限（满足/不可能/共享节点约束）、最后边界通知、同边界不同上限分叉、重叠通知取最紧上限、转换损耗电量平衡 |
| `tests/test_showcase_gap.py` (6) | 标准选边算例的全部结构性与精确数值断言 |
| `tests/test_max_scale.py` (4) | T=12、S=8、73 个树节点的丰富交错通知实例：全情景可行、12 段轨迹、检修下限、最坏值=情景最大值且 DP=仿真、JSON 完整、8 条预知下界；实测 robust+8 次预知求解约 0.37–0.43 s |

### 标准“选边”算例的实测结果（`examples/run_showcase.py`）

7 段、2 情景；两条限电通知都在边界 1 才公布，因此 **t=0 是唯一的盲决策共享段**。
求解器（13 个树节点、15,702 个 DP 状态、39,823 次动作枚举、robust 求解
0.069 s）给出共享动作 `u0=+3`：

| 情景 | 独自预知最优账单 | 现场 minimax 策略在该情景账单 | 差额 | 相对多付 |
|---|---:|---:|---:|---:|
| world_a（早中期限电 t2–4, cap 8） | 136.1563（其预知 `u0=+2`） | 139.0233 | **+2.8670** | 2.11% |
| world_b（晚期紧限电 t5–6, cap 5） | 138.4381（其预知 `u0=+4`） | 141.1370 | **+2.6989** | 1.95% |

- 冲突段精确断言：`t=0` 共享节点上两条预知计划的首动作分别为 `+2` 与 `+4`，
  而 minimax 折中为 interior 的 `+3`（精确差额分数
  `7741/2700` 与 `2429/900`，测试逐一分断言）。
- 盲目选边的后果（实测违例）：
  - 照搬 world_a 的预知开环序列到 world_b：t5、t6 网格取电均为 9，超过 cap 5
    → 2 处限电违例，**不可行**；
  - 照搬 world_b 的预知序列到 world_a：t2/t3/t4 网格取电
    11.111/8.100/10 超过 cap 8 → 3 处违例，**不可行**。
- 结论由测试 `test_showcase_gap.py` 固化：每条情景单独都有更便宜的预知计划，
  但共同前缀使现场无法提前选边；`all_scenarios_have_cheaper_clairvoyant=True`、
  `conflict_exists=True`、`robust_beats_every_naive_pick=True`。

### 正确性复核方式

1. DP 内部用实例分母构造整数缩放 `K`，热循环全部整数运算；DP 的缩放最坏值与
   `evaluate` 的 `Fraction` 逐段仿真账单在每次 `solve` 中做精确相等断言
   （`dp_worst_bill == worst_bill`），全部测试通过。
2. 极小分叉实例上与 `brute_force_optimum` 的全策略枚举结果一致
   （`test_dp_optimum_equals_exhaustive_enumeration`）。
3. 关键手算例（套利 16.8、零速率需量 143、T=1 窗 74/3、损耗电量平衡、强制
   预充轨迹）均有精确 `Fraction` 断言。

## 5. 算法与复杂度

- 先把通知轨迹按 `arrive_at<=t` 的通知内容指纹分组，构造信息树（节点数
  ≤ T·S；本题规模实测 13–73）。
- 每个节点的状态为 `(SOC 步, g_{t-2} 缩放整数, g_{t-1} 缩放整数, 迄今最大
  三段窗和)`；状态空间随离散容量/速率与窗取值数增长，`T≤12, S≤8` 下毫秒–
  亚秒级（最大规模含 8 次预知求解 < 0.5 s，本机实测）。
- 递推为精确 minimax：节点枚举全部可行整数 `u`，叶端计入一次需量费，内部
  节点 `段电费 + max_子节点值`，节点取 `min`；记忆化 + 确定性平局规则保证
  可复现。

## 6. 假设与边界说明

- 负载、电价对所有情景相同；不确定性仅来自限电通知轨迹（题面输入即如此）。
- 电池为离散步模型（题面“电池离散容量”）；最优性是对该离散动作空间的精确
  最优。连续容量/连续功率可先用 `BatterySpec.from_kwh` 离散化后使用。
- 不允许向电网倒送；若实际允许余电上网，需要扩展 `g>=0` 约束与售电收益项。
- 通知的限电窗按给定 `[start,end]` 生效；对规范数据（限电不早于通知公布）
  节点的组内最严上限就是当时已知上限。求解器对同节点所有成员情景的物理上限
  取最严值，因此即使出现“窗口早于到达”的非规范数据也能保证共享动作在各世界
  可执行。
- 所有数值算例为合成数据，账单金额/单价为量纲一致的演示取值，不代表任何真实
  机房或电价；未对真实目标做任何访问。

## 7. 目录

```
demand_scheduler/
  numerics.py        Fraction 转换/格式化
  model.py           Problem/BatterySpec/Notice/Scenario、构造校验、电量平衡
  demand.py          三段窗与需量费（含前两段）
  tree.py            通知信息树与共同前缀分组
  engine.py          整数缩放精确 minimax DP、预知求解、策略评估入口
  evaluate.py        动作表/开环序列的逐情景仿真与违例核验
  bruteforce.py      极小实例全枚举对照
  solution.py        结果对象、JSON 序列化、中文文本报告
  showcase.py        “无法选边”标准算例与核对
examples/run_showcase.py   标准算例运行脚本
tests/test_*.py            49 个 unittest 断言
scripts/                   调参/曲线诊断/搜索脚本与实测输出（开发留痕，非库依赖）
```
