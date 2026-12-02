# 混音授权模块（`mixing_authorization`）

一个只用 Python 3.11 标准库实现的**精确有理数混音授权与恢复模块**。它处理以下问题：

- 分轨设备在不同时段使用不同的有理数混音矩阵；
- 授权方给出若干允许公开的说话人线性组合，其张成空间是许可空间；
- 下游请求若干声部，每个声部也是说话人系数向量；
- 判断每个请求能否由设备实际录制的行**精确**线性组合生成；
- 判断每个公布声道是否位于许可张成空间内，并保证外部对同一时段所有公布声道的任意重新混合仍在许可空间内；
- 支持负混合系数、同一设备行被多个请求复用；
- 处理设备换挡边界落在整数样本格之间时，相邻跨界样本必须同时通过两侧的可生成性与许可检查；
- 输出可精确恢复的请求、设备行混音系数，以及无法恢复/未授权时的精确线性依据；
- 附带一段合成的“两支麦单听均不合规、相减恰好得到获准声部”的 WAV 录音与测试。

本项目不安装第三方依赖，不访问网络，不读取任何凭据。

## 1. 数学模型

设说话人/源声部系数空间为 \(\mathbb{Q}^n\)。

- 某一时段 \(s\) 的设备矩阵为

  \[
  A_s \in \mathbb{Q}^{m_s \times n},
  \]

  每一行是一支实际设备/麦克风录到的线性混音行。设备轨道波形满足同样的线性关系。

- 许可公开组合矩阵为

  \[
  P \in \mathbb{Q}^{p \times n},
  \]

  许可空间为 \(L=\operatorname{rowspace}(P)\)。

- 下游请求 \(q_r\in\mathbb{Q}^n\) 表示希望听到的声部。

### 精确恢复

请求 \(q\) 能由设备行精确生成，当且仅当存在有理数系数向量 \(c\in\mathbb{Q}^{m_s}\) 使得

\[
c^{\mathsf T}A_s=q.
\]

模块使用精确分数和 RREF/增广方程组求解，不使用浮点近似。秩亏时返回一个“自由变量取零”的规范解；同时可给出解空间基。

### 授权与外部再混合

一个公布声道 \(q\) 必须满足

\[
q\in\operatorname{rowspace}(A_s)
\quad\text{且}\quad
q\in\operatorname{rowspace}(P).
\]

若同一时段公布的声道为 \(q_1,\ldots,q_k\)，外部任意重新混合得到

\[
y=\alpha_1q_1+\cdots+\alpha_kq_k.
\]

因为 \(L\) 是线性子空间，只要每个 \(q_i\in L\)，就有 \(y\in L\)。模块的 `check_remix_safety` 会逐个检查公布声道并计算已公布空间与许可空间的行空间基。

混合系数可以为负；每个请求独立求解，因此同一设备行可以出现在多个请求的系数向量中。

### 样本格与换挡边界

时间坐标以样本格索引为单位，整数样本位于 \(0,1,2,\ldots\)。时段使用半开区间 `[start, end)`。

若切换边界 \(b\) 是有理数且不是整数，例如 \(b=7/3\)，它落在样本 2 与样本 3 之间。模块将 `floor(b)` 和 `floor(b)+1` 记为跨界相邻样本，并对该请求同时检查：

- 左侧矩阵能否精确生成；
- 右侧矩阵能否精确生成；
- 左侧许可空间是否接受；
- 右侧许可空间是否接受。

默认策略为 `cross_boundary_policy="dual_side"`。整数对齐边界按半开区间正常归属；也可选择 `"all_dual"` 对整数边界做双侧检查，或 `"grid_only"` 关闭额外边界门。

## 2. 目录结构

```text
workspace/
├── mixing_authorization/
│   ├── __init__.py           # 公共 API 导出
│   ├── rational_linalg.py    # Fraction 精确矩阵/RREF/行空间/零空间依据
│   ├── model.py              # 输入规格与报告数据结构、JSON 序列化
│   ├── engine.py             # 授权、恢复、时间线与边界门核心逻辑
│   └── audio.py              # 合成双麦 WAV 夹具生成/读取/校验
├── tests/
│   ├── test_rational_linalg.py
│   ├── test_authorization.py
│   ├── test_timeline_boundary.py
│   └── test_demo_recording.py
├── examples/
│   └── demo_authorization.py  # 可直接运行的合成场景演示
├── fixtures/
│   ├── two_mics_subtraction.wav          # 保留的两支麦立体声录音
│   ├── authorized_subtraction.wav        # L-R 的 32-bit PCM 精确混合
│   └── demo_authorization_report.json     # 生成的授权报告样例
└── README.md
```

## 3. 公共 API

### 3.1 单矩阵快速入口

```python
from fractions import Fraction
from mixing_authorization import authorize_mix

report = authorize_mix(
    matrix=[
        [1, 0],   # 麦克风 1：e0
        [0, 1],   # 麦克风 2：e1
    ],
    allowed=[
        [1, -1],  # 只允许公开 e0 - e1
    ],
    requests=[
        {"id": "mic_one", "combination": [1, 0]},
        {"id": "mic_two", "combination": [0, 1]},
        {"id": "permitted_subtraction", "combination": [1, -1]},
    ],
)

print(report.published_request_ids)
# ("permitted_subtraction",)

voice = report.verdict("permitted_subtraction")
print(voice.exact_recoverable)   # True
print(voice.authorized)          # True
print(voice.publishable)         # True
print(voice.mix_coefficients)    # (Fraction(1), Fraction(-1))
```

`mic_one` 和 `mic_two` 都能由设备行生成，但不在 `span((1, -1))` 中，因此不会成为公布声道；其 `permission_evidence` 给出许可空间正交补基和非零配对证据。

### 3.2 多时段与分数边界

```python
from fractions import Fraction
from mixing_authorization import authorize
from mixing_authorization.model import MixSegment

report = authorize(
    requests=[
        {"id": "crossing_voice", "combination": [1, -1]},
    ],
    allowed=[[1, 0], [0, 1]],
    segments=[
        MixSegment(
            id="old_gear",
            matrix=((1, 0), (0, 1)),
            start=0,
            end=Fraction(7, 3),       # 2.333...，位于样本 2、3 之间
        ),
        MixSegment(
            id="new_gear",
            matrix=((2, 0), (0, 2)),  # 换挡后行被整体缩放
            start=Fraction(7, 3),
            end=10,
        ),
    ],
    sample_count=5,
)

verdict = report.verdict("crossing_voice")
assert verdict.publishable
assert dict(verdict.coefficients_by_segment) == {
    "old_gear": (Fraction(1), Fraction(-1)),
    "new_gear": (Fraction(1, 2), Fraction(-1, 2)),
}
gate = verdict.boundary_gates[0]
assert gate.position == Fraction(7, 3)
assert gate.sample_indices == (2, 3)
assert gate.passed is True
```

`segments` 也接受字典：

```python
segments = [
    {
        "id": "period-1",
        "matrix": [[1, 1, 0], [0, 1, 1]],
        "start": "0",
        "end": "5/2",
    },
    {
        "id": "period-2",
        "matrix": [[1, 0, 1]],
        "start": "5/2",
        "end": 12,
    },
]
```

请求字典或 `VoiceRequest` 还可以提供 `active_segment_ids`，把某个声部的恢复/授权要求限制在指定时段；默认覆盖全部时段。

有理数可以传 `int`、`fractions.Fraction`、分数字符串（如 `"1/2"`）或小数字符串（如 `"0.25"`）。若传 `float`，模块按其二进制精确值转换；需要十进制语义时请传字符串。

### 3.3 外部再混合检查

```python
from mixing_authorization import check_remix_safety

safety = check_remix_safety(
    published_channels=[
        ("chorus", (1, 1, 0)),
        ("solo_c", (0, 0, 1)),
    ],
    allowed=[
        [1, 1, 0],
        [0, 0, 1],
    ],
)
assert safety.safe
```

若某个声道不在许可空间，返回的 `violations` 包含该向量、许可空间零空间基中的见证向量以及精确点积。

### 3.4 底层精确线性代数

```python
from mixing_authorization import (
    solve_row_combination,
    is_in_row_space,
    row_space_basis,
    null_space_basis,
    orthogonal_obstruction,
)

coeffs = solve_row_combination([[1, 1], [0, 1]], [2, 3])
# (Fraction(2), Fraction(1))

assert is_in_row_space([1, -1], [[1, 1]]) is False
basis = null_space_basis([[1, 1, 0], [0, 0, 1]])
# ((Fraction(-1), Fraction(1), Fraction(0)),)
```

`orthogonal_obstruction(vector, space_matrix)` 返回：

1. `space_matrix` 行空间正交补的一组基，即无法被该空间表示的线性依据；
2. 与目标向量点积非零的见证基向量；
3. 该精确点积。

### 3.5 报告输出

- `TimelineReport.request_verdicts`：每个请求的完整判定。
- `RequestVerdict` 关键字段：
  - `combination`：请求的原始有理数系数向量；
  - `exact_recoverable`：是否在所有适用时段都能精确恢复；
  - `authorized`：是否位于许可张成空间；
  - `publishable`：同时满足恢复、授权和边界门；
  - `mix_coefficients`：单时段时的便捷系数；多时段为 `None`；
  - `coefficients_by_segment`：每个时段对应的设备行系数；
  - `segment_verdicts`：分时段恢复/许可结果；
  - `boundary_gates`：分数边界双侧检查；
  - `recovery_evidence`、`permission_evidence`：线性依据；
  - `reasons`：人类可读失败原因。
- `TimelineReport.publication_plan()`：返回可直接序列化的紧凑合同，包含：
  - `exact_recoverable`：所有可精确恢复请求及系数（包括虽可恢复但未授权者）；
  - `published_channels`：最终可公布声道；
  - `unrecoverable_requests`：无法恢复请求及设备行正交基；
  - `permission_denied_requests`：可恢复但超出许可空间的请求及依据；
  - `remix_safety`：针对全局许可矩阵的外部再混合安全；
  - `segment_remix_safety`：逐时段许可空间的再混合检查（`MixSegment.allowed` 可覆盖全局许可矩阵）；
  - `structural_issues`。
- `TimelineReport.to_data()` / `to_json()`：所有 `Fraction` 均转为精确字符串，避免 JSON 浮点损失。

## 4. 保留的双麦录音

运行以下命令可重新生成并校验夹具：

```bash
python3 -m mixing_authorization.audio
```

它会生成：

- `fixtures/two_mics_subtraction.wav`：22050 Hz、16-bit、双声道、1 秒确定性合成和声信号。左声道对应设备行 `(1, 0)`，右声道对应 `(0, 1)`。
- `fixtures/authorized_subtraction.wav`：32-bit PCM 单声道，样本严格等于 `left - right`，即设备系数 `(1, -1)` 的组合。
- `fixtures/demo_authorization_report.json`：该场景的精确授权报告。

线性故事是：

\[
\text{mic}_1=e_0,\qquad
\text{mic}_2=e_1,\qquad
\text{licensed}=e_0-e_1.
\]

许可空间仅为 \(\operatorname{span}((1,-1))\)。两支麦单独对应的 \(e_0\)、\(e_1\) 都不是该直线上的向量；但

\[
1\cdot\text{mic}_1+(-1)\cdot\text{mic}_2=e_0-e_1
\]

恰好是获准声部。测试会直接读取 WAV，在 PCM 整数样本层面验证该相减关系，并通过模块验证两个单麦请求均未授权、相减请求可公布且系数为 `(1, -1)`。

## 5. 运行测试与演示

在当前工作区根目录执行题目要求的命令：

```bash
python3 -m unittest discover -s tests -v
```

本次实现完成后的实际验证结果为：

```text
Ran 25 tests in 0.088s

OK
```

测试覆盖：

- 精确分数求解、负系数、分数系数、秩亏规范解、空行集；
- 60 组固定随机有理矩阵的“随机系数组合 → 求解 → 精确重建”和零空间基归零检查；
- 普通多许可场景：合唱组合、单独声部、负系数许可组合；
- 同一设备行服务多个请求；
- 可恢复但未授权时的许可正交基；
- 无法从设备行恢复时的设备行零空间/见证；
- 任意有理数外部再混合（含负权重）仍在许可空间；
- 不安全再混合的违规证据；
- `Fraction` 到 JSON 字符串的精确输出；
- `7/3`、`5/2` 等分数边界的相邻样本 `(floor(b), floor(b)+1)` 与双侧矩阵/许可检查；
- 三个时段、两个交替换挡边界的交错时间线，每个边界分别生成门和分时段系数；
- 逐时段许可矩阵覆盖全局许可时，分别验证各时段公布声道的再混合空间；
- `active_segment_ids` 将请求限制在指定时段，跳过其他时段和相关边界门；
- 换挡后矩阵行缩放导致系数从 `(1,-1)` 变为 `(1/2,-1/2)`；
- 一侧矩阵秩不足时边界门失败并给出 `new_gear` 的零空间基；
- 显式字符串边界、`grid_only` 策略、整数对齐边界；
- 样本未被时段覆盖时的结构问题；
- 保留 WAV 的存在性、格式、PCM 相减精确关系和端到端授权结论。

其他本地验证命令：

```bash
python3 examples/demo_authorization.py
python3 -m mixing_authorization.audio
python3 -m compileall -q mixing_authorization tests examples
```

所有验证均使用本地合成数据；没有联网、上传材料、安装依赖或读取工作区外凭据。

## 6. 适用边界与安全说明

- 本模块实现的是题面规定的防御性授权判断：线性可生成性、许可张成包含关系和边界双侧条件。
- 它假设输入的有理数矩阵与许可组合准确表达设备/说话人之间的线性关系；不做说话人识别、声学真实性鉴定、加密、DRM 或实际音频编码。
- 浮点音频仅用于生成可听/可读取的合成夹具；授权判定始终在 `Fraction` 精确代数层完成。
- 模块不包含、也不生成任何利用、入侵、攻击或规避载荷。
