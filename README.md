# 机房双电源服务器离线容量模型（cabinet-capacity）

一个**纯 Python 标准库、完全离线**的小机柜三相容量评估与相位安排工具。
输入每台双电源服务器在各工作状态下的基波/谐波电流相量、可接插座、插座
所属相位与供电分组、输入给定的旋转矩阵、各相及中性线限额，以及一路电源
失效后另一输入承接负载的比例；程序按输入给出的矩阵逐阶变换相量、同阶
先做相量叠加，再用各阶平方和（RMS）比较 A/B/C 相与中性线 N 的限额，
并在**列出的全部失效组合 × 全部工作状态**下，精确搜索可接入最多设备的
插座/相位安排，给出瓶颈导体的逐阶贡献。

- 运行环境：Python 3.11.6（开发与实测版本；仅用标准库，无需安装依赖）
- 数据：`examples/` 下全部为本地合成数据；测试只做离线功能验证，不接触
  真实账户、设备或外部系统，不包含任何攻击/利用代码。

---

## 1. 一分钟运行

```bash
# 1) 运行全部测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 2) 对自带合成小机柜执行搜索，终端打印摘要，完整 JSON 报告写入文件
python3 -m cabinet_capacity.cli solve examples/synthetic_cabinet.json \
    -o examples/sample_report.json

# 3) 评估一个给定安排（不搜索）
python3 -m cabinet_capacity.cli evaluate examples/synthetic_cabinet.json \
    --placement examples/best_placement.json \
    -o examples/sample_evaluation.json

# 4) 重新生成合成输入（矩阵由标准相序规则生成并写入 JSON，供审阅）
python3 examples/make_example.py
```

实测结果（本机 Python 3.11.6 / macOS）：

```
$ python3 -m unittest discover -s tests -v
...
Ran 68 tests in 7.182s

OK
```

自带示例的搜索结论（`examples/synthetic_cabinet.json`，限额
A=B=C=25 A、N=6 A）：

```
search: nodes=16414 leaves=13015 exact=True truncated=False optimal_arrangements=12
RESULT: maximum devices placed = 4 / 5  (best worst utilization 88.8%)
Best phase/socket arrangement:
  - D2 -> SC2(F1/C) + TB2(F2/B)
  - D3 -> SA1(F1/A) + TC2(F2/C)
  - D4 -> SB1(F1/B) + TA1(F2/A)
  - D5 -> SB2(F1/B) + TA2(F2/A)
Bottleneck: scenario=feed_F1_lost state=peak conductor=N
  RMS=5.326 A limit=6.000 A utilization=88.8%
    h=1  |I_h|=2.066 A  share= 15.0%
    h=3  |I_h|=4.723 A  share= 78.6%   # 三倍频零序分量在中性线同相叠加
    h=5  |I_h|=0.277 A  share=  0.3%
    h=9  |I_h|=1.312 A  share=  6.1%
```

即：5 台服务器中最多可靠接入 **4 台**（D1 最大，被中性线三倍频瓶颈挤出）；
瓶颈出现在 F1 掉电后的 peak 状态、中性线，h=3 贡献约 78.6% 的平方和。
F2 掉电是其相位镜像，中性线数值相同、A/B 相负载互换。固定评估 `idle`
状态时 5 台全部可接入（见 `tests/test_search.py`），说明模型确实使用了
“各工作状态取最坏”的语义。

---

## 2. 计算模型与约定

题面给出的是抽象要求，输入 schema 由本项目定义（见第 4 节）。以下约定
全部显式落在输入数据或可切换的参数中，没有隐藏的经验系数。

### 2.1 相量与旋转矩阵

- 每一阶谐波 `h`（基波 `h=1`）的电流相量是复数 `I_h = re + j·im`。
  JSON 支持三种写法：标量 `10`、二元组 `[re, im]`、对象
  `{"re":..,"im":..}` 或 `{"mag":..,"deg":..}`（也接受
  `magnitude/angle_deg/amplitude/rad` 等键名）。
- 旋转矩阵**由输入给出**：`rotation_matrices` 支持
  - 每相一个 2×2 矩阵，对该相所有阶通用：
    `"B": [[-0.5, 0.8660254], [-0.8660254, -0.5]]`；
  - 或每相按阶给出：`"B": {"1": [[...]], "3": [[1,0],[0,1]], ...}`。
  矩阵按列向量 `(re, im)` 作用，即标准
  `R(θ)=[[cosθ,-sinθ],[sinθ,cosθ]]`。
- 便捷写法 `phase_angles_deg`（且未给 `rotation_matrices` 时）会按
  `R(h·θ_phase)` 生成逐阶矩阵：A=0°、B=−120°、C=+120°。此时 h=3、h=9
  对三相都回到单位阵——三倍频/九倍频为零序，在中性线同相相加；h=5 则
  相序反转。**正式评估应以输入中显式给出的矩阵为准**，示例 JSON 即采用
  显式矩阵。

### 2.2 一台设备在一个情景下注入的电流

安排（placement）为每台入选设备选择**两个不同的可接插座**，对应双电源的
两个输入；每个插座全局最多使用一次。插座带 `phase`（A/B/C）和可选
`feed`（供电分组，如 F1/F2 两路电源）。

对情景 `scenario`（列出 `failed_feeds`）与状态 `state`，设备某阶相量
`I_{d,s,h}` 的每条cord（插座）贡献为：

| 该设备两个插座的存活数 | 每条存活 cord 的缩放 | 说明 |
|---|---|---|
| 2（组合未命中任何失效馈组） | `normal_share_each`（默认 0.5） | 双电源正常均分设备状态总电流 |
| 1（恰好一路失效） | `carry_ratio`（设备级，默认 1.0） | 存活输入承接整个状态负载的比例 |
| 0（两路同属一个失效组合） | 0 | 设备在该组合下完全断电 |

cord 的相量先乘缩放系数，再施加**该插座所属相位、该阶**的输入矩阵。

> 说明：题面只明确给出“一路失效后另一输入承接负载的比例”，因此正常工况
> 采用双 PSU 均分（每路 0.5），并允许用 `normal_share_each` 覆盖；失效
> 承接比例 `carry_ratio` 直接乘以设备状态的整阶谱。若你的数据是“每个
> PSU 各自的相量谱”，可在同一 schema 下把两份谱分别作为两台/两条输入
> 建模的扩展点（当前版本以设备总谱 + 比例参数实现题面所述输入项）。

### 2.3 同阶叠加与平方和限额

对每个导体 `c ∈ {A,B,C,N}` 和每阶 `h`：

```
I_{c,h} = Σ_{cord k 落在导体 c}  scale_k · R(phase_k, h) · I_{device,state,h}
```

中性线 N 汇总**所有 cord** 的变换后相量（KCL 符号约定只改变整体符号，
不影响模平方）。注意是**先按阶做复数相量相加**，不同阶之间不再做相量
运算：

```
I_c,rms = sqrt( Σ_h |I_{c,h}|² )
```

限额判定使用平方和：`Σ_h |I_{c,h}|² ≤ limit_c²`（带 1e-9 相对浮点
容差，恰好在限额上的边界视为可行）。利用率 `utilization = I_c,rms /
limit_c`。

**逐阶贡献**：瓶颈导体（所有“情景×状态×导体”中利用率最大者）的报告里，
对每阶给出合成相量 `I_{c,h}`、模 `|I_{c,h}|`、平方项 `|I_{c,h}|²` 及其
占总平方和的比例 `share_of_sum_sq`。示例瓶颈中可以清楚看到 h=3 主导
中性线、h=1 因三相对称而大幅抵消、h=5 几乎抵消。

### 2.4 搜索“最多设备的相位安排”

- 候选选项：每台设备在 `connectable_sockets` 中任选两个插座的组合；
  默认 `redundancy.require_cross_feed=true`，要求两个插座属于不同
  `feed` 分组（双电源应跨两路供电）；CLI `--allow-same-feed-pair` 或
  API 参数可关闭，此时评估器本身仍对任意安排给出物理结果。
- 目标按字典序：① 入选设备数最多；② 最大最差利用率
  `max(utilization over 情景×状态×导体)` 最小；③ 设备/插座签名
  字典序保证结果确定。
- 算法为**精确深度优先枚举**（每台设备“跳过”或选一个合法选项），用
  插座位掩码做互斥剪枝，增量维护各案例各阶累加器，叶节点才做限额判定
  （相量相消使得“部分安排超限”不能作为可靠剪枝，故不做该剪枝）。
  另有 `node_limit` 预算护栏，超限返回 `truncated=true, exact=false`
  （示例仅 16k 节点）。定位是“小机柜”精确模型，不面向大规模 PDU 枚举。
- 状态范围：未指定 `search.state` / `--state` 时，对设备上定义的**全部
  状态**取最坏；指定后只评估该状态。

---

## 3. 目录结构

```
workspace/
├── README.md                     # 本文件
├── .gitignore
├── cabinet_capacity/             # 纯标准库包
│   ├── __init__.py               # 公开 API 导出
│   ├── __main__.py               # python -m cabinet_capacity
│   ├── phasors.py                # 相量解析、旋转矩阵、RMS
│   ├── model.py                  # 输入文档 schema、校验、CabinetModel
│   ├── evaluate.py               # 安排归一化、逐阶聚合、限额与逐阶贡献
│   ├── search.py                 # 精确枚举搜索与 SearchResult 报告
│   └── cli.py                    # solve / evaluate 命令行
├── examples/
│   ├── make_example.py           # 生成 synthetic_cabinet.json
│   ├── synthetic_cabinet.json   # 合成小机柜输入（含显式旋转矩阵）
│   ├── best_placement.json       # 冻结的最优 4 设备安排
│   ├── sample_report.json        # solve 完整 JSON 报告（实测产物）
│   └── sample_evaluation.json    # evaluate 完整 JSON 报告（实测产物）
└── tests/
    ├── case_fixtures.py          # 手工可算的合成文档构造器
    ├── test_phasors.py           # 相量/矩阵（9 项）
    ├── test_model.py             # schema 校验与示例契约（19 项）
    ├── test_evaluate.py          # 手算聚合/中性三倍频/边界/校验（16 项）
    ├── test_search.py            # 最优性 oracle/边界/确定性（17 项）
    └── test_cli.py               # CLI 端到端（7 项）
```

（合计 68 个测试方法，当前版本实测全部通过。）

---

## 4. 输入 JSON schema

顶层字段：

| 字段 | 必需 | 说明 |
|---|---|---|
| `title` | 否 | 文档名，默认 `untitled-cabinet` |
| `phases` | 否 | 相位标签列表，默认 `["A","B","C"]` |
| `neutral` | 否 | 中性线标签，默认 `"N"`，不得与相位同名 |
| `limits` | 否 | `{"A":25,"B":25,"C":25,"N":6}`，单位 A（RMS）；也可用 `phase_limits` 与 `neutral_limit` |
| `rotation_matrices` | 否* | 输入给定的旋转矩阵（见 2.1）；缺失时可用 `phase_angles_deg` 生成，再缺失则按单位阵 |
| `phase_angles_deg` | 否 | 相位参考角（度）便捷输入 |
| `order_rotation_multiply` | 否 | 角度是否按阶数相乘，默认 `true` |
| `sockets` | 是 | 插座列表：`{id, phase, feed?, label?}`；`id` 唯一，`phase` 必须在 `phases` 中 |
| `devices` | 是 | 设备列表：`{id, description?, carry_ratio?, normal_share_each?, connectable_sockets:[≥2 个已存在插座], states:{...}}` |
| `devices[].states` | 是 | 状态字典 `{state_id: {description?, harmonics: {阶: 相量}}}`，也支持列表形式 `[{"id":..,"harmonics":..}]` |
| `default_carry_ratio` | 否 | 设备未显式给 `carry_ratio` 时的默认值，默认 `1.0`，须 ≥0 |
| `default_normal_share_each` | 否 | 正常时每条 cord 承担的比例，默认 `0.5`，须 (0,1] |
| `redundancy.require_cross_feed` | 否 | 搜索是否强制双插座跨馈组，默认 `true` |
| `scenarios` | 否 | 失效组合列表 `{id, failed_feeds:[feed id], description?}`；缺省为单个 `normal`（空失效列表）。`failed_feeds` 必须引用至少一个插座使用的 feed |
| `default_state` | 否 | 默认钉选状态；不给则搜索覆盖全部状态 |
| `search` | 否 | `{state?, max_results?, node_limit?, optimal_count_cap?, require_cross_feed?}` |

最小示例（完整实例见 `examples/synthetic_cabinet.json`）：

```json
{
  "phases": ["A", "B", "C"],
  "limits": {"A": 30, "B": 30, "C": 30, "N": 40},
  "rotation_matrices": {
    "A": {"1": [[1, 0], [0, 1]], "3": [[1, 0], [0, 1]]},
    "B": {"1": [[-0.5, 0.8660254], [-0.8660254, -0.5]], "3": [[1, 0], [0, 1]]},
    "C": {"1": [[-0.5, -0.8660254], [0.8660254, -0.5]], "3": [[1, 0], [0, 1]]}
  },
  "sockets": [
    {"id": "SA1", "phase": "A", "feed": "F1"},
    {"id": "TA1", "phase": "A", "feed": "F2"}
  ],
  "devices": [{
    "id": "D1", "carry_ratio": 1.0,
    "connectable_sockets": ["SA1", "TA1"],
    "states": {"peak": {"harmonics": {"1": {"mag": 10, "deg": 0}, "3": {"mag": 2, "deg": 0}}}}
  }],
  "scenarios": [
    {"id": "normal", "failed_feeds": []},
    {"id": "F1_lost", "failed_feeds": ["F1"]}
  ]
}
```

---

## 5. 公开 API

```python
from cabinet_capacity import (
    load_input, build_model, evaluate_placement, find_best_arrangement,
    ModelError, PlacementError,
)

# 1) 载入并校验输入
doc = load_input("examples/synthetic_cabinet.json")   # dict
model = build_model(doc)                              # CabinetModel（不可变）

# 2) 搜索最优安排（dict 或 CabinetModel 均可）
result = find_best_arrangement(
    doc,
    state_id=None,            # None=全部状态取最坏；或 "peak" / "idle"
    require_cross_feed=True, # None=沿用文档 redundancy 设置
    max_results=5,
    node_limit=2_000_000,
)
result.max_devices            # 4
result.best.placement         # [{"device_id": "D2", "sockets": ["SC2","TB2"]}, ...]
result.best.worst_util        # 0.887746...
result.best.bottleneck_ref     # {scenario_id, state_id, conductor, rms, limit,
                              #  utilization, sum_sq, order_contributions:[...]}
result.nodes, result.leaves, result.optimal_count, result.truncated
report = result.to_dict()     # 全部为 JSON 安全类型（complex 已转 re/im）

# 3) 单独评估一个给定安排
evaluation = evaluate_placement(
    model,
    [{"device_id": "D2", "sockets": ["SC2", "TB2"]},
     {"device_id": "D3", "sockets": ["SA1", "TC2"]}],
    state_id=None,                       # 或 "peak"
    scenario_ids=None,                   # 或 ["feed_F1_lost"]
)
evaluation.feasible                      # 所有情景×状态都满足限额
case, conductor = evaluation.global_bottleneck()
for c in conductor.order_contributions():
    print(c.order, c.magnitude, c.share) # 逐阶贡献
evaluation.to_dict()                     # 可直接 json.dumps
```

异常类型：输入文档结构/引用/数值错误抛 `ModelError`（`phasors.PhasorError`
是其子类相关的解析错误，被包装或直接抛出）；安排引用了未知设备/插座、
插座不可接或重复占用抛 `PlacementError`；搜索参数非法抛 `ValueError`。

CLI 退出码：`solve` 找到精确可行最优（含 0 台的空安排）返回 0，搜索被
`node_limit` 截断返回 1；`evaluate` 安排可行返回 0、不可行返回 1；输入/
安排错误返回 2。

### 报告 JSON 要点

`solve -o report.json` 的顶层为 `{ok, title, search:{...}, best:{...},
alternatives:[...]}`；`best.cases[]` 是每个“情景×状态”的结果，内含
`conductors.{A,B,C,N}` 的 `rms / sum_sq / limit / utilization /
within_limit / order_contributions[]`；`best.bottleneck` 直接给出全局
瓶颈及其逐阶贡献。`evaluate -o eval.json` 输出 `Evaluation.to_dict()`
（`feasible / bottleneck / cases / placement`）。

---

## 6. 验证范围与实测证据

所有验证均使用 `tests/` 内本地合成数据，离线执行；下列数字来自实际运行
（命令：`python3 -m unittest discover -s tests -v`，结果
`Ran 68 tests in 7.182s — OK`）。

### 6.1 正常场景（自带合成机柜，端到端）

- 示例文档通过 schema 校验：12 插座、5 设备、3 情景、2 状态、4 个阶、
  旋转矩阵覆盖全部相位×阶。
- 搜索精确返回 4/5 台与冻结安排（`tests/test_search.py` 断言与
  `examples/sample_report.json` 逐字段一致，CLI 测试重新生成并比对）。
- 冻结安排经公开 `evaluate_placement` 复算，6 个案例（3 情景×2 状态）
  全部可行；瓶颈为 `feed_F1_lost/peak/N`，RMS 5.326474 A、利用率
  0.887746，逐阶平方和重构 RMS 一致、份额和为 1。
- `--state idle` 钉选时返回 5/5；`--state peak` 与默认最坏结果一致；
  两次搜索 JSON 完全一致（确定性）。

### 6.2 题面要求的边界

- **限额恰在边界**：三相同型三倍频夹具中 N 限额=9 A 时 N RMS 恰为 9 A，
  判定可行且利用率≈1；限额 8.999 时判定不可行（`test_evaluate.py`）。
- **容量基数悬崖**：12 A 单阶设备 + 12 A 相位限额下两台恰可（故障存活
  相恰为 12 A）；限额 11.99 时因每个列出组合都含馈电失效、存活输入
  注入完整 12 A，最优为 0 台，并与独立枚举 oracle 一致。
- **承接比例边界**：同夹具限额 11 A、`carry_ratio=1.0` 时单台也不可行
  （故障态 12 A）；改为 0.9（存活 10.8 A）后恰可接入 1 台，且两台会在
  正常均分态因“4 条 6 A cord 分布到 3 相”出现 12 A 同相叠加而不可行。
- **中性线边界**：三倍频夹具 N=9 时 3 台全入（最优唯一）；N=8 时即使
  1 台（同相双 cord 使中性承担 √(10²+3²)=10.44 A）也不可行，最优为空，
  oracle 同样得到 0。
- **双馈全失**：追加 `both_lost=[F1,F2]` 组合后，相关设备贡献为 0、
  四导体 RMS 均为 0（`test_evaluate.py`）。
- **搜索护栏**：`node_limit=1` 时返回 `truncated=true, exact=false`。

### 6.3 交错 / 相量叠加情况

- 手算夹具（`test_evaluate.py::TestHandComputedAggregation`）逐值断言：
  A 相 cord（0.5×10∠0 + 0.5×3∠0 拆分）、B 相 h1 经 −120° 矩阵后的
  `(-2.5, -4.3301i)`、B 相 h3 经单位阵；中性 h1 是复数向量和
  `2.5−j4.3301`（模 5，而非标量 10），h3 为 3.0；N RMS=√34。
- **三倍频中性叠加**：三台同谱设备在 F1 失效后分别把完整 10∠0/h3=3∠0
  送到 A/B/C：h1 三相抵消（残差 <1e-9），h3 因矩阵均为单位阵而
  `I_N,3=9 A`（3×），h3 占中性平方和 100%；`carry_ratio=0.8` 时
  `I_N,3=7.2`。
- **不同阶交错**：示例瓶颈表同时含 h1/h3/h5/h9，h3 主导（78.6%）、
  h9 占 6.1%、h5 近乎抵消；测试断言份额划分与平方和守恒。
- **失效交错与相位镜像**：示例 F1/F2 掉电的中性 RMS 均为 5.326474，
  A/B 相负载随存活馈组互换（10.746↔8.186 等，见报告各案例表）。

### 6.4 最优性独立复核

`tests/test_search.py::brute_force_oracle` 用 `itertools.product` 独立
枚举“每台设备跳过/任一跨馈插座对”的全部组合，并用公开
`evaluate_placement` 判定可行性；在 3 设备/8 插座/3 情景/多阶谐波的
`tiny_oracle_doc` 上，搜索得到的最大设备数与最优最差利用率与 oracle
完全一致（差值 <1e-9）；在边界夹具上 oracle 也复现 2/0/1 的基数结论。

### 6.5 工程与接口

- 68 个测试覆盖：相量四种输入形状与非法值、矩阵解析/平面与逐阶表/
  缺失报错、schema 十类校验错误、状态列表形式、角度简写路径、安排引用/
  重复占用校验、CLI 三个子路径与退出码、报告 JSON 可
  `json.dumps(allow_nan=False)`、结果确定性。
- CLI 端到端测试在临时目录运行，不依赖网络；`test_cli` 还断言新生成的
  `examples/sample_report.json` 与仓库内产物逐字段相同（可复现）。

### 6.6 未验证 / 限制（如实记录）

- 未接入任何真实配电柜、真实谐波数据或外部服务；所有电流数值为合成
  数据，绝对值不代表真实设备。
- 搜索是小机柜精确枚举，复杂度随设备数与每设备可选插座对组合增长；
  生产级大规模机柜应在本模型的聚合/评估 API 之上再接约束求解或分层
  搜索（已提供 `node_limit` 与 `truncated` 标志）。
- 模型按 2.2 节的显式约定解释题面中未给死的细节（正常均分、比例作用
  方式、跨馈约束默认开启）；这些均可通过输入字段或 API 参数调整。
- 仅做了功能与数值正确性验证，未做性能基准或长时间稳定性测试。

---

## 7. 安全与合规说明

本项目只实现题面规定的**防御性容量判断**（限额比较与排布优化），不生成
或执行任何利用、入侵、攻击或规避载荷；测试全部为本地合成输入上的普通
功能测试。工作区之外不读取凭据、不访问网络、不安装依赖。
