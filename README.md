# 混合内存运行时小规模放置规划器

两层内存（快层 / 慢层）的**精确**放置规划器。给定每页在每轮的读写次数、
两层访问代价、轮间迁移带宽上限、初始布局与脏位，输出总代价最低的每轮布局、
轮间迁移明细和实际带宽，并把运行结束时脏页的强制落盘也计入成本。

仅使用 Python 3.11 标准库，无第三方依赖。

## 形式化模型

### 实体与限制

- 页数 `N ≤ 8`，轮数 `T ≤ 10`，页编号为 `0 .. N-1`。
- 快层最多容纳 `fast_capacity` 个等大页；慢层容量不限。
- **轮内布局固定**：迁移只发生在相邻两轮之间（第 0 轮之前没有迁移阶段）。
- 所有代价与带宽均为非负整数。

### 状态

内部用位掩码表示集合，一个 DP 状态是 `(fast, dirty)`，满足 `dirty ⊆ fast`：

- `fast`：本轮驻留快层的页；
- `dirty`：本轮开始时快层中比慢层副本新的脏页。

轮内对快层页发生写之后，该页在本轮结束时变脏：

```
dirty_after = (dirty_before ∪ 本轮发生写的页) ∩ fast
```

### 轮间迁移的带宽与代价

设某迁移阶段把集合 `D` 降层、集合 `P` 升层（两者不相交）：

| 操作 | 带宽单位 | 费用 |
| --- | --- | --- |
| 慢→快升层（promote） | 1 | `migrate_cost` |
| 干净页快→慢降层 | 1 | `migrate_cost` |
| 脏页快→慢降层 | **2**（先写回 1 + 再迁移 1） | `migrate_cost + writeback_cost` |

因此阶段带宽为 `|P| + |D| + |D 中脏页数|`，必须 `≤ bandwidth_limit`。
同一阶段内允许先降层腾出空位、再升层填入；没有空位时升层无法完成，
这一点由容量约束自动保证。升层上来的页按**干净**处理；继续驻留快层的页
其脏位保持不变（不存在“驻留期间清脏”的操作）。

### 末轮落盘

最后一轮结束后，所有仍驻留快层的脏页必须写回慢层，每页消耗 1 单位带宽、
费用为 `writeback_cost`。该落盘阶段同样受 `bandwidth_limit` 约束；若脏页数
超过上限且没有任何可行序列，则抛出 `NoFeasiblePlanError`。

### 目标

最小化

```
总代价 = 各轮访问代价之和
       + 各迁移阶段费用
       + 末轮落盘费用
```

访问代价按页的驻留层与该轮读/写次数逐页累加。

### “最热页挤不进来”的处理

若下一轮最热页需要替换一个脏页，则“脏页降层（2 单位）+ 热页升层
（1 单位）”共需 3 单位带宽。带宽不足时，规划器通过全量 DP 自动在两类
策略中选优：

1. **提前调整**：在更早的迁移阶段先把脏页写回降层，后续再升层热页；
2. **放弃迁入**：本轮不做该替换，热页继续从慢层服务。

## 算法

对 `(fast, dirty)` 状态做动态规划，规模上界为

```
sum_{k=0..C} C(N,k) · 2^k
```

`N=8, C=4` 时约 1.7k 个状态；每轮拆成“访问子步”和“迁移子步”，迁移子步
枚举全部合法快层布局并按带宽上限剪枝，保留前驱指针。末轮在出口状态上
附加落盘费用后取最优，再沿前驱链重建每轮布局与每个阶段的明细。

平局时按状态掩码数值最小者优先（最保守、驻留页最少的布局），保证结果
完全确定、可复现。

## 公开 API

包名 `hmplanner`，全部入口均可从包根导入：

### 输入

```python
from hmplanner import AccessRound, PlannerInstance

access = AccessRound(reads=(r0, r1, ...), writes=(w0, w1, ...))

inst = PlannerInstance(
    accesses=(access, ...),          # 每轮一个 AccessRound，长度一致
    fast_capacity=C,                 # 1 <= C <= N
    bandwidth_limit=B,               # 每阶段带宽上限，非负
    fast_read_cost=..., fast_write_cost=...,
    slow_read_cost=..., slow_write_cost=...,
    migrate_cost=..., writeback_cost=...,
    initial_fast=frozenset({...}),   # 初始快层页，<= C
    initial_dirty=frozenset({...}),  # 初始脏页，必须是 initial_fast 子集
)
```

参数非法（页数/轮数越界、负代价、向量长度不一致、脏页不在快层等）抛出
`hmplanner.PlannerInputError`。

### 求解与输出

```python
from hmplanner import solve, NoFeasiblePlanError

plan = solve(inst)   # 无可行方案时抛 NoFeasiblePlanError
```

`Plan` 包含：

- `plan.rounds`：每轮一个 `RoundLayout` —— `round_index`、`fast_pages`、
  `dirty_before`、`dirty_after`、`read_counts`、`write_counts`、`access_cost`；
- `plan.phases`：`T-1` 个 `migration` 阶段 + 1 个末尾 `flush` 阶段，每个
  `PhaseReport` 给出 `promotions`、`clean_demotions`、`dirty_demotions`、
  `writebacks`、`bandwidth_used` / `bandwidth_limit`、`migration_cost`；
- 汇总：`total_access_cost`、`total_migration_cost`（含落盘）、
  `total_bandwidth`（含落盘）、`total_cost`。

所有页集合字段都是按页号升序的元组。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

仓库根目录即为导入根（`hmplanner/` 与 `tests/` 并列），无需安装任何依赖。

## 验证范围

测试位于 `tests/`，其中 `tests/helpers.py` 提供两套与引擎实现完全独立的
交叉验证工具：

1. **独立暴力枚举求解器** `brute_force_min_cost`：枚举全部布局序列，独立
   重算访问/迁移/落盘费用与带宽，返回最优值或 `None`（不可行）；
2. **计划校验器** `validate_plan`：逐轮核对容量、脏位演化、初始布局固定、
   阶段迁移集合、带宽上限、费用与汇总账目。

实测覆盖：

- 手算正常场景：干净页同阶段降层+升层的替换是最优解（含逐字段断言）；
- 边界：单轮只落盘、`bandwidth_limit=0` 冻结布局、零代价平局的确定性、
  快层允许空位、末轮落盘不可行时抛错；
- 题面交错：脏页降层独占 2 单位导致 `B=1` 必须放弃迁入；`B=2` 时 DP 选择
  提前一轮写回降层、下一轮再升层热页（含逐阶段带宽断言）；
- 脏位语义：升层页干净、驻留页脏位保持、轮内写置脏、脏页降层与落盘的
  写回费用；
- 输入校验：页数/轮数上限、容量与脏位一致性、负整数与向量长度；
- 随机合成数据：40 例常规 + 额外 120 例（共 160 例）小规模随机实例，逐例
  与暴力枚举最优值比对，并由校验器检查返回计划；不可行实例同时验证两侧
  结论一致；
- 最大规模冒烟：8 页 / 10 轮 / 容量 4 的实例可解，实测约 0.1 秒内完成。

所有断言均基于实际执行输出；随机用例使用固定种子，结果可复现。
