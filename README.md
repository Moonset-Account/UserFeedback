# 翻拍取证库（recapture_forensics）

保全照片旁放置一张已知亮度的阶梯卡。待核对图片可能经历若干次翻拍，
每个候选设备提供一张覆盖全部 256 级灰阶的有限映射表，**每次映射后
立即取整**；部分卡格只留下读数区间。本库在给定最大翻拍次数与已确认
设备先后限制的前提下：

1. 枚举能**同时解释全部卡格（多格共用一条设备序列）**的所有可行
   代数及对应的设备序列；
2. 仅在卡格共同认可的序列上，反推争议像素**原始灰阶的可能集合**；
3. 对两个候选原色（候选原始灰阶）分别给出**逐代灰阶轨迹**，并区分
   “代数无法确定”与“证物不符”——前者绝不误报为不符。

纯标准库实现，Python 3.11.6，无第三方依赖；全部数据为本地合成灰阶，
不联网、不接触真实账户/设备/外部系统，也不包含任何攻击或绕过逻辑。

## 判定口径

* 灰阶宇宙：闭区间 `[0, 255]` 内的整数。
* 一台设备 = 长度 256 的有限映射表。一次翻拍 = 查表并立即取整；
  表内允许浮点数，取整规则为**半数向上**（`floor(x + 0.5)`，避免
  Python 银行家舍入），整数表则取整为恒等。生成表时输出夹紧到
  `[0, 255]`。
* 卡格 `Cell(original, reading)`：`original` 是已知原始亮度；
  `reading` 是观测读数，可为确定值 `Reading.exact(v)` 或闭区间
  `Reading.between(lo, hi)`。
* 设备序列 `s = (d1, …, dk)` 对某卡格可行，当且仅当原始亮度依次经过
  `d1 … dk`（每步立即取整）后的末代灰阶落入该格读数；序列对整案
  可行，当且仅当**所有卡格**在同一条序列上都可行。
* 翻拍代数 `k = 0` 表示未翻拍（空序列），同样参与枚举。
* 先后限制 `DeviceOrdering([(a, b), …])` 按偏序解释：序列中一旦
  出现 `b`，其之前必须已出现 `a`；`a` 不出现时不强制。允许重复
  使用设备；成环约束下只剩空序列。
* 争议像素结论 `Verdict`：
  * `CONSISTENT`：有解释且全部解释同属一个代数；
  * `GENERATION_AMBIGUOUS`：有解释但跨多个代数——**代数无法确定，
    不是证物不符**；
  * `INCONSISTENT`：没有任何解释，才是证物不符。
  某候选原色无法解释时，它只是不出现在解释集合中，不会单独触发
  不符判定。

## 公开 API

```python
from recapture_forensics import (
    Reading,            # 读数：exact(v) / between(lo, hi)，contains(x)
    Device,             # 设备：Device(name, table)，apply(level)
    Cell,               # 卡格：Cell(original, reading)
    DeviceOrdering,     # 设备先后偏序：DeviceOrdering([("A","B")])
    Verdict,            # CONSISTENT / GENERATION_AMBIGUOUS / INCONSISTENT
    make_table,         # 由 fn(level)->数值 生成 256 项有限表（自动夹紧）
    make_identity_table,# 恒等表
    ForensicsCase,      # 主入口类（见下）
    CaseResult, Explanation, PixelReport,
    solve, possible_origins, explain_pixel,  # 模块级便捷封装
)
```

### `ForensicsCase(devices, cells, max_recaptures, ordering=None)`

* `.solve() -> CaseResult`
  * `feasible_generations`：可行代数元组（升序，含 0 代）；
  * `sequences_by_generation`：代数 → 该代数全部可行设备名序列；
  * `feasible_sequences`：全部可行序列（字典序去重）；
  * `.consistent`：是否至少存在一条可行序列；
  * `.determined_generation`：代数唯一时返回该代数，否则 `None`。
* `.possible_origins(pixel_reading, result=None) -> tuple[int, ...]`
  争议像素原始灰阶的可能集合（升序）；`pixel_reading` 可传 `int`
  （确定读数）或 `Reading`（区间读数）。
* `.explain_pixel(pixel_reading, candidate_origins, result=None)
  -> PixelReport`
  * `explanations`：`Explanation(origin, generation, sequence,
    trajectory)` 列表；`trajectory` 长度为 `generation + 1`，
    `trajectory[0] == origin`、末位为当前读数；
  * `verdict`：三态结论；
  * 便捷属性：`possible_origins`、`feasible_generations`、
    `feasible_sequences`、`generation_determined`、
    `sequence_determined`。

模块级函数 `solve / possible_origins / explain_pixel` 是等价便捷
封装，适合一次性计算。构造参数非法（设备重名/空表、卡格越界、
先后限制引用未知设备、候选原色重复或越界等）均抛出
`ValueError` / `TypeError`。

## 使用示例（合成数据）

```python
from recapture_forensics import *

devices = [
    Device("I", make_identity_table()),
    Device("H", make_table(lambda x: x * 0.5)),
]
cells = [Cell(200, Reading.exact(100)), Cell(80, Reading.exact(40))]
case = ForensicsCase(devices, cells, max_recaptures=2)
result = case.solve()
result.feasible_generations        # (1, 2)
result.feasible_sequences          # (('H',), ('H','I'), ('I','H'))

case.possible_origins(40, result)  # (79, 80)
report = case.explain_pixel(40, [79, 80], result)
report.verdict                     # Verdict.GENERATION_AMBIGUOUS（非不符）
[e.trajectory for e in report.explanations if e.origin == 80]
# [(80, 40), (80, 40, 40), (80, 80, 40)]  # 对应 (H)、(H,I)、(I,H) 三条序列的逐代灰阶
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无需安装任何依赖；只使用 Python 标准库（`dataclasses`、`enum`、
`math`、`typing`、`unittest`）。

## 验证范围（tests/test_forensics.py，27 个用例）

| 测试类 | 覆盖内容 |
| --- | --- |
| `TestReadingAndDevice` | 确定/区间读数与校验；半数向上取整；**逐代立即取整与“先复合后取整”的区分**；表长/越界/夹紧 |
| `TestFeasibleGenerations` | 恒等设备下含 0 代的全代数枚举；唯一代数与唯一序列；区间卡格可行与区间外判否；**多格共用同一序列的交集语义及整案不符**；无约束全序列计数（2 设备 3 代 = 15 条） |
| `TestDeviceOrdering` | 偏序对序列的限制；成环约束；引用未知设备/自环的拒绝 |
| `TestPixelOrigins` | 确定读数与区间读数的原始灰阶集合；**只使用卡格认可序列**反推；模块级封装 |
| `TestExplainPixel` | 两个候选原色的逐代轨迹；代数唯一时 `CONSISTENT`；**跨代数时 `GENERATION_AMBIGUOUS` 且不得误报 `INCONSISTENT`**；单原色不可解释不触发不符；全部不可解释才 `INCONSISTENT`；int 读数自动包装 |
| `TestEndToEndWithOrderingAndRanges` | 偏序 + 区间卡格 + 双原色的端到端唯一序列场景，含完整轨迹断言 |
| `TestBoundariesAndValidation` | 0 代边界、构造参数与像素输入校验、模块级 API 等价性 |

另有脚本级复核（未纳入 unittest 的手工抽查，均已实际执行通过）：
冻结数据类不可变性、3 设备 5 代共 364 条序列的枚举完整性与耗时
（约 3 毫秒量级）、重复求解确定性、0/255 边界夹紧。

## 设计边界与如实说明

* 映射表必须完整覆盖 256 个输入级；未实现稀疏控制点插值，因为题面
  给定的是“有限灰阶映射表”，插值规则没有题面依据。
* 序列枚举为穷举 DFS，规模约为 `设备数 ^ max_recaptures`；测试
  覆盖到 3 设备 5 代（364 条）。更大代数需自行评估组合爆炸，本库
  未做剪枝之外的搜索优化。
* 所有判定均为离线、确定性的防御性一致性核对，输出中不存在任何
  利用、入侵、攻击或规避内容。
