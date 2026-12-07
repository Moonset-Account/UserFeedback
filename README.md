# seal_ruler —— 弯曲标尺封签开口长度判断库

同一张照片上的标尺沿封签边缘弯曲，刻度的像素坐标不能按固定比例换算成真实长度。
本库根据**有序刻度的像素坐标、刻度（或格）真实长度区间、相邻格伸缩比变化上限**，
用**分段线性插值 + 联合区间极值**推导两处封口之间距离的最短/最长可行值，
并对照许可开口给出四种判定：

| 状态 | 中文含义 | 触发条件（`G` 为许可开口，`[d_min,d_max]` 为可行距离区间） |
|---|---|---|
| `EXCEEDS` | 必然超过许可开口 | `d_min > G`（最短的可行距离都超过） |
| `POSSIBLE_EXCEED` | 可能超过许可开口 | `d_min <= G < d_max`（区间跨过阈值） |
| `WITHIN_LIMIT` | 必然不超过许可开口 | `d_max <= G`（最长的可行距离也不超过） |
| `INCOMPATIBLE` | 无法与标定尺相容 | 区间与伸缩比上限不存在任何可行的分段线性标定 |

题面要求区分的三类（必然超过 / 可能超过 / 无法相容）全部包含，
另加第四类“必然不超过”作为安全结论。“超过”按严格大于处理，等号合规。

- 语言：Python 3.11.6（开发与实测版本），**库本体与必跑测试只使用标准库**，无需安装任何依赖。
- 仅使用本地合成数据与离线功能测试；不读取凭据、不联网、不接触真实账户/设备/外部系统。

---

## 1. 数学模型

### 1.1 一维沿边坐标

所有坐标都是**沿封签边缘的一维像素弧长坐标**，不是图像 `x/y`。若刻度是从照片上
按二维像素点标注的，先用 `arc_length_coordinates(points)` 把有序 2-D 折线点换算为
累计弦长（弯曲被吸收进这组坐标）：

```python
from seal_ruler import arc_length_coordinates

pixels = arc_length_coordinates([(0, 0), (40, 0), (40, 36), (72, 36), (72, 8)])
# [0.0, 40.0, 76.0, 108.0, 136.0]
```

设刻度 `k = 0..n` 的像素坐标为 `p_0 < p_1 < ... < p_n`，共 `n` 个格，
格宽 `w_i = p_{i+1} - p_i > 0`。端点像素坐标必须落在 `[p_0, p_n]` 内
（库不做标定跨度之外的外推）。

### 1.2 两种等价的区间录入

1. **刻度结点真实长度区间**（对题面“刻度真实长度区间”的直接建模）：
   每个刻度的真实读数/坐标 `T_k ∈ [a_k, b_k]`。格 `i` 的伸缩比
   `r_i = (T_{i+1} - T_i) / w_i`（真实长度/像素）。
2. **每格真实长度区间**：每个相邻刻度间的格长 `L_i ∈ [A_i, B_i]`，
   于是 `r_i ∈ [u_i, v_i] = [A_i/w_i, B_i/w_i]` 是独立盒区间。

### 1.3 相邻格伸缩比变化上限

- 绝对模式 `change_mode="absolute"`，参数 `κ`：
  `|r_{i+1} - r_i| <= κ`（单位：真实长度/像素）。
- 相对模式 `change_mode="relative"`，参数 `η`：
  `r_{i+1} <= (1+η) r_i` 且 `r_i <= (1+η) r_{i+1}`
  （即相邻比的双向乘性变化不超过 `1+η` 倍）。
- `ratio_change_limit=None` 表示不施加相邻耦合。

此外要求标定映射单调（`T_{i+1} >= T_i`，即格长为正）。

### 1.4 分段线性插值与间隙

端点 `x` 落在格 `k` 内的分数位置 `s = (x-p_k)/w_k ∈ [0,1]`，其插值权重为
`w_k(x) = 1-s`、`w_{k+1}(x) = s`，映射 `f(x) = Σ w_j(x) T_j`。

对有序端点 `x1 <= x2`，把沿途经过的每一格的穿行比例记为 `g_i ∈ [0,1]`：

- 两端在**同一格** `c`：`g_c = (x2-x1)/w_c`，其余为 0；
- 跨格：起始格 `g_{c0}=1-s0`，中间整格 `g_i=1`，结束格 `g_{c1}=s1`。

则两处封口的真实距离恒为线性式

```
D = f(x2) - f(x1) = Σ_i g_i L_i = Σ_k α_k T_k
```

其中 `α = w(x2) - w(x1)`。**最短/最长距离就是在全部可行标定上求该线性式的
最小值/最大值**——共享刻度变量必须在所有格之间保持一致，不能把两端的区间
端点各自独立相减。

### 1.5 精确极值算法

- **格长模型（O(n) 闭包传播）**：可行 `r` 是“盒 + 链上相邻约束”的多面体。
  绝对上限下，逐点最小/最大可行比向量是两个一维距离变换（各两次扫描）：

  ```
  m_i = max_j (u_j - κ·|i-j|)
  M_i = min_j (v_j + κ·|i-j|)
  ```

  相对上限在对数/乘性意义下同构：`m_i = max_j u_j / q^|i-j|`、
  `M_i = min_j v_j · q^|i-j|`，`q = 1+η`。

  `m`（或 `M`）本身满足链约束且是逐点最小（大）可行向量；可行性当且仅当
  `m_i <= v_i` 且 `M_i >= u_i`。由于目标系数 `g_i w_i >= 0`，

  ```
  d_min = Σ_i g_i w_i m_i
  d_max = Σ_i g_i w_i M_i
  ```

  即全局精确界值，且 `d_min/d_max` 分别由两个真实可行的标定达到。
  同一格端点只需该格系数 `λ`，但该格的 `[m_i,M_i]` 仍受全图链条传播约束
  （体现“全图复用一套刻度参数”）。

- **刻度结点模型（纯标准库两阶段单纯形 LP）**：变量为 `T_0..T_n`，
  约束为区间盒、单调性与 cap 的线性行；对 `α·T` 分别求 min 与 `-α·T` 的 min。
  构造标定对象时先用零目标做可行性检查；约束矛盾时抛
  `IncompatibleCalibration`，而一次性 API `evaluate_opening` 会把它转成
  `INCOMPATIBLE` 判定。

> 反例（说明为何不能朴素区间相减）：`p=[0,10,20]`，
> `T0∈[0,0]、T1∈[9,11]、T2∈[19,21]`，端点取 `9` 与 `11`
> （分处相邻两格、共享刻度 1，且关于该刻度对称）。
> 正确联合界值为 **[1.9, 2.1]**（共享结点 `T1` 的系数恰好抵消，`D=0.1·T2`）；
> 朴素地用两端插值区间相减会得到不可联合达到的 `[0.1, 3.9]`。
> 该例在 `tests/test_tick_model.py::TestInterleavingAdjacentCells` 中断言。

---

## 2. 给出两端界值的标定方案（推荐作业流程）

1. **建立沿边像素坐标**：在照片上沿封签边缘依次标注每个刻度的二维像素点，
   用 `arc_length_coordinates` 得到严格递增的 `p_i`；两个封口位置同样换算为
   沿边弧长坐标 `x1, x2`（顺序任意，库内部排序）。
2. **录入刻度真实长度区间**：来自校准证书或多次独立测量，给出每个刻度真实
   读数的包含区间 `[lo_i, hi_i]`（`from_tick_intervals` / `from_tick_records`）；
   若校准资料直接给出每个格的真实长度区间，则用 `from_cell_lengths`。
3. **确定伸缩比变化上限** `κ`（绝对）或 `η`（相对）：
   - 可由标尺/软尺的弯曲伸缩平滑性规格给定；
   - 也可用名义真实值估算下限：`cal.suggest_absolute_cap(nominal_true)`
     返回名义链上最大的相邻比变化 `max|r_{i+1}-r_i|`，取值应不小于它并留工程裕量。
4. **构建唯一的全局标定** `cal = RulerCalibration...`：该对象在整张照片的
   所有封口对之间复用。若抛出 `IncompatibleCalibration`，说明区间与 cap
   无法同时成立（例如 cap 比区间强制的比跳变更小），此时任何封口对都只能
   判定为“无法与标定尺相容”，应重新标定、放宽区间或修正 cap。
   `cal.report()` 给出每格像素宽、伸缩比包络、格长包络与诊断。
5. **求两端界值与间距**：
   - `cal.distance_bounds(x1, x2)` → 两封口间距的 `[d_min, d_max]`（核心结果）；
   - `cal.endpoint_offset_bounds(x)` → 单端点相对首刻度的真实偏移界值；
   - 刻度模型下 `cal.endpoint_coordinate_bounds(x)` → 单端点绝对真实坐标界值；
   - `cal.ratio_bounds()` → 每格可行伸缩比包络。
6. **对照许可开口 `G` 分类**：用 `judge_gap(cal, x1, x2, G)` 或
   `evaluate_opening(...)` 得到 `Judgment`（含状态、中文标签、界值、裕量、
   理由与可序列化字典）。默认相对数值容差 `tolerance=1e-12`
   （乘以 `max(1,|G|,|d_min|,|d_max|)`）；需要严格逐值比较时传 `tolerance=0.0`。

---

## 3. 公开 API

```python
from seal_ruler import (
    RulerCalibration, Bounds, CalibrationReport,
    Judgment, Status, judge_gap, evaluate_opening, classify_bounds,
    arc_length_coordinates, order_endpoints,
    chain_ratio_envelopes, solve_lp_min, tick_constraint_matrices,
    CalibrationError, InvalidCalibrationData,
    IncompatibleCalibration, EndpointOutOfRange,
)
```

### 3.1 构建标定

```python
# 方式 A：刻度结点真实坐标区间（题面直译）
cal = RulerCalibration.from_tick_intervals(
    pixels=[0.0, 50.0, 98.0, 144.0, 188.0, 230.0, 270.0],
    tick_intervals=[(0, 0.2), (9.8, 10.2), (19.8, 20.2), (29.8, 30.2),
                    (39.8, 40.2), (49.8, 50.2), (59.8, 60.2)],
    ratio_change_limit=0.02,          # 或 change_mode="relative" + eta
    change_mode="absolute",
    name="photo-2026-12-08",
)

# 方式 B：行记录 [pixel, true_low, true_high]
cal = RulerCalibration.from_tick_records(
    [[0, 0, 0.2], [50, 9.8, 10.2], ...],
    ratio_change_limit=0.02,
)

# 方式 C：每格真实长度区间
cal = RulerCalibration.from_cell_lengths(
    pixels=[0.0, 10.0, 20.0],
    cell_intervals=[(9.0, 11.0), (19.0, 21.0)],
    ratio_change_limit=None,           # 无相邻耦合
)
```

### 3.2 求界值与判定

```python
b = cal.distance_bounds(0.0, 270.0)   # Bounds(lower=59.6, upper=60.2)
b.lower; b.upper; b.width; b.contains(60.0)

judgment = judge_gap(cal, 0.0, 270.0, permitted_opening=60.0)
judgment.status          # Status.POSSIBLE_EXCEED
judgment.status.chinese_label          # "可能超过许可开口"
judgment.minimum_margin  # d_min - G
judgment.maximum_margin  # d_max - G
judgment.to_dict()       # 可 json.dumps

# 一次性 API：标定不可行时直接返回 INCOMPATIBLE，而不是抛出
j = evaluate_opening(
    endpoints=(0.0, 270.0),
    permitted_opening=60.0,
    tick_records=[[0, 0, 0.2], [50, 9.8, 10.2], ...],
    ratio_change_limit=0.02,
)
```

异常：`InvalidCalibrationData`（数据畸形）、`IncompatibleCalibration`
（约束无可行标定，带 `diagnostics`）、`EndpointOutOfRange`
（端点超出标定像素跨度，带 `span`），均继承 `CalibrationError(ValueError)`。

### 3.3 命令行

```bash
# 内置合成数据演示：一次输出 within / possible / exceeds / incompatible 四种结果
python3 -m seal_ruler demo

# 评估 JSON 规格（schema 见 examples/spec_example.json）
python3 -m seal_ruler evaluate --spec examples/spec_example.json
python3 -m seal_ruler evaluate --json-string '{"ticks":[[0,0,0],[10,9,11]],"endpoints":[0,10],"permitted_opening":15}'
```

JSON 规格支持三种数据录入之一：`ticks: [[px, true_low, true_high], ...]`；
或 `pixels` + `tick_intervals: [[lo,hi],...]`；或 `pixels` +
`cell_intervals: [[lo,hi],...]`。公共字段：`endpoints: [x1,x2]`、
`permitted_opening`、`ratio_change_limit`（可空）、`change_mode`
（`absolute`/`relative`）、`tolerance`、`name`。
成功输出判定 JSON（退出码 0）；规格/数据错误输出
`{"status":"error","error":...}` 并以退出码 2 结束。

---

## 4. 运行测试

```bash
python3 -m unittest discover -s tests -v
```

测试文件：

| 文件 | 覆盖内容 |
|---|---|
| `tests/test_geometry.py` | 2-D 折线弧长换算、端点排序、非法输入 |
| `tests/test_chain.py` | O(n) 链闭包的手算值、绝对/相对传播、`κ=0`、不可行检测、300 组随机不变量 |
| `tests/test_calibration_cells.py` | 格长模型：同格、跨格、刻度边界、顺序无关、越界、cap 全局收紧、相对模式、校验与异常 |
| `tests/test_tick_model.py` | 刻度结点 LP：精确映射、单格区间、相邻格共享结点交错反例、cap 收紧同格界值、不可行、ratio 包络、cap 建议 |
| `tests/test_judge.py` | 四类判定、等号边界、容差、中文标签、JSON 序列化、一次性 API |
| `tests/test_scenarios.py` | 弯曲边缘 2-D 弧长 → 同一标定服务多对封口的端到端合成场景，含独立直接区间求和参照与全部判定 |
| `tests/test_cli.py` | `demo`、`evaluate --spec/--json-string`、错误路径 |
| `tests/test_crosscheck_scipy.py` | 可选：SciPy HiGHS 独立对拍（无 scipy 时自动 skip） |

### 实测验证记录（本工作区，2026-12-08，Python 3.11.6 / macOS Darwin）

- 题面指定命令 `python3 -m unittest discover -s tests -v`：
  **Ran 79 tests … OK**，79 个用例全部通过（完整日志：
  `verification/unittest_verbose.log`）。其中 3 个 SciPy 对拍用例在本机
  实际执行并通过（环境有 scipy 1.13.1 / numpy 1.26.3；库本身不导入它们）。
- 开发期还用独立的 SciPy `linprog(method="highs")` 参照做过约 1200 组
  种子随机对拍，覆盖通用 LP、库的真实刻度约束矩阵（min/max 与可行性）、
  186 个端到端刻度标定查询、500 组链闭包、145 个端到端格长标定查询，
  目标值与可行性结论全部一致（日志：`verification/crosscheck_random.log`；
  该临时脚本已删除，其持久化对拍已包含在 `tests/test_crosscheck_scipy.py`）。
- 关键手算断言（非随机）：同格 `[5.4,6.6]`、cap 全局收紧同格 `[64,80]`、
  交错抵消 `[1.9,2.1]`、非对称交错 `[5.4,6.6]`、cap 收紧刻度同格 `[5.7,6.3]`、
  长链距离变换锥 `[5..9]`/`[15,14,13,12,11]` 等，均在测试中逐条断言。

### 验证范围与限制（如实说明）

- 全部输入为**本地合成数据**；验证的是数学模型、算法实现与判定逻辑，
  不包含真实照片的刻度检测/OCR/透视矫正——像素坐标假定已由外部标注或测量给出。
- 未进行联网、凭据读取、真实账户/设备访问，也未生成或运行任何攻击/利用代码；
  本库只实现题面规定的防御性长度判断。
- 端点超出标定刻度跨度时不做外推，直接抛 `EndpointOutOfRange`；
  若业务上希望把“超跨度”也归入“无法与标定尺相容”，可在调用层捕获该异常后
  构造 `Status.INCOMPATIBLE` 的 `Judgment`（`evaluate_opening` 目前只把
  标定不可行映射为该状态）。
- LP 与分类使用浮点；闭包引擎为精确的 max/min 扫描，LP 引擎为纯 Python
  两阶段单纯形，随机对拍容差 `1e-7` 相对量级；分类默认带 `1e-12` 相对容差。
  规模上闭包为 O(n)，LP 变量数等于刻度数，适合照片上几十到数百个刻度。

---

## 5. 目录结构

```
workspace/
├── seal_ruler/              # 库（仅标准库）
│   ├── __init__.py          # 公开 API 导出
│   ├── errors.py            # 异常类型
│   ├── geometry.py           # 2-D 折线 -> 沿边弧长坐标
│   ├── solver.py            # O(n) 链闭包 + 两阶段单纯形 LP
│   ├── calibration.py        # RulerCalibration / Bounds / Report / LP 矩阵
│   ├── judge.py             # Status / Judgment / judge_gap / evaluate_opening
│   ├── cli.py               # JSON 命令行
│   └── __main__.py          # python3 -m seal_ruler
├── tests/                   # test_*.py（79 个用例）
├── examples/spec_example.json
├── verification/            # 实际运行日志
│   ├── unittest_verbose.log
│   └── crosscheck_random.log
└── README.md
```
