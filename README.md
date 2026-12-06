# 楼内无障碍方位发布器（direction-publisher）

面向“向访客播报前往公开房间的方位，同时保护受限区域内人员位置”的离线
决策程序。输入楼层可通行格、候选起点、公开路标，以及每个路标允许播报的
扇区宽度与误差代价；在“整条播报发布后至少有 `k` 个候选起点能生成同一串
扇区编号”的约束下，求代价最低的联合方案（每个路标可播报真实扇区或静音，
静音是播报串中的可观察符号）。输出严格分离：

* **访客播报** `Broadcast`：只含每个路标的扇区编号/静音与中文文案；
* **审核员候选集合** `Solution.auditor` / JSON 的 `auditor_only`：仅供
  审核员核对，不进入访客文案。

仅使用 Python 3.11 标准库，无第三方依赖、无网络访问。

---

## 1. 运行方法

环境：Python 3.11.6（`python3 --version` 应为 3.11.x）。

```bash
# 运行全部测试（题面要求的验证命令）
python3 -m unittest discover -s tests -v

# 运行内置本地合成场景演示（含边界射线与交错约束，人类可读报告）
python3 -m publisher --demo
# 或
python3 run_demo.py

# 求解自己的 JSON 问题，结果以 JSON 打印到 stdout
python3 -m publisher examples/problem.json            # 题面字面策略（静音免费）
python3 -m publisher examples/problem_guided.json  # 带静音代价的混合最优方案
python3 -m publisher examples/problem.json -o result.json
```

`examples/problem.json` 是规范交错场景的题面字面输入（`k=5`、静音代价 0，
最优为全静音、审核集 8 个候选）；`examples/problem_guided.json` 给每个
路标设置 `mute_cost=10`，最优方案为 `L1=M, L2=6, L3=3`、总代价 15、
审核集 5 个候选。

---

## 2. 形式化模型与关键语义

### 2.1 坐标与方位

* 格心坐标为整数 `(x, y)`：`x` 向东、`y` 向北；格心连线方位向量为
  `d = (target_x - start_x, target_y - start_y)`，全程整数运算，
  不使用 `atan2`/浮点角度参与判定。若把格心写成 `(x+0.5, y+0.5)`，
  所有坐标差仍是同样的整数 `d`，方位判定完全不变。
* 楼层可通行格 `Floor.cells` 是坐标定义域；默认校验实际起点、候选起点与
  路标位置都在可通行格内（`Problem(check_floor=False)` 可关闭）。
* 按题面要求，方位比较**只看格心连线**，不做沿墙寻路或视线遮挡。

### 2.2 预定义整数边界射线与扇区编号

默认 8 条预定义整数边界射线，按**顺时针**次序、从东开始：

| 编号 `k` | 射线 `C_k` | 罗盘 | 覆盖的顺时针角度（含起点、不含终点） |
|---|---|---|---|
| 0 | `(1, 0)` | 东 | `phi ∈ [0°, 45°)`（东射线 `C0` 归 `S0`） |
| 1 | `(1, -1)` | 东南 | `[45°, 90°)` |
| 2 | `(0, -1)` | 南 | `[90°, 135°)` |
| 3 | `(-1, -1)` | 西南 | `[135°, 180°)` |
| 4 | `(-1, 0)` | 西 | `[180°, 225°)` |
| 5 | `(-1, 1)` | 西北 | `[225°, 270°)` |
| 6 | `(0, 1)` | 北 | `[270°, 315°)` |
| 7 | `(1, 1)` | 东北 | `[315°, 360°)` |

其中 `phi` 是从东射线顺时针量起的角度。题面规定“**扇区端点归顺时针
一侧**”：边界射线 `C_k` 计入它顺时针一侧的扇区 `S_k`（即上表区间含
左端点），而 `C_{k+1}` 不计入 `S_k`。例如正东向量 `(1,0)` 编号为 `0`，
东南射线 `(1,-1)` 编号为 `1`，东北射线 `(1,1)` 编号为 `7`；缩放向量
`(2,2)` 与 `(1,1)` 同归属。

判定只用整数叉积。对窄楔形 `S_k`：

```
cross(C_k, d) <= 0  且  cross(d, C_{k+1}) < 0
```

即精确实现半开区间归属，无浮点端点误差。测试在 `[-25,25]^2` 全整数
向量上验证：每个方向恰好命中一个扇区；与射线共线的向量一律归入同向
射线编号；非边界向量与独立的 `atan2` 参考实现一致（1000+ 样本）。

路标允许的扇区宽度以“基础间隔数” `w` 给出（`Landmark(sector_width_deg=...)`
接受 `45/90/180/360`，对应 `w=1/2/4/8`；也可用
`width_steps_from_degrees`）。合并扇区编号 `q = base_k // w`，合并后
的实际端点仍遵循同一归属规则（内部基础射线不再是该宽度下的端点）。
例：90° 网格下正南 `(0,-1)` → 编号 `1`（Q1 的顺时针侧起点），
正东 `(1,0)` → `0`，正西 `(-1,0)` → `2`。

若起点与路标格心重合，方位向量为零，返回专用标签 `CENTER_SECTOR = -1`，
它照常参与编号串相等比较，访客文案会说明“格心重合”。

### 2.3 播报串、候选签名与匿名约束

设路标有序列表为 `L_0..L_{m-1}`（播报顺序即列表顺序）。对方案中每个
路标 `i`，动作二选一：

* `mute`（静音）：播报串第 `i` 位为 `None`（紧凑记号 `M`）。静音是
  发布方案层面的决定，对所有候选完全相同，因此作为**可观察符号**保留在
  串中，但不施加几何筛选；
* `report`（播报）：播报**实际起点**到 `L_i` 的真实扇区编号
  `q*_i = grid_i.classify(bearing(actual, L_i))`，代价为
  `error_cost_i`。

候选起点 `c` 能生成同一串编号，当且仅当对所有 `report` 位置 `i`：

```
grid_i.classify(bearing(c, L_i)) == q*_i
```

求解器为每个路标预计算“实际编号等值掩码” `M_i`（候选下标位集），
方案的审核候选集掩码为 `⊓_{i∈report} M_i`（空播报集为全体候选）。
可行性：`popcount(mask) >= k`。

### 2.4 代价与优化

方案总代价为各动作代价之和，内部用 `fractions.Fraction` 精确求和
（JSON 的 `0.1` 也不会因浮点改变最优选择）。默认严格按题面字面：
播报代价 = 路标 `error_cost`，**静音代价为 0**（题面只给出“误差代价”，
未规定静音代价）。

> **重要的建模性质（已被测试锁定）**：在“静音自由且可行条件是匿名集
> 下界”的字面模型下，全静音方案的匿名集是全体候选（最大），代价为 0，
> 而任何播报只会收缩匿名集并增加正代价。因此只要 `k ≤ 候选数`，字面
> 模型的唯一最优就是**全部路标静音**，审核集为全体候选；若 `k > 候选数`
> 则任何方案都不可行（`Solution.feasible=False`，给出说明）。
>
> 为了让发布器同时支持真实运营中“静音也有指引损失”的权衡，
> `Landmark(mute_cost=...)` 与 `Problem(default_mute_cost=...)` 提供
> 静音代价旋钮（默认 0，即题面字面语义）。设置正静音代价后，求解器会
> 选出非平凡的混合方案；`--demo` 的策略 B 与
> `tests/test_solver.py::TestGuidedTradeoffPolicy` 用手工核验的交错
> 场景验证了这一最优解。求解引擎本身对两种代价模型完全相同。

平局规则（题面未指定，此处固化）：总代价相同 → 播报路标数更少 →
按路标顺序取 `0=mute, 1=report` 的字典序最小模式。

### 2.5 算法与复核

* `publish(problem)`：DFS 枚举 `2^m` 个联合方案，使用 Python 大整数
  位掩码维护候选集，并做两类安全剪枝：
  1. 当前掩码基数已 `< k`：后续动作只会增加约束（掩码只缩不胀），剪枝；
  2. 部分代价已超过当前最优代价：所有剩余代价非负，剪枝。
  动作按代价升序探索以尽早获得上界。
* `solve_exhaustive(problem)` / `enumerate_plans(problem)`：无剪枝
  全枚举，作为独立预言机。
* `verify_solution(problem, solution)` 与
  `candidates_matching_broadcast(...)`：从最终发布串反推候选集，
  必须与求解器给出的审核集逐点一致且大小 ≥ `k`。
* 测试中另有 150 个固定种子随机问题（路标数 1–5、宽度 45/90/180/360、
  随机代价与 `k` 含 `k=C+1`），断言分支限界结果与全枚举在
  可行性/精确代价/模式/审核掩码上完全一致，并通过独立审计反推。

复杂度：最坏 `O(2^m · m)`（`m` 为路标数；位掩码运算与候选数无关，
掩码为 `C` 位整数）；剪枝后实际访问更少。合成验证规模
`C ≤ 10, m ≤ 5`，测试套件秒级完成。

---

## 3. 公开 API

```python
from publisher import (
    publish, Problem, Floor, Landmark, Solution, Broadcast,
    SectorGrid, DEFAULT_CLOCKWISE_RAYS, sector_index_between,
    problem_from_dict, problem_to_dict, load_problem, solution_to_dict,
    build_canonical_problem, build_demo_problem, InvalidProblem,
)

# 1) 直接构造
floor = Floor.from_cells([(x, y) for x in range(5) for y in range(5)])
# 也支持 ASCII：Floor.from_ascii([".....", ...])，首行对应最北侧 y 最大。
problem = Problem(
    floor=floor,
    actual=(2, 2),                 # 实际起点（通常在 candidates 中）
    candidates=[(2, 2), (3, 2), ...],
    k=5,                           # 至少 k 个候选生成同一串编号
    landmarks=[
        Landmark(id="L1", name="东公开厅", position=(4, 2),
                  sector_width_deg=45, error_cost=1),
        Landmark(id="L2", position=(2, 4), sector_width_deg=45,
                  error_cost=2, mute_cost=10),   # 可选：静音代价
        Landmark(id="L3", position=(4, 4), sector_width_deg=90,
                  error_cost=3),
    ],
    default_mute_cost=0,           # 题面字面：静音免费
)

solution = publish(problem)

solution.feasible                 # bool
solution.cost                     # Fraction，精确最优代价
solution.plan.pattern             # 如 (0, 1, 1)，与路标顺序对齐
solution.broadcast.sequence       # 如 (None, 6, 3)：None=静音，int=扇区编号
solution.broadcast.compact        # "L1=M|L2=6|L3=3"
solution.broadcast.visitor_message()   # 给访客的中文播报（不含候选信息）
solution.auditor                  # ((2,2), (1,2), ...) 审核员候选起点集合
solution.anonymity_size           # 审核集大小（>= k）
```

其他常用函数：

* `sector_index_between(start, target, sector_width_deg=45)`：单对方位
  的精确扇区编号；
* `SectorGrid(rays=DEFAULT_CLOCKWISE_RAYS, width_steps=w)`：可自定义
  射线网格的分类器，`.classify(vector)` / `.classify_between(start,target)`
  / `.sector_count` / `.sector_hint(q)`；
* `build_views(problem)`：返回每个路标的实际编号、等值掩码与标签掩码
  （审核/二次开发用）；
* `enumerate_plans(problem)`：逐方案产出 `(Plan, auditor_mask, size)`；
* `verify_solution(problem, solution)`：发布串独立复核；
* `load_problem(path)` / `problem_from_dict(d)` /
  `solution_to_dict(sol)` / `problem_to_dict(problem)`：JSON 互操作；
* `build_canonical_problem(k=5, mute_cost=0, mute_costs=None)` /
  `build_demo_problem()`：本仓库的手工核验合成场景。

### JSON 输入 schema（`examples/problem.json` 即实例）

```json
{
  "floor": { "cells": [[0, 0], [1, 0]] },
  "actual": [2, 2],
  "candidates": [[2, 2], [3, 2]],
  "k": 5,
  "default_mute_cost": 0,
  "landmarks": [
    {
      "id": "L1", "name": "东公开厅", "position": [4, 2],
      "sector_width_deg": 45, "error_cost": 1, "mute_cost": null
    }
  ]
}
```

`floor` 也支持 `{"ascii": [".....", "....#"]}` 或顶层 `passable` 列表；
宽度字段别名 `width_deg` / `sector_width`，代价别名 `cost`。

输出 JSON 分键：`broadcast`（访客）与 `auditor_only`（审核员，含
`candidates`、`size`、警示语），以及 `feasible/cost/cost_exact/plan/
note` 等求解元数据。

---

## 4. 目录结构

```
publisher/
  geometry.py      # 整数射线、叉积分类、宽度合并、边界约定
  model.py         # Floor / Landmark / Problem / Broadcast 与校验
  solver.py        # 位掩码、DFS 分支限界、全枚举预言机、审计反推
  serialization.py # JSON schema 与读写
  demo.py          # 手工核验的合成交错场景与演示报告
  cli.py           # python3 -m publisher 命令行
  __main__.py
tests/
  test_geometry.py     # 边界射线/端点归属/交错向量/宽度合并/性质校验
  test_model.py        # 楼层 ASCII、输入校验、去重、代价合法性
  test_solver.py       # 手工掩码、两种代价策略、k 边界、顺序对齐、150 例差分
  test_end_to_end.py   # JSON 往返、输出分离、CLI 子进程、README 同步
examples/
  problem.json     # 可直接喂给 CLI 的合成问题
run_demo.py        # 演示便捷入口
README.md
```

---

## 5. 验证范围与实测证据

* 验证方式：全部为本地合成数据与离线普通功能测试；不接触真实账户、
  设备或外部系统，不生成/运行任何攻击或绕过内容；未安装任何依赖。
* 几何：30+ 手工方向表（含全部 8 条边界射线、缩放射线、24 个交错整数
  向量、零向量）；`[-25,25]^2` 共约 2500 个非零整数向量的唯一归属
  检查；边界共线向量的顺时针归属精确性质；1000+ 非边界向量与独立
  `atan2` 参考比对；45/90/180/360 宽度合并与端点规则。
* 求解：规范场景的掩码与最优方案全部按手工推导断言（字面全静音；
  带静音代价时最优 `(0,1,1)`、代价 15、审核集 5 个候选的精确坐标）；
  `k=1/3/5/8/9` 阈值边界；路标重排后的串对齐；格心重合；实际起点不在
  候选集；重复求解确定性；150 个固定种子随机实例与无剪枝全枚举逐项
  一致并通过独立审计反推。
* 端到端：JSON 往返、`solution_to_dict` 可序列化、访客文案不含审核
  信息、`python3 -m publisher --demo` 与 `run_demo.py` 子进程退出码 0、
  JSON CLI（stdout 与 `-o`）可用。

最近一次完整测试命令与结果（Python 3.11.6，macOS，本地离线执行）：

```text
$ python3 -m unittest discover -s tests -v
...
----------------------------------------------------------------------
Ran 48 tests in 0.710s

OK
```

（耗时随机器波动，最近一次详细运行为 0.710s；非详细运行同样 48 项 OK。）

分模块用例数（均通过）：

| 测试文件 | 用例数 | 覆盖重点 |
|---|---:|---|
| `tests/test_geometry.py` | 11 | 8 条边界射线与缩放归属、24+ 交错整数向量、零向量、宽度合并端点规则、`[-25,25]^2` 唯一归属与独立浮点参考、非法宽度/网格 |
| `tests/test_model.py` | 12 | ASCII 楼层坐标方向、去重保序、越界/空候选/重复 id/负代价/非法宽度校验 |
| `tests/test_solver.py` | 17 | 手工掩码与交错关系、字面全静音最优、`k=1/3/5/8/9` 边界、带静音代价混合最优 `(0,1,1)/15/5 候选`、顺序对齐、中心重合、实际不在候选、确定性、150 例随机差分与审计反推 |
| `tests/test_end_to_end.py` | 8 | JSON 往返与 ASCII floor、访客/审核分离、`--demo`/`run_demo.py`/JSON CLI 子进程、README 命令同步 |
| **合计** | **48** | 全部 `ok` |

此外实际执行过的验证命令：

```text
python3 -m publisher --demo                      # 退出码 0，策略 A/B 报告与独立复核“通过”
python3 -m publisher examples/problem.json       # 退出码 0：cost=0, pattern=(0,0,0), 审核集 8
python3 -m publisher examples/problem_guided.json  # 退出码 0：cost=15, pattern=(0,1,1), 串 M|6|3, 审核集 5
```

开发期间还用独立脚本对 300 个随机问题做过“分支限界 vs 无剪枝全枚举”
差分（0 不一致），该差分的固定种子版本已固化为
`test_solver.py::TestRandomDifferential`（150 例）。所有结论均来自上述
实际执行与断言；本仓库不包含任何网络调用、依赖安装或攻击/绕过内容。
