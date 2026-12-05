# 热敏小票走纸匹配库（printer_match）

面向现场勘查的**防御性、纯本地**匹配库：保全包中保存了两台热敏打印机各次
打印会话的走纸电机**累计步数**与每次打点的**行号**，现场只留下一张残缺小票，
能辨认若干对标记行之间的纸面距离。本库沿步数积分还原每个打点的纸面位置，
在调查员给定的**每步位移区间**内，枚举所有能同时解释标记顺序与标记间距的
打印会话及行对应，并给出可独立复算的步距与对应明细。

> 仅使用 Python 3.11 标准库，全部测试基于本地合成数据；不联网、不读取凭据、
> 不接触真实账户/设备，也不包含任何利用、入侵或绕过逻辑。

## 判定模型

坐标与符号：

* 打点事件 `e` 记录行号 `line`（打印发生顺序，会话内唯一递增）与走纸电机
  相对会话起点的**累计步数** `steps`（带符号）。
* 纸面位置 `position(e) = steps(e) * d`，其中 `d` 是**整张纸共用一个**的每步
  位移，且必须落在给定区间 `[step_min, step_max]` 内。
* 标记自上而下排列，因此它们对应事件的累计步数必须**严格递增**；步数相等
  表示压在同一物理位置（叠印），不能承载两个不同标记。
* 行号只表示打印先后。一次“进纸后回退”会让后续打点的累计步数下降、重新压
  到先前纸面，此时纸面有序的标记对应到的行号可以不单调，匹配器据此把解标记
  为 `uses_backfeed=True`。**判定只沿步数积分，不要求行号单调。**

一个候选解必须同时满足：

1. **顺序**：被放置标记对应事件的累计步数严格递增；
2. **距离**：对两端都已放置的约束 `(i, j, L)`，满足
   `L = (steps_j - steps_i) * d`，即反推步距 `L / (steps_j - steps_i)`
   与所有其他约束相容；
3. **步距区间**：所有反推值与给定区间相交后非空；
4. **裁剪与缺失**：会话中未选中的打点事件直接跳过，因此首尾裁掉多少行不
   受限；`required=False` 的可选标记（残缺/缺失标记）可整体跳过，其参与的
   约束随之失效。至少一条间距约束两端都在，解才会被采信。

算法为记忆无关的 DFS 枚举 + `fractions.Fraction` 精确区间交剪枝，**保留所有
可行解**，不会只返回第一个；输出按会话 ID 与行对应排序，结果确定可复算。

## 公开 API

`printer_match/model.py`（数据模型，均为不可变值对象）：

| 类型 | 说明 |
| --- | --- |
| `PrintEvent(line: int, steps: int)` | 一次打点：行号与带符号累计步数 |
| `PrintSession(session_id, events)` | 一次打印会话；`line_to_steps`、`has_backfeed()` |
| `Marker(marker_id, required=True)` | 小票上的标记行；`required=False` 表示可缺失跳过 |
| `DistanceConstraint(left, right, distance)` | 两标记（左<右，自上而下）的正纸面距离 |
| `ReceiptEvidence(markers, constraints, step_min, step_max)` | 小票证据与步距区间 |

`printer_match/matcher.py`（匹配）：

| 符号 | 说明 |
| --- | --- |
| `match_session(session, evidence) -> tuple[SessionMatch, ...]` | 枚举单会话全部可行解 |
| `match_evidence(evidence, sessions) -> MatchResult` | 对全部会话匹配，保留所有有解会话 |
| `SessionMatch` | 含 `assignments`（标记→行/步数）、`step_per_move`、精确可行区间 `feasible_step_min/max`、逐约束 `checks`、`uses_backfeed`；`to_dict()` 可 JSON 序列化 |
| `Assignment` / `ConstraintCheck` | 行对应明细 / 单条约束的反推步距与残差 |

`printer_match/verification.py`（独立复核，不依赖匹配搜索过程）：

| 符号 | 说明 |
| --- | --- |
| `verify_match(match, session, evidence)` | 用原始事件表独立核对行号、步数、顺序、步距区间与逐约束距离 |
| `verify_result(result, sessions, evidence)` | 对全部候选解复核 |
| `all_records_pass(records)` | 是否无任何失败项 |

`printer_match/loader.py`（保全包加载）：

* `load_package(path) -> (ReceiptEvidence, list[PrintSession])`，读取本地 JSON。
  事件支持累计步数 `steps`，或增量 `step_delta`（加载时积分，负增量即回退），
  两种形式不可在同一会话混用。包结构见 `examples/sample_package.json`。

## 运行方法

需要 Python 3.11（开发环境为 3.11.6），无第三方依赖。

```bash
# 运行全部单元测试
python3 -m unittest discover -s tests -v

# 命令行演示：对本地合成保全包匹配并打印独立复核结果
python3 -I scripts/match_package.py examples/sample_package.json
```

代码内典型用法：

```python
from printer_match import (
    PrintEvent, PrintSession, Marker, DistanceConstraint,
    ReceiptEvidence, match_evidence, verify_result, all_records_pass,
)

evidence = ReceiptEvidence(
    markers=(Marker("M0"), Marker("M1")),
    constraints=(DistanceConstraint(0, 1, 30.0),),
    step_min=0.08, step_max=0.12,
)
session = PrintSession("printer-A", (
    PrintEvent(1, 100), PrintEvent(2, 200), PrintEvent(3, 500),
))
result = match_evidence(evidence, [session])
for match in result.sessions:
    print(match.to_dict())
verified = verify_result(result, [session], evidence)
assert all(all_records_pass(records) for records in verified.values())
```

## 验证范围（tests/，共 36 个用例）

所有输入均为测试内本地生成的合成数据，离线运行：

* `test_model.py`：模型校验——非法行号/布尔伪整数、重复或乱序行号、空会话、
  约束下标越界、非正距离、反转/非正步距区间、重复标记、空约束。
* `test_matcher.py`：
  * 正常场景：唯一真相会话被选中、行对应与 `Fraction(1,10)` 步距精确复算、
    残差为 0、结果排序确定性；
  * 首尾裁剪：会话只保留残行时真相仍能定位；
  * 步距边界：真值恰在区间内接受、越界拒绝、矛盾约束无解；
  * **保留全部解**：宽松区间下多组行对应全部返回，并验证每组步距可复算；
  * **回退/叠印**：累计步数回落的会话能解释行号不单调的标记顺序并正确标记
    `uses_backfeed`；同一物理位置（等步数）不能承载两个标记；
  * 可选标记：可跳过且其约束失效、必选标记不允许被悄悄跳过；
  * 交错场景：两台机器会话交错排列，只保留能解释证据的机器；两台都能解释
    时全部保留；
  * 浮点精度：`float` 距离经 `Fraction` 精确运算，判定与复算自洽。
* `test_verification.py`：每个返回解都通过独立复核；篡改步数、篡改步距、
  伪造行号都会被复核标记；500 事件/双机/5 标记的较大合成包在 5 秒内完成且
  真相解被枚举并复核通过。
* `test_loader.py`：累计步数与 `step_delta`（含负增量回退）两种加载形式、
  混用拒绝、JSON 往返序列化。

## 边界与已知限制

* 距离与步距用 `Fraction` 精确处理；`float` 字面量（如 `0.1`）的二进制近似
  在做**精确边界**断言时可能与分数真值有极微差异，测试因此对区间端点留出
  余量，库本身的相容判定是精确的。
* 纯相对距离在数学上平移不变：若证据不含任何绝对锚点，整组标记在会话内
  平移得到的多个解都会被如实保留（这是“保留所有能解释证据的会话”的预期
  行为），由调查员结合裁剪边界等外部信息取舍。
* 枚举复杂度随标记数与可行事件数组合增长；区间交剪枝面向取证场景的小规模
  标记集设计，超大标记集需额外聚合策略，当前未实现。
