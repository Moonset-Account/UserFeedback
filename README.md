# 分片梯度更新协调器

训练服务把同一步的若干任务梯度分散在不同参数分片上，部分坐标因冻结必须
保持零。本包实现一个**更新协调器**：在未冻结坐标上求离基准更新最近的
向量（欧氏投影），同时满足

* 每个任务给出的线性进展下界 `w · u >= lower`；
* 逐坐标幅度上限 `-cap <= u_i <= cap`；
* 冻结坐标恒为零。

分片可以**乱序抵达**，只有同一步号、同一任务版本的分片全部到齐后才做
**一次联合求解**；约束联合不可行时**冻结整一步**（输出全零向量），不会
出现部分分片先更新。所有数值使用标准库 `fractions.Fraction` 做**精确
有理数运算**，无第三方依赖、无浮点判定。

## 目录结构

```
coordinator/
  __init__.py      包入口与公共 API 导出
  geometry.py      有理向量投影（活动集枚举 + Gauss-Jordan 精确求解）
  coordinator.py   分片接收/组装、冻结语义、原子提交
tests/
  test_geometry.py     投影器单测 + 独立仿射投影参考实现交叉验证
  test_coordinator.py  协调器单测（乱序、冻结、上限、不可行、重点交错场景）
```

## 求解的数学问题

设基准更新为 `z`，冻结坐标被整体剔除后，在自由坐标上求解

```
minimize  ||x - z||^2
s.t.      A x >= b
```

任务进展下界与逐坐标幅度上限都被统一写成半空间 `a · x >= b`。

`geometry.project_halfspaces` 采用**活动集枚举法**：严格凸二次规划的
最优解必有 KKT 表示，因此枚举约束的所有子集作为活动集，解 KKT 线性
系统

```
[ I  -A_W^T ] [x]     [z]
[ A_W    0  ] [λ]  =  [b_W]
```

要求活动法向量线性无关、乘子 `λ >= 0`、且 `x` 满足全部半空间，在所有
可行 KKT 点中取距离最小者；枚举不到任何可行 KKT 点即精确判定可行域
为空。该方法无迭代、无循环、无浮点，复杂度随约束数组合增长，契合题面
“小型有理数向量”的约定。

## 公开 API

### `coordinator.geometry`

| 名称 | 说明 |
| --- | --- |
| `to_rational(value)` | int / Fraction / `"p/q"` 字符串转 `Fraction` |
| `dot(u, v)` | 精确有理数内积 |
| `project_halfspaces(base, weights, bounds)` | 投影到 `{x | A x >= b}`，返回 `List[Fraction]`；不可行抛 `InfeasibleConstraints` |
| `squared_projection_distance(...)` | 投影距离的**平方**，精确 `Fraction` |
| `projection_distance(...)` | 欧氏距离；开方后为 `float`，精确需求请用平方版本 |
| `is_feasible(weights, bounds, dim)` | 可行性精确判定 |
| `InfeasibleConstraints` | 不可行异常（`ValueError` 子类） |

### `coordinator.coordinator`

* `ProgressConstraint(task_id, weight, lower, task_version)`：单个任务的
  线性进展下界，`weight` 只给本分片覆盖坐标上的分量。
* `Shard(step_id, task_version, indices, base_update, frozen, coord_caps,
  constraints=())`：一个参数分片；构造期即做自洽校验。
  `coord_caps` 元素为非负有理数或 `None`（无上限）。
* `UpdateCoordinator(dimension)`：
  * `receive(shard)`：接收分片，校验步号/版本/坐标覆盖，不产生部分更新；
  * `is_complete()` / `pending_coordinates`：查询集齐状态；
  * `complete_step()`：集齐后原子求解，返回 `StepResult`。
* `solve_step(shards, dimension)`：一次性喂入全部分片的便捷函数。
* `StepResult` 字段：`step_id`、`task_version`、`feasible`、
  `step_vector`（`List[Fraction]`，冻结时全零）、
  `projection_distance_squared`、`active_constraints`（取等约束标签）、
  `shard_count`；属性 `frozen_step` 等价于 `not feasible`。

## 运行方法

需要 Python 3.11+，仅使用标准库，无需安装依赖。在工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

全部测试只使用本地合成的小型有理数输入，不接触任何真实账户、设备或
外部系统，也不包含任何攻击/利用/绕过内容。

`tests/test_geometry.py`：

* 有理数转换与线性代数（Gauss-Jordan、张成系数、奇异系统）；
* 无约束、已可行、单半空间、两半空间联合解、盒式上下限等精确期望值；
* 平行反向约束、三路矛盾约束的不可行精确判定；
* **独立参考实现交叉验证**：参考求解器用 Gram 法方程走仿射投影路线，
  与生产代码的 KKT 块消元在数学实现上相互独立；对 80 个固定随机种子
  生成的实例（含可行与不可行两类）和 25 个盒式实例逐点比对；
* 一个满维活动集 + 相关被违反约束的**退化回归实例**。

`tests/test_coordinator.py`：

* **题面重点交错场景**：两个任务各自单独投影都可行，但顺次投影会破坏
  第一个要求；协调器必须做联合投影而不是顺次投影，并断言联合解与顺次
  投影结果不同；
* 分片乱序抵达、未集齐不能产出、任务权重跨分片拼装；
* 冻结坐标恒为零、其基准分量与任务权重分量被剔除、全冻结输出零向量；
* 逐坐标幅度上限裁剪、零上限固定坐标；
* 任务矛盾 / 上限与进展矛盾时整步冻结、零向量、无部分提交；
* 步号冲突、版本冲突、坐标重复/越界、长度不符、负上限、下界不一致等
  校验路径。

## 设计取舍与实测记录

* 最初实现过 Wolfe 对偶活动集迭代法，但在一个退化（满维活动集）合成
  实例上观测到活动集循环。为保证有限终止与结果可证，改用活动集枚举法；
  该退化实例已固化为回归测试并由独立参考实现复核。
* 距离对外以**平方**形式给出精确 `Fraction`；欧氏距离因开方退化为
  `float`，仅在不需要精确比较时使用。
