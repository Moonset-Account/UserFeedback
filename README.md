# 证据定位模块（evidence_locator）

在多轨录音中定位两声设备提示音是否可能来自同一个登记位置，并给出可复核的通道解释。

实现语言：Python 3.11.6，仅标准库，无第三方依赖。

## 物理模型与题面约束的对应

| 题面要求 | 实现方式 |
| --- | --- |
| 平面上的候选位置 | `Position(name, x=None, y=None, region=None)`；`x`/`y` 仅作展示元数据，求解只用题目直接给定的传播时长 |
| 同步拾音器 | `Sensor`；各通道共享同一时间基准 |
| 每次脉冲的整数到达时间窗 | `Pulse.windows[sensor] = (earliest, latest)`，两端**闭区间** |
| 各位置到各拾音器的直达与一次反射时长 | `durations[position][path][sensor]`，`path` 取 `direct` / `reflection` |
| 每个脉冲允许漏录一支通道 | 每个 `Pulse` 最多一个通道缺失，可显式声明 `missing_sensor`，也可由“恰好缺一个窗口”自动推断 |
| 同一次脉冲所有通道共享一个发声时刻 | 每个脉冲有唯一的整数 `emission`，所有已录通道都必须由其到达 |
| 同一拾音器的固定采集偏移在两声之间相同 | 每个 `Sensor` 只有一个整数偏移 `offset`，两支脉冲共用；偏移可已知（`offset_lo == offset_hi`）或限定在闭区间内，默认**不设界**（只强制“两声相同”这一约束） |
| 给出所有可证实的候选位置对及一组通道解释 | `Analysis.pairs` 覆盖所有有序位置对，可行对附带可复核的 `Explanation` |
| 判定必然 / 可能 / 已排除 / 记录自相矛盾 | `Analysis.status`，取值见下 |
| 单听任一脉冲都能定位到同一区、联合后却排除同源 | `Analysis.status == "eliminated"` 且 `Analysis.only_when_joint == True` |

### 一次记录的判定语义

设两支脉冲分别为 A、B，位置对 `(pos_A, pos_B)` 称为**可行**当且仅当存在一组整数
`(e_A, e_B, {offset_k})`，满足每个已录通道
`lo ≤ e + duration[pos][path][k] + offset_k ≤ hi`，且每个 `offset_k` 两脉冲共用、
落在该拾音器声明区间内。

| `status` | 含义 |
| --- | --- |
| `contradictory` | 不存在任何可行位置对。若某支脉冲本身就无任何位置可解释，`reason` 会指出是哪支脉冲（记录在该脉冲处已自相矛盾）；否则是两脉冲各自可解释、但联合无解 |
| `certain` | 存在可行对，且**所有**可行对都满足 `pos_A == pos_B`（必然同源） |
| `eliminated` | 不存在 `pos_A == pos_B` 的可行对，但存在跨位置可行对（同源已排除） |
| `possible` | 既存在同位置可行对，也存在跨位置可行对（可能同源，不能排除） |

`same_origin_positions` 给出所有仍可作为共同来源的位置；`only_when_joint`
标志“单脉冲分别定位到共同区域、联合后排除同源”这一情形。

## 公共 API

```python
import evidence_locator as el

problem  = el.build_problem(sensors, positions, durations, pulses)  # 校验 + 规范化
analysis = el.analyse(problem)                                       # 完整判定
analysis = el.solve(sensors, positions, durations, pulses)           # 上面两步合一
el.verify_explanation(problem, analysis.possible_pairs[0].explanation)  # 独立复核证人
```

### 输入形态

`sensors` 每项可为：

```python
("S1",)                      # 偏移未知、无界（默认）
("S1", 2)                    # 偏移已知为 2
("S1", 0, 3)                 # 偏移在闭区间 [0, 3]
{"name": "S1", "offset": 2}                 # 已知
{"name": "S1", "offset_lo": 0, "offset_hi": 3}  # 区间
el.Sensor("S1", 0, 3)
```

`positions` 每项可为 `"P1"`、`el.Position("P1", region="R")`、
`("P1", x, y)`、`("P1", x, y, "R")` 或 `{"name": "P1", "region": "R"}`。

`durations[position]` 有两种写法：

```python
{"S1": 10, "S2": 20}                          # 单一路径，视为 direct
{"direct": {"S1": 10, "S2": 20},
 "reflection": {"S1": 15, "S2": 25}}          # 直达 + 一次反射
```

`pulses` 恰好两项（两支脉冲），每项为：

```python
{"windows": {"S1": (10, 12), "S2": (20, 22)},
 "missing_sensor": "S3",      # 可选；漏录通道
 "label": "第一声"}            # 可选
```

### 输出

`Analysis` 字段：

- `status`、`reason`：判定与自然语言理由；
- `same_origin_positions`：仍可共同来源的候选位置（有序位置对取 `pos_A == pos_B`）；
- `pairs`：全部有序位置对 `PairVerdict(position_a, position_b, feasible, same_origin, explanation)`；
- `possible_pairs`：其中可行对的子集；
- `alone_positions` / `alone_explanations`：仅用单支脉冲时的定位结果（`"A"`/`"B"`）；
- `common_regions`：两支脉冲单独定位结果所在区域的交集（需给 `Position.region`）；
- `only_when_joint`：是否为“单听各自落在同一区、联合排除同源”的情形；
- `as_dict()`：可直接 `json.dumps` 的字典。

`Explanation` 字段（每个可行位置对至少给出一组）：

- `positions`：`{"A": 位置, "B": 位置}`；
- `emission`：`{"A": 发声时刻, "B": 发声时刻}`；
- `offsets`：`{拾音器: 该拾音器唯一偏移}`，一支拾音器只有一个值，天然满足“两声偏移相同”；
- `paths`：`{"A": {拾音器: "direct"|"reflection"}, "B": {...}}`；
- `missing`：`{"A": 漏录通道或 None, "B": ...}`。

`el.verify_explanation(problem, explanation)` 从原始时长、偏移与发声时刻**重算每一条到达**，
任何越窗、越界偏移、错误路径、漏录声明不符都会抛 `ValueError`。所有由求解器返回的证人
在返回前都已通过这一复核。

## 求解方法

对固定位置对与固定“每个通道走哪条路径”的选择，未知量只有 `x = e_A`、`y = e_B` 与各偏移。
消去偏移后，每个拾音器给出一个 `(x, y)` 上的轴对齐盒约束，外加对差值 `d = x - y` 的条带约束；
盒与条带对交运算封闭。于是可行性判断是常数时间的整数运算（三个投影两两相交即整体相交，
一维区间具有 Helly 数 2），证人沿同一区域逐维取点回代得到，偏移取区间内最接近 0 的可行整数。
路径选择按拾音器、按脉冲回溯搜索，带区域剪枝。全程只用整数运算，无浮点。

## 运行方法

```bash
# 测试
python3 -m unittest discover -s tests -v

# 演示（“联合排除同源”场景）
python3 -m evidence_locator.demo
```

## 验证范围

- **`tests/test_model.py`（32 项）**：输入校验与规范化——传感器偏移三种写法、区间边界、
  重复名、非法时长（负值 / 浮点 / 布尔）、位置缺失、脉冲数量必须为 2、漏录通道的显式声明与
  自动推断、漏录超一支被拒、反转窗口被拒、未知传感器被拒。
- **`tests/test_solver.py`（20 项）**：正常同源（`certain`/`possible`，证人可复核）、
  单点必同源、共享未知偏移、`contradictory`（含“某支脉冲本身无解”与“联合无解”两种理由）、
  `eliminated`、漏录通道仍可定位、直达/反射混用、仅反射才能解释、窗口宽度吸收偏移松弛、
  越窗拒绝，以及**“两支脉冲单独定位分别落在同一区域、甚至共享同一候选位置，联合却排除同源”**
  的核心场景（`OnlyWhenJointTests`，含“朴素的逐脉冲判定本会接受、共享偏移把它排除”的直接对照）。
- **`tests/test_differential.py`（3 项）**：与一份**独立编写**的穷举实现
  （`tests/reference.py`，枚举全部偏移元组 × 全部路径分配 × 发射时刻交集）做随机差分，
  覆盖 250 个随机记录、500+ 个有序位置对的可行性、单脉冲可解释性与最终 `status`
  的一致性；每个可行证人再用 `verify_explanation` 复核。随机种子固定，可复现。

以上共 55 项测试全部通过（32 + 20 + 3）。

### 未覆盖 / 已知边界

- 求解器不推断平面几何：`Position.x/y` 只是展示信息，传播时长必须由题目直接给出。
- 偏移无界（默认）时，单支脉冲几乎总能在任意位置被解释，因此“单脉冲定位”只有在偏移有界时才有区分力；
  这是模型本身的结论，README 与测试均按此表述。
- 差分对照只在**有限**偏移区间上进行（穷举需要有限枚举）；无界情形由区域法处理，未用穷举对照。
- 路径数目不限于两条，额外路径名会照常参与搜索；题面要求的两条（`direct`/`reflection`）是主路径。
- 证人只给“一组”解释，不是全部解释；判定只需存在性。

## 目录结构

```
evidence_locator/
  __init__.py    公共 API 与重导出
  model.py       数据模型、输入校验与规范化
  solver.py      整数区域法求解、解释对象与独立复核
  demo.py        命令行演示
tests/
  test_model.py        输入校验
  test_solver.py       场景与判定
  test_differential.py 与独立穷举的随机差分
  reference.py         仅测试用的独立穷举参考实现
```
