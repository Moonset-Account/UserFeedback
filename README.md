# 分层金额迁移库（amount_migration）

把按**类别 / 月 / 总账**三个层次、以不同精度和中点规则入账的历史金额，迁移为只存
**最小单位整数明细**的新表。纯 Python 标准库实现，无第三方依赖，要求 Python 3.11+。

## 问题模型

- 每条旧明细行对应一个非负整数变量 `x_i`，满足候选范围
  `candidate_low <= x_i <= candidate_high`，并带一个参考值 `reference_i`。
- 三个层次各配置一个正整数尺度 `scale`（记录值必须是该尺度的倍数）和一个中点规则
  `MidpointRule`：
  - `HALF_UP`：精确中点向数值增大方向舍入；
  - `HALF_DOWN`：精确中点向数值减小方向舍入；
  - `HALF_EVEN`：银行家舍入，精确中点落到倍数计数为偶数的那个倍数。
- 每个层次的每个分组给出一条旧合计 `recorded`。该层次相关明细的原始和 `S`
  舍入后必须等于 `recorded`。三个层次**共用同一组明细变量**，同一笔明细不能按层次
  各自调整。
- 求解目标：
  1. 在所有可行明细中最小化总绝对偏移 `Σ |x_i − reference_i|`；
  2. 在所有最优解里，按原始 `row_id` 顺序取**字典序最小**的解。
- 若不存在可行明细，返回一组**不可约冲突约束（MUS）**：该子集整体不可行，而移除其中
  任意单个约束后其余约束可满足。

### 舍入可行域的表示

`feasible_sum_bounds(recorded, scale, rule)` 返回 `(low, high, excluded)`，表示
原始和 `S` 可行当且仅当 `low <= S <= high` 且 `S ∉ excluded`。闭包络覆盖该记录值的
Voronoi 格及相邻两个中点；中点规则通过排除集合表达（偶数尺度时每个相邻格各有一个
整数中点，奇数尺度不存在整数中点）。该表示与 `round_to_scale` 在正负整数轴上
通过穷举交叉验证保持一致。

## 公开 API

入口：

- `migrate(rows, level_configs, totals, node_budget=10**9) -> MigrationResult`

输入数据类（均为 `frozen=True` dataclass）：

- `DetailRow(row_id, reference, candidate_low, candidate_high, category, month)`
- `LevelConfig(scale, rule)`
- `GroupTotal(level, key, recorded)`；总账层固定使用键 `LEDGER_KEY = "*"`
- `MidpointRule`：枚举 `HALF_UP` / `HALF_DOWN` / `HALF_EVEN`

输出数据类：

- `MigrationResult`
  - `feasible: bool`
  - `details: tuple[DetailResult, ...]`，按 `row_id` 升序；
    `DetailResult(row_id, value, reference)`，另有只读属性 `deviation`
  - `totals: tuple[RecomputedTotal, ...]`，用旧规则从新明细回算；
    `RecomputedTotal(level, key, raw_sum, recorded, scale, rule)`，
    只读属性 `matches` 表示回算舍入值是否等于旧记录值
  - `objective: Optional[int]`：最小总绝对偏移，不可行为 `None`
  - `conflicts: tuple[ConflictConstraint, ...]`：不可行时的 MUS，
    可行时为空元组；`ConflictConstraint` 区分 `candidate_range` 与 `group_total`
    两类，并带人类可读的 `description`

辅助函数：

- `round_to_scale(x, scale, rule) -> int`
- `feasible_sum_bounds(recorded, scale, rule) -> (low, high, frozenset)`
- `sum_is_consistent(raw_sum, recorded, scale, rule) -> bool`
- `parse_decimal_amount(text, decimals) -> int`：定点小数字符串转最小单位整数，
  拒绝指数写法和超出 `decimals` 的小数位，不做静默舍入
- 常量 `LEVELS = ("category", "month", "ledger")`、`LEDGER_KEY = "*"`
- `BudgetExceeded`：搜索节点预算耗尽时抛出

### 输入校验

`migrate` 在求解前校验：三层配置齐全、尺度为正整数、规则合法、`row_id` 唯一、
金额非负、候选范围非空且包含参考值、记录值非负且为对应尺度的倍数、分组键与明细一致、
总账仅使用单一键 `*`、合计不重复。违反任一条抛 `ValueError`。

## 求解方法

`amount_migration/solver.py` 是纯标准库的精确分支定界求解器：

- 变量按“约束最多、领域最紧、行号最小”排序；
- 每个节点把变量领域与所属各分组的和区间实时相交剪枝；
- 最小化阶段以参考值为中心做环形取值（最近优先、平局取小），并用当前 incumbent
  做分支定界；
- 字典序阶段按原始行号、取值升序 DFS，配合“剩余变量最小可能代价”的可达性剪枝，
  要求叶节点目标恰好等于已证最优值，第一个叶节点即字典序最小最优解；
- MUS 用在当前活动集上迭代的 deletion filter：逐个尝试暂停约束，若剩余仍不可行
  则永久移除，否则保留；暂停某候选范围时，该行退化为由非负约束和幸存分组约束导出的
  有限包络，保证搜索始终终止。

`node_budget` 限制 DFS 节点数，超出抛 `BudgetExceeded`，可用于受限环境下的兜底。

## 运行方法

在工作区根目录（包含 `amount_migration/` 与 `tests/`）：

```bash
python3 -m unittest discover -s tests -v
```

仅用 Python 标准库，无需安装任何依赖，不访问网络、不接触真实账户或外部系统。

## 验证范围

全部为本地合成数据的离线功能测试，共 47 个用例，分四个模块：

- `tests/test_rounding.py`
  - 三种中点规则在正负数、奇/偶尺度、尺度 1 下的舍入；
  - `feasible_sum_bounds` 与 `round_to_scale` 在区间内逐个整数穷举比对；
  - half-even 偶数商/奇数商的中点归属与排除点；
  - 定点小数解析与非法输入拒绝。
- `tests/test_migration.py`
  - 可行实例与**穷举预言机**（笛卡尔积枚举全部取值）逐字段比对，包括最优目标值与
    字典序破平；
  - 参考值天然可满足时零偏移；显式构造对称最优解验证行号字典序；
  - 单笔明细被三层次同时约束的“不可分别调整”场景；
  - half-even 排除中点迫使取内点；half-up / half-down 在同一中点上的差异；
  - 40 组固定随机种子的小规模实例与穷举预言机一致；含可行与不可行两类。
- `tests/test_edge_cases.py`
  - 单行矛盾、多分组互斥、half-even 排除端点等不可行场景，并校验 MUS 的自最小性
    （MUS 整体不可行，移除其中任一单个约束即可行）；
  - 全部输入校验分支；空输入；无行但有合计；节点预算强制触发 `BudgetExceeded`；
  - 回算合计与旧记录值逐一相符。
- `tests/test_interleaving.py`
  - 6 行 × 三层次的较大交错实例，校验候选范围、各级回算、原始和一致、目标值口径；
  - 共享明细在三层舍入窗口交集中的单一取值；
  - 25 组随机可行实例的回算不变量；空成员分组的冲突解释。

### 已知边界

- 精确 DFS 的最坏复杂度随变量数和领域宽度指数增长；库面向小规模历史明细迁移，并提供
  `node_budget` 作为可中断手段。测试中的穷举预言机只用于 6 个变量以内、领域宽度
  个位数的合成实例。
- 金额建模为非负整数；负数舍入仅在 `round_to_scale` / `feasible_sum_bounds`
  原语层面保持整数轴上的全定义，迁移输入不接受负金额。
- 本库只实现题面规定的确定性、防御性约束判断与优化，不含任何利用、攻击或绕过逻辑。
