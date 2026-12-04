# benchmark_compare：带共享基线/温漂与误差区间的基准比较库

容量团队在多台机器、多个轮次上轮流测量两个版本。直接平均耗时会被
**机型差异**（每台机器有自己的基线）和**轮次温漂**（每轮有自己的偏移）
带偏。本库不做平均，而是把测量描述成整数约束，求与所有观测**相容**的
版本差范围，并规划下一次补测。

## 1. 数学模型

所有量均为整数：

| 符号 | 含义 | 范围（输入给定） |
| --- | --- | --- |
| `b_m` | 机器 `m` 的基线耗时，同机各次测量共享 | `[baseline_min, baseline_max]` |
| `o_r` | 轮次 `r` 的偏移（温漂），同轮各次测量共享 | `[offset_min, offset_max]` |
| `d` | 实验版本相对基线版本的版本差 | `[diff_min, diff_max]` |

一次观测（机器 `m`、轮次 `r`、版本 `v`）的真实耗时为

```
t = b_m - o_r + (d 若 v 为实验版本 else 0)
```

观测值 `y` 带明确的（可非对称）误差区间：

```
y - err_low <= t <= y + err_high
```

`err_low = err_high = 0` 即精确观测。只测一个版本的机器同样可以参与，
它提供基线/偏移约束；若整体设计无法把版本差夹到单点，库会如实返回范围，
不会编造一个点估计。

### 求解方法

每条观测与每个变量域都能写成差分约束 `x_v - x_u <= c0 + k*d`，对应
有向边 `u -> v`、参数权 `c0 + k*d`。差分约束系统可行当且仅当约束图没有
负环（Bellman–Ford 判定）。约束矩阵全幺模，整数输入下得到的界都是整数，
整数可行性与松弛问题一致。

固定 `d` 时用 Bellman–Ford 判负环；沿负环对 `d` 的系数和可以定向收紧
`d` 的可行边界，再二分求出可行 `d` 的最小/最大值。可行集合必然是一个
连续整数区间。两端点各构造一整套满足全部约束的整数配置（witness）。

补测规划：对每个允许的候选测量，先用最短路求出其真实耗时在当前可行
配置上的最小值/最大值，枚举全部**合法观测结果**（与某套相容配置一致且
落在误差区间内的整数），对每个结果计算补测后的版本差区间，取其中最宽者
作为该候选的最坏剩余区间；选择最坏区间最窄的候选，平手时取候选列表中的
第一个。

## 2. 公开 API

包名 `benchmark_compare`，仅使用 Python 3.11 标准库，无第三方依赖。

### `BenchmarkModel(machine_ids, round_ids, baseline_min, baseline_max, offset_min, offset_max, diff_min, diff_max, treatment_label="B", baseline_label="A")`

声明机器、轮次标识与三类整数范围。

- `model.analyze(observations) -> AnalysisResult`
  - `AnalysisResult.diff_min / diff_max`：相容版本差整数区间。
  - `AnalysisResult.identifiable`：区间是否退化为单点。
  - `AnalysisResult.width / span`：区间整数个数 / 上下界之差。
  - `AnalysisResult.low_witness / high_witness`：`Witness`，含
    `diff`、`baselines`、`offsets` 与 `timing(machine, round, treatment)`。
  - 无任何相容配置时抛 `InfeasibleObservationsError`。
- `model.plan_next(observations, candidates) -> PlanningResult`
  - `PlanningResult.chosen`：最坏剩余区间最短的 `Candidate`（无候选为 `None`）。
  - `PlanningResult.evaluations`：每个候选的 `PlanningEvaluation`，含
    `legal_values`、每个结果对应的新区间、`worst_remaining_width`、
    `best_remaining_width`。
  - `PlanningResult.current_width`：补测前区间宽度。

### 数据类

- `Observation(machine_id, round_id, value, err_low=0, err_high=0, treatment=True)`
  - 属性 `low = value - err_low`、`high = value + err_high`。
- `Candidate(machine_id, round_id, treatment=True, err_low=0, err_high=0)`
  - 允许补测的一次测量（机器/轮次/版本/补测误差区间）。
- `Witness(diff, baselines, offsets)`：一整套可行整数配置。

另有函数式入口 `analyze(model, observations)` 与
`plan_next(model, observations, candidates)`。

## 3. 运行方法

```bash
# 运行全部单元测试（题目指定方式）
python3 -m unittest discover -s tests -v

# 若以隔离模式运行，需要把仓库根目录作为顶层目录
python3 -I -m unittest discover -s tests -t . -v

# 端到端示例
python3 -I examples/usage_demo.py
```

示例输出（本机实测）：

```
相容版本差区间: [8, 10]，可唯一识别: False
下端点配置 d=8: {'m1': 90, 'm2': 85, 'r1': 0, 'r2': 0}
上端点配置 d=10: {'m2': 85, 'r1': 2, 'r2': 0, 'm1': 92}

补测选择: Candidate(machine_id='m1', round_id='r1', treatment=True, err_low=0, err_high=0)
  候选 ...: 合法结果数=3, 最坏剩余宽度=1, 最好剩余宽度=1
```

## 4. 验证范围

全部断言基于本地合成数据，无联网、无外部依赖。测试共 37 个，分布：

- `tests/test_analysis.py`（6 个）：手算场景——同轮精确观测把 `d` 钉成
  单点、对称/非对称误差区间给出范围、两机两轮交错测量、观测与声明域
  相交截断、矛盾观测抛 `InfeasibleObservationsError`。
- `tests/test_planning.py`（8 个）：合法结果枚举、最坏/最好宽度、
  极小化最坏区间的候选选择、平手顺序、误差越大最坏区间越宽、空候选、
  规划不污染后续分析、基线版本候选可用。
- `tests/test_single_version.py`（5 个）：单版本机器参与、组件断连时
  如实返回范围、全单版本设计、桥接补测 vs 组件内补测、单版本矛盾检测。
- `tests/test_randomized.py`（4 个）：120 组随机小域实例与**完全枚举**
  逐项对账（区间端点、witness 合法性、可行 `d` 连续）；规划的每个合法
  结果补测后区间与全枚举对账；真实耗时极值与全枚举对账。
- `tests/test_numeric.py`（4 个）：纯整数除法的 1000 组随机核对、
  超大整数精度、负系数负环分支、宽 `d` 域（±10000）下搜索收敛与逐 `d`
  可行性对账。
- `tests/test_validation.py`（10 个）：整数校验、负误差拒绝、非法范围、
  空/重复标识、未知机器轮次、零宽域、无观测、负版本差。

### 已知边界与取舍

- 规划对每个候选枚举其全部合法整数观测结果，再对每个结果做参数搜索，
  面向题面的合成数据规模；超大 `d` 域或大量候选时耗时随合法结果数线性
  增长。
- 可行集合按整数区间处理；测试已用完全枚举验证该性质在随机实例上成立，
  理论上由差分约束系统对单个标量参数 `d` 的凸性保证。
- 库只实现题面规定的相容推断与防御性输入校验，不含任何利用/攻击类逻辑。
