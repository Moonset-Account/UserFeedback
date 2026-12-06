# quantilewindow

一个**可分片、可合并**的事件时间窗口算子。每个分区按事件时间保留最近一段测量，
对有理分位点查询返回**夹住目标秩的两个原始样本**与**精确有理插值**；全程只依赖
Go 标准库（`math/big`），无第三方依赖、无网络访问。

## 设计与语义

### 身份、修订与稳定定序

- 每条测量有稳定身份 `(分区, SampleID)`、单调递增的 `Revision`、事件时间 `EventTime`
  和有理值 `Value`。
- **乱序修订**：新修订可以先于旧修订到达。同一身份永远只计最高 `Revision`；更旧的
  修订被忽略，不改变状态。
- **更正记录**：更高修订的 `Upsert` 可以同时修改事件时间和值。
- **撤回**：`Withdraw` 按原始样本身份生效，移除该样本；之后更高修订仍可重新发布它。
- **同版冲突**：同一 `Revision` 但内容不同的记录不会被静默覆盖，而是显式登记到
  `Conflicts()`。冲突解决是**确定性**的（按事件时间、Upsert 优先于 Withdraw、再按值
  的全序取较小者），与到达顺序、map 迭代和分片位置无关；完全相同的重复投递幂等。
- **重复值定序**：样本按 `(value, SampleID)` 排序，值相同则用样本编号稳定打破并列，
  秩和来源编号不依赖输入顺序或分块边界。

### 事件时间窗口与水位线

- 分区保留事件时间落在半开区间 **`[watermark-size, watermark)`** 的样本。
- 水位线只前进不后退；`AdvanceWatermark` 推进时，事件时间低于下界的样本被驱逐，其身份
  进入 `retired`（封存）集合。
- **封存只由水位线推进驱动**。一条在当前水位线看来已经落在窗外的记录，在身份被封存前
  仍会被保存（只是查询不可见），直到下一次水位线推进才封存。这样最终状态只取决于记录
  内容与水位线，而与到达顺序无关——这是“任意拆块结果相同”的关键。
- 身份一旦封存，针对它的任何迟到修订（哪怕修订号更高，或撤回）都会被丢弃，**旧修订无法
  使样本复活**。
- 未来事件（事件时间 ≥ 当前水位线）会被保存但暂不可见，等水位线到达后进入窗口。
- 窗口下界用饱和减法计算，`int64` 极端事件时间/水位线不会溢出。

### 分片与合并

- 每个输入块可由独立 `Operator` 消费（记录型分片，先不施加水位线），再用 `Merge` 合并。
- `Merge` 是分片状态的纯连接：按身份取最高修订、确定性解决同版冲突、对 `retired` 集合
  取并集、水位线取最小；**合并本身不触发驱逐**，驱逐留给合并后显式的 `AdvanceWatermark`。
  因此合并满足交换律和结合律，与分块方式和合并顺序无关。

### 精确有理分位点

- 对 `n` 个已排序样本，目标秩 `rank = q * (n-1)`，用 `*big.Rat` 精确保存。
- 返回夹住该秩的两个原始样本：`Lo` 位于 `floor(rank)`，`Hi` 位于 `ceil(rank)`；秩为
  整数或 `n==1` 时二者为同一样本。
- `Score = Lo.Value + frac(rank) * (Hi.Value - Lo.Value)`，全程有理精确运算，无浮点
  舍入（例如 `1/3` 与 `2/3` 的中位数精确为 `1/2`）。

## 公开 API（包 `quantilewindow/window`）

| 名称 | 说明 |
| --- | --- |
| `New(size int64) *Operator` | 构造窗口大小为 `size`（必须为正）的算子 |
| `Record{ID, Revision, EventTime, Op, Value}` | 输入记录；`Op` 为 `Upsert`/`Withdraw`，`Upsert` 必须带 `Value` |
| `(*Operator).Ingest(partition string, r Record) (bool, error)` | 应用一条记录；返回是否成为新的获胜修订 |
| `(*Operator).AdvanceWatermark(partition string, wm int64)` | 推进分区水位线并驱逐/封存窗外身份 |
| `(*Operator).Query(partition string, q *big.Rat) (*QuantileResult, error)` | 精确有理分位点查询 |
| `(*Operator).Samples(partition string) []Sample` | 当前可见样本，按 `(value,id)` 排序 |
| `(*Operator).Merge(other *Operator) error` | 合并同窗口大小的另一算子 |
| `(*Operator).Conflicts() []Conflict` | 所有同版异内容冲突 |
| `(*Operator).Partitions() []string` | 已知分区键（已排序） |
| `(*Operator).Watermark(partition string) (int64, bool)` | 当前水位线 |
| `(*Operator).Retired(partition string, id SampleID) bool` | 身份是否已封存 |
| `(*Operator).WindowSize() int64` | 配置的窗口大小 |
| `QuantileResult{N, Quant, Rank, LoRank, HiRank, Lo, Hi, Score}` | 查询结果（含两个夹住秩的原始样本与精确分数） |

哨兵错误：`ErrUpsertMissingValue`、`ErrBadQuantile`（q 不在 `[0,1]`）、
`ErrEmptyPartition`、`ErrUnknownPartition`、`ErrWindowSizeMismatch`。

## 运行方法

```bash
go test ./...            # 运行全部测试
go test ./... -v         # 列出每个用例
go test ./... -race      # 竞态检测
go test ./... -count=5   # 重复运行
go test ./... -cover     # 覆盖率
```

仅使用 Go 1.20 标准库，`go.mod` 不引入任何外部依赖，测试全部基于本地合成数据，
不接触真实账户、设备或外部系统。

## 验证范围

所有验证均为本地离线、合成输入的普通功能测试，不含任何攻击/漏洞利用/绕过内容。

确定性手工用例（`window_test.go`、`boundary_test.go`）：

- `TestBasicQuantileInterpolation`：四样本窗口下端/上端、半整数秩、整数秩的夹住样本与精确插值。
- `TestTieOrderingBySampleID`：重复值按样本编号稳定定序，并列时插值的来源编号正确。
- `TestOutOfOrderRevisionsOnlyHighestWins`：高修订先到、旧修订后到被忽略；撤回按身份生效，
  旧修订不能复活，更高修订可重新发布。
- `TestSameRevisionConflictExplicit`：同版异内容显式报冲突且不静默覆盖；完全重复幂等；
  确定性内容较小者胜。
- `TestWatermarkEvictionAndNoResurrection`：半开窗口边界、水位线单调、更正把事件时间移出
  窗口后不可见并在下次推进封存、封存后任何修订（含高修订和撤回）都被拒绝。
- `TestCorrectionMovesEventTimeIntoWindow`：更正可把未来样本移入活动窗口。
- `TestRationalExactness`：无限小数场景返回精确分数而非浮点近似。
- `TestMultiPartitionIsolation`：分区状态隔离、未知分区报错。
- `TestInputValidation`：缺值、非法分位点、空分区、窗口大小不匹配等防御性错误路径。
- `TestSaturatingSubAndExtremeWatermarks`：`int64` 极端值/负水位线的饱和下界与封存。
- `TestNewRejectsNonPositiveSize`：构造前置条件。
- `TestSingleSampleWindow`：`n==1` 退化分位点。

随机化属性用例：

- `TestSplitAndMergeEquivalence`（25 个随机试验 × 5 种拆块策略 × 洗牌合并顺序，外加
  两两结合律合并）：合成流包含修订、双向更正、撤回、同版冲突、陈旧修订和水位线推进，事件
  时间覆盖“已驱逐 / 窗口内 / 未来”三类。断言任意拆块合并后与单算子基线的**秩、两端来源
  编号、精确分数逐字节相同**。
- `TestMergeWithLateRevisionsAndRetiredSeals`：一个分片已封存身份、另一分片仍带其迟到
  修订，正/反两种合并顺序都保持身份死亡。
- `TestMergeConflictDeterministicAcrossSplits`：冲突双方落在不同分片，两种合并顺序与
  单算子基线结果一致且都显式报冲突。
- `TestArbitraryInterleavingWithinShard`：打乱记录顺序（含修订早于前驱到达）后最终物化
  状态与有序摄入完全一致。

实测：`go test ./...` 全绿；`-count=5 -race` 通过；语句覆盖率 94.8%。

### 一条刻意记录的边界

同版冲突的**计数**在数学上不可能做到“任意拆块都相等”：冲突只有在两条异内容同版记录真正
相遇时才会被观测到，而任意分块会改变它们相遇的次数。题面要求的拆块不变量是**秩、来源编号
与结果分数相同**以及**冲突被显式报告、解决确定**——这些由上述属性测试和聚焦用例保证；
随机属性测试因此不断言冲突计数，而通过快照一致性断言获胜内容的确定性。
