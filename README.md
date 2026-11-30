# viewupdater —— 只读连接视图的删除预演模块

## 问题模型

数据服务对外暴露一个**只读的等值连接结果**，结果在包语义（bag semantics）下
允许重复行。用户给出的是「投影值 + 要消去的重数」，后台需要预演：删除哪些
**基表行**才能实现该效果。

* 输入：至多 3 张小表、等值连接条件、投影列、每个可删行的稳定主键与删除代价，
  以及若干删除请求。
* 每个连接见证（witness）由实际基表行标识（表名 + 行号）组成；同一基表行可以
  参与多个相同或不同投影值的见证。
* 约束：请求的投影值重数必须**精确**减少指定份数，其余投影值及其重数保持原样。
* 优化目标（字典序）：
  1. 最小化被删行的总代价；
  2. 代价相同时，按被删主键序列选字典序最小的解。
* 可删行不超过 **16** 个，因此枚举全部 `2^n`（最多 65536）个子集即可保证最优。
* 无解时返回结构化证据，并给出「最接近可行」的尝试。

只允许删除，不做插入或更新；本模块只做防御性的可行性判断，不生成任何利用、
入侵或规避载荷。

## 目录结构

```
viewupdater/
  __init__.py     # 公开 API 汇总
  model.py        # 不可变数据模型（冻结 dataclass）
  engine.py       # 见证构建、子集枚举、证据生成（核心算法）
  report.py       # 中文文本报告渲染
tests/
  test_feasible.py        # 正常场景、最小代价、字典序决胜、独立重算交叉核对
  test_infeasible.py      # 四类无解证据、最近尝试、报告渲染
  test_edge_cases.py      # 单表、重复行、复合主键、三表、空表、16 行边界、校验
  test_cross_validation.py# 随机问题 × 独立朴素枚举预言机对照
demo.py                  # 端到端冒烟演示
```

## 公开 API

### 输入模型（`viewupdater.model`，均从 `viewupdater` 顶层导出）

| 类 | 用途 | 关键字段 |
| --- | --- | --- |
| `BaseTable(name, rows, key_columns)` | 一张基表；`rows` 为字典序列，主键组合在表内唯一 | `name`, `rows`, `key_columns` |
| `JoinCondition(left_table, left_column, right_table, right_column)` | 等值连接 `left.left_col == right.right_col` | — |
| `ProjectionColumn(table, column, alias)` | 投影列，结果命名为 `alias` | — |
| `DeletableRow(table, key, cost)` | 允许删除的基表行；`cost` 必须非负 | `qualified_id = (table, *key)` |
| `DeleteRequest(value, eliminate)` | 把投影值 `value`（元组）的重数消去 `eliminate` 份 | — |

### 结果模型

| 类 | 含义 |
| --- | --- |
| `Witness(witness_id, rows, projected_value)` | 一个连接见证，`rows` 为 `表名 -> 行号` |
| `DeletionItem(table, key, cost, witnesses_destroyed)` | 修改清单中的一条删除 |
| `MultiplicityRow(value, old_multiplicity, new_multiplicity, requested_elimination, status)` | 重算对照中的一行 |
| `InfeasibilityEvidence(reason, projected_value, witness_id, detail, forced_changes)` | 单条无解证据 |
| `ClosestAttempt(selected, differences, remaining_deficit, side_effects, total_cost)` | 最接近可行的尝试 |
| `Infeasibility(reason_codes, evidence, closest_attempt)` | 完整无解结论 |
| `DeletePlan(feasible, deletions, total_cost, recomputed, witnesses, infeasibility)` | 预演结果，带 `to_dict()` |

### 函数（`viewupdater.engine`）

* `plan_view_deletion(tables, joins, projections, requests, deletable) -> DeletePlan`
  主入口。
* `build_witnesses(tables, joins, projections) -> tuple[Witness, ...]`
  独立枚举全部连接见证（按表给定顺序逐张生长，逐对校验等值条件）。
* `recompute_view(tables, joins, projections, deleted_rows=None) -> dict[value, int]`
  过滤掉被删行后**完整重新连接**得到视图包，用于与引擎的位掩码增量结果交叉核对。
* `render_plan(plan)` / `render_infeasibility(infeasibility)`（`viewupdater.report`）
  渲染中文文本报告。

### 状态与原因代码

重算行状态：`ok` / `requested` / `over_reduced` / `deficit` / `side_effect` /
`missing`。

无解原因代码：

| 代码 | 含义 |
| --- | --- |
| `uncoverable_witness` | 某请求见证不含任何可删行，永远无法消去 |
| `forced_side_effect` | 消去该见证的每个候选删除都会改变其他结果（波及未请求值，或使请求值过度消去） |
| `request_exceeds_available` | 请求消去量超过该投影值的现有重数 |
| `missing_requested_value` | 请求的投影值在原视图中不存在 |
| `exactness_conflict` | 兜底代码：无单条见证级证据，但任何满足请求的删除都无法保持精确性 |

## 关键语义与设计决策

1. **包语义与并集摧毁**：删除一个基表行会摧毁所有引用它的见证；多个被删行
   共同支撑同一见证时，该见证只消失一次。实现上先把各行的摧毁位掩码取
   **并集**再按见证统计，避免重复计数（这是带专门回归测试锁定的关键点）。
2. **精确性约束**：对每个请求值，被摧毁见证数必须恰好等于请求量；对未请求值，
   被摧毁数必须为 0。欠消去计入 `remaining_deficit`，过度消去与未请求值改变
   计入 `side_effects`。
3. **决胜规则**：可行子集按 `(总代价, 删除行数, 被删限定主键序列)` 排序。
   限定主键为 `(表名, *主键分量)`，可删行先按该全局限定主键排序得到稳定次序，
   因此字典序比较与题面「按被删主键序列选解」一致，且不依赖输入顺序。
4. **最近尝试**：无解时在全部子集中按
   `(剩余欠账, 副作用份数, 代价, 删除行数, 主键序列)` 选最小者，保证给出的
   是真实可执行且最温和的修改。
5. **输入校验**：表数 1–3、表名唯一、连接图连通且不支持自连接、投影别名唯一、
   主键唯一且存在、代价非负、请求为正且同值不重复、可删行 ≤ 16 且真实存在；
   违例抛 `ValueError`。
6. 所有结果对象是冻结 dataclass，可哈希、可相等比较，并提供 `to_dict()`。

## 运行方法

要求 Python 3.11+，仅使用标准库，无需安装任何依赖。

```bash
# 运行全部测试（题目指定命令）
python3 -m unittest discover -s tests -v

# 端到端演示
python3 demo.py
```

## 验证范围（基于实际执行的断言）

共 36 个测试用例，全部通过（`python3 -m unittest discover -s tests -v` 实测）。

* **正常场景（8 项）**：见证计数与重数、最小代价优先、同表/跨表/等规模的
  字典序决胜、零代价、无关行不被顺手删除、冻结与序列化，以及用独立的
  `recompute_view` 完整重算交叉核对删除后的包。
* **无解场景（7 项）**：不可触及见证、强制副作用（三表交错、不同投影值共享
  基表行）、请求值过度消去、请求超过重数、请求值缺失、最近尝试的优化口径、
  报告渲染。
* **边界与交错（13 项）**：单表视图、重复基表行、复合主键、空表、多请求精确
  保持、同一行参与多个不同投影值、不参与见证的可删行、16 行边界（含超限拒绝）、
  共享见证并集计数回归，以及 8 项输入校验。
* **随机交叉验证（2 项）**：固定随机种子生成 60 个随机两表问题（实测覆盖
  40+ 个有效问题，含可行与无解），用**独立的朴素子集枚举预言机**（直接过滤
  基表、重新连接、重新聚合，不共享引擎的位掩码代码）逐值对照可行性、最优删除
  集合与重算包；另有一个凑满 16 个可删行的全量枚举对照。

### 实测发现并修复的问题（留有回归测试）

开发过程中随机交叉验证实际捕获了两个引擎缺陷，均已修复并加入回归断言：

1. 共享见证被多个被删行重复计数 → 改为摧毁掩码并集统计。
2. 请求超过现有重数时欠账被错误归零 → 欠账按请求量与实际可消去量之差统计。

## 未覆盖 / 限制

* 不支持自连接、外连接、非等值连接与投影表达式/聚合；连接条件仅为列等值。
* 投影值需可哈希（普通标量与元组均可）。
* 复杂度为见证枚举的乘积级增长配合 `O(2^n)` 子集枚举，按题面限制
  `n ≤ 16`、小表输入设计，不面向大规模数据。
