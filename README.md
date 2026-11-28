# owdmeasure — 双端单向延迟测量模块

一个纯 Go（Go 1.20.2，无第三方依赖）的网络诊断测量库。输入两端各自的定宽
计数时钟、探测发送记录、单包/成组回包以及路径变更点，输出每个方向上相邻样本
的**单向延迟（OWD）变化范围**、**实际可用的测量段**与**分段独立基线**，并对
两个方向做**互证**，显式报告“单向各自成立、双向无法同时解释”的矛盾；缺少
基准时保留不确定性，绝不伪造确定值。

## 测量模型与关键约定

- 所有时间结果以**秒**表示，并统一使用闭区间 `Interval{Lower, Upper}` 承载
  不确定性（频率范围、回绕、重传、成组回包都会让区间变宽）。
- 每个时钟是宽度 1..64 位的定宽计数器，真实频率未知但恒定，落在
  `[FreqMin, FreqMax]`。秒值换算：`seconds = ticks / frequency`，区间端点
  分别用最大/最小频率取得。
- 两端时钟**各自独立回绕**。`unwrapForward` 以“真实间隔小于一个完整计数
  周期”为可观测前提，把原始计数值展开成不早于参考点的绝对 tick；64 位宽度
  无法消歧回绕，出现倒退时按结构错误拒绝并保留该样本为缺失，而不是猜测。
- 回包两类：
  - `Ack`：单序号确认。同一序号多条记录表示**重传**，真实接收时刻只知道
    落在这些时刻的最小包络内 → 样本标记 `ambiguous`。
  - `GroupAck`：连续序号的成组确认，`LoTick/HiTick` 是整组最早/最晚接收
    包络。逐成员施加 `max(全局下界, 该成员发送时刻)` 的钳制；发送晚于组上界
    的成员无法被该组确认，保持 `missing` 并记录结构错误。
- 相邻样本 OWD 之差 `d = OWD(j) - OWD(i)` 使未知时钟偏移相消，区间按
  `[Lj-Ui, Uj-Li]` 传播。仅当两个端点都已确认且处于**同一路径段**时该对才
  `Usable`；缺失样本或跨越路径变更点的对会带 `Reason` 标记为不可用。
- 路径变更点把探测切成多个段，每段独立给出最小 OWD 基线
  （`SegmentResult.Baseline`）；最后一段为开放段（`EndSeq = MaxUint64`）。
- 双向互证：设时钟 B 相对 A 的偏移为 C，则 A→B 延迟为 `span_ab + C`、
  B→A 为 `span_ba − C`，偏移在任何往返和中相消。
  - 非负约束给出 C 的可行带：`C ≥ max(−Lower_ab)`、`C ≤ min(Lower_ba)`。
  - 提供 `RTTWindow` 时，对两方向都确认的同一序号，检查 OWD 和区间能否装入
    窗口；装不下即产生 `Contradiction{Kind:"rtt_window"}`，并附人类可读原因：
    每个方向单独都合法，但不存在一个共同的偏移/时钟解释能同时满足两者。
  - 缺少基准（无 RTT 窗口，或只有一个方向有样本）时 `OffsetKnown=false`，
    `SharedOffset` 保留开放半直线，绝对 OWD 的不确定性被显式保留。

## 公开 API

入口类型见 `types.go`，核心入口函数：

| 符号 | 作用 |
| --- | --- |
| `AnalyzeSession(in SessionInput) Report` | 分析双向会话，返回逐方向结果、共享偏移可行带与双向矛盾 |
| `Clock / Transmit / Ack / GroupAck / PathChange` | 输入端结构 |
| `DirectionInput / SessionInput / RTTWindow` | 单方向与整段会话输入 |
| `Sample` | 单探测结果：质量（`exact/ambiguous/missing`）、OWD 区间、歧义来源、路径段号 |
| `PairVariation` | 相邻样本 OWD 变化区间及可用性/原因（`missing_sample`、`path_change`） |
| `SegmentResult` | 路径段：序号范围、成员、独立基线、可用相邻对 |
| `Contradiction` | 双向矛盾：种类、原因文字、两方向 OWD、相关 RTT 窗口 |
| `Report` | 总结果：`AB/BA` 方向结果、`SharedOffset`、`OffsetKnown`、`Contradictions`、`JointlyConsistent` |

质量常量：`QualityExact`、`QualityAmbiguous`、`QualityMissing`。
结构问题不 panic、不作为 Go error 中断分析，而是收集在
`DirectionResult.AnyError` 中，测量矛盾则是 `Report.Contradictions` 的一等
结果。

## 运行方法

```bash
go test ./...            # 运行全部测试
go test ./... -v         # 逐用例输出
go test ./... -race      # 竞态检测
go test ./... -cover     # 语句覆盖率（当前 99.6%）
```

仅使用标准库，不需要也不会安装任何外部依赖；不发起任何网络访问。

## 验证范围（本地合成数据）

测试全部基于本地构造的计数时间线，无真实目标、无网络、无凭据。共 19 个
测试函数：

正常与不确定性
- `TestNormalFrequencyUncertainty`：精确频率范围下 OWD 与相邻变化区间的端点
  数值、偏移相消、段基线。
- `TestTwoSidedOffsetBand`：两方向非负约束把共享偏移夹成有限带。
- `TestMissingBaselineKeepsUncertainty`：缺基准时偏移保持开放半直线，
  `OffsetKnown=false`。

回绕与位宽边界
- `TestIndependentWraps`：8 位计数器多次独立回绕后与无回绕绝对时间线一致。
- `TestWidth1Counter`：最窄 1 位计数器逐 tick 回绕。
- `TestWidth64NoWrap`：64 位宽度下倒退 tick 被拒绝而非误判回绕。
- `TestWrapNearOverflow`：32 位计数器在 `2^32` 附近跨越回绕的减法正确性。

重传 / 成组 / 缺失
- `TestRetransmissionAmbiguity`：重传包络放宽 OWD，相邻对仍可用且区间正确。
- `TestGroupAckEnvelope`：成组包络逐成员钳制；晚于组上界发送的成员保持缺失。
- `TestRetransmitThenGroupCombine`：两类证据叠加，两种歧义来源都被记录。
- `TestMissingSampleSplitsUsability`：缺失样本使其两侧相邻对不可用，段仍可
  从已确认样本得到基线。

路径变更与分段
- `TestPathChangeIndependentBaselines`：变更两侧独立基线，跨段对被排除。
- `TestMultiplePathChanges`：三段独立基线、开放末段、超出末探的变更点不产生
  空段。

双向互证与矛盾
- `TestCrossDirectionContradiction`：两方向 OWD 各自非负合法，但其最小往返和
  超出 RTT 窗口 → 显式矛盾；换成兼容窗口后矛盾消失。

交错综合与健壮性
- `TestInterleavedEverything`：两个不同频率/位宽时钟域内同时出现回绕、重传、
  成组确认、缺失探测与路径变更，断言质量、分段、可用性、非负区间与整体一致性。
- `TestStructuralValidation`、`TestDefensivePaths`、`TestNoReplies`、
  `TestInvalidFrequencyRange`：非法时钟、未知 ack、空/倒置成组区间、重复发送、
  64 位倒退、提前变更点、非法 RTT 窗口、完全无回包等降级路径。

## 已知建模限制（如实记录）

- 回绕展开依赖“相邻事件真实间隔小于一个计数周期”；超过一个周期的间隔在
  定宽计数器下原理上不可观测，代码不做猜测。
- 频率模型为区间内恒定值，未建模频率漂移（drift）；因此相邻变化区间只含
  静态频率不确定性，不含漂移项。
- RTT 互证按相同探测序号配对两方向样本；非对称配对不在当前范围内。
- 唯一未被测试覆盖的语句是 `unwrapForward` 中绝对 tick 接近
  `math.MaxUint64` 时的理论溢出保护分支，该分支在常规 64 位时间线下不可达，
  保留作为防御性判断。
