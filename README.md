# clocksync — 双向授时样本合成与可行时钟模型求解

机房设备时钟同步库的一个独立 Go 包：把主机/从机的四个时刻与交换设备稍后
补发的两个方向驻留修正，按**轮号 + 方向**配齐成逐轮样本；容忍乱序、跨轮
交错与重复回执；在“双方时钟线性、主机为基准、从机频率落在给定有理区间、
扣除驻留后同轮两向线路传播时间相等且非负”的约束下，用多轮数据求可行的
频率与偏移，并给出指定从机读数对应的**主机时间精确范围**。材料不相容时
返回结构化错误并点名所有冲突轮次，**绝不静默丢弃最差的一轮**。

- 语言/工具链：Go 1.20.2（`go.mod` 声明 `go 1.20`），仅使用标准库
  （`math/big`、`sync`、`sort`、`errors` 等），**无任何第三方依赖、无需联网**。
- 包名/模块名：`clocksync`（仓库根目录即包目录，`import "clocksync"`）。

---

## 1. 数学模型与符号约定

所有时间戳/修正均为 `int64`，文档与合成数据以纳秒为单位；求解内部一律使用
`math/big.Rat` 精确有理数，不做浮点拟合、不设容差。

主机时钟是基准：主机读数即主机时间 `h`。从机时钟相对主机为线性：

```
S(h) = f * h + o
```

其中 `f > 0` 是从机相对主机的频率比（`f=1` 即同频；`10001/10000` 即
+100 ppm），`o` 是截距偏移（主机时间 0 时的从机读数）。`f` 必须落在调用方
给定的闭有理区间 `[FMin, FMax]`（端点严格为正）。

第 `r` 轮的六个量：

| 符号 | 字段 | 含义 | 时钟域/方向 |
|---|---|---|---|
| `T1` | `Sample.T1` / `FieldMasterSend` | 主机发送时刻 | 主机，前向（主机→从机）起点 |
| `T2` | `Sample.T2` / `FieldSlaveReceive` | 从机接收时刻 | 从机，前向终点 |
| `T3` | `Sample.T3` / `FieldSlaveSend` | 从机发送时刻 | 从机，后向（从机→主机）起点 |
| `T4` | `Sample.T4` / `FieldMasterReceive` | 主机接收时刻 | 主机，后向终点 |
| `Cf` | `Sample.Cf` / `FieldForwardResidence` | 前向驻留修正 | 交换机，前向 |
| `Cb` | `Sample.Cb` / `FieldBackwardResidence` | 后向驻留修正 | 交换机，后向 |

设同轮两向相等的线路传播时间为 `p_r ≥ 0`，则时间线方程为：

```
T2 = f*(T1 + Cf + p_r) + o
T3 = f*(T4 - Cb - p_r) + o
```

消去 `p_r`，得到每轮对全局 `(f, o)` 的精确约束：

```
H_r = (T1 + T4 + Cf - Cb) / 2      // 修正后的主机中点
Q_r = (T2 + T3) / 2                 // 从机中点读数
Q_r = f * H_r + o                   // 所有轮的 (H_r, Q_r) 必须共线

L_r = (T4 - T1) - (Cf + Cb)
X_r = T2 - T3
p_r = (f*L_r + X_r) / (2 f) ≥ 0  ⇔  f*L_r + X_r ≥ 0   (因 f>0)
```

求解规则：

1. 至少两个 `H_r` 不同的轮次把频率唯一钉死为
   `f = (Q_i - Q_0)/(H_i - H_0)`；所有轮算出的 `f` 必须精确相等，且
   `o = Q_0 - f H_0` 必须满足全部轮方程。
2. 钉出的 `f` 必须在给定频率区间内；逐轮检查 `p_r ≥ 0`。
3. 若所有 `H_r` 相同（单轮，或多轮恰有同一修正中点），频率保留为区间：
   以 `[FMin,FMax]` 为初值，用每轮 `f*L_r + X_r ≥ 0` 的有理半平面收紧
   （`L>0` 给下界、`L<0` 给上界、`L=0` 时要求 `X≥0`），交集为空即不相容。
4. 可行集统一表示为 `o(f) = OffsetIntercept + OffsetSlope*f`、
   `f ∈ [FreqLo, FreqHi]`。指定从机读数 `s` 对应的主机时间：

   ```
   h(f) = (s - o(f)) / f = (s - OffsetIntercept)/f - OffsetSlope
   ```

   `h(f)` 在 `f>0` 上单调，故 `[FreqLo,FreqHi]` 两端点给出精确主机时间
   范围；频率被钉死时范围退化为单点（`Min == Max`）。

---

## 2. 目录结构

```
go.mod              模块 clocksync，go 1.20，无 require
README.md           本文件
types.go            领域类型、Field/Direction、FrequencyRange、TimeRange、有理构造器
errors.go           冲突码、IncompatibleError、ReceiptConflictError、哨兵错误
collector.go        乱序/交错/重复回执收集器、按轮配齐、样本去重与合并
solve.go            精确有理求解器、可行 Model、主机时间范围映射、一站式入口
collector_test.go   收集器、交错、重复、冲突值、迟到修正、并发测试
solve_test.go       本地合成数据生成器与求解/边界/不相容断言
example_test.go     可运行示例（go test 会校验其 Output）
```

---

## 3. 运行方法

在本工作区根目录（含 `go.mod`）执行：

```bash
go test ./... -count=1          # 运行全部测试（本库无外部依赖）
go test ./... -count=1 -v      # 逐条查看 20 个测试 + 2 个 Example 的结果
go test ./... -count=1 -race   # 竞态检测（Collector 并发测试）
gofmt -l .                      # 应为空；格式不达标时 gofmt -w .
go test ./... -count=1 -vet=all # 全部 vet 分析器
```

不需要 `go get`、不需要网络、不需要任何环境变量（使用默认 `GOCACHE` 即可）。

---

## 4. 公开 API 速览

### 4.1 回执与样本

```go
type Field int
const (
    FieldMasterSend          Field = 1 // T1
    FieldSlaveReceive        Field = 2 // T2
    FieldSlaveSend           Field = 3 // T3
    FieldMasterReceive       Field = 4 // T4
    FieldForwardResidence    Field = 5 // Cf
    FieldBackwardResidence   Field = 6 // Cb
)
func (f Field) String() string          // 稳定机器名，如 "master_send_T1"
func (f Field) Direction() Direction     // DirectionForward / DirectionBackward
func (f Field) Valid() bool
func AllFields() []Field

type Direction int
const ( DirectionForward Direction = 1; DirectionBackward Direction = 2 )
func (d Direction) String() string

type Receipt struct {
    Round int64
    Field Field
    Value int64 // 时间戳读数(ns) 或驻留修正(ns，带符号)
}

type Sample struct {
    Round int64
    T1, T2, T3, T4 int64
    Cf, Cb         int64
}
func (s Sample) Receipts() []Receipt
```

### 4.2 收集器（合成阶段）

```go
c := clocksync.NewCollector()
err := c.Add(clocksync.Receipt{Round: 1, Field: clocksync.FieldMasterSend, Value: 1000})
err = c.AddAll(receipts)                 // 按切片顺序摄入，遇首个错误停止

samples := c.Samples()                   // 所有六槽齐全的轮，按 Round 升序，每轮一个
s, ok   := c.Sample(round)               // 取单个完整轮
pending := c.PendingRounds()             // 已出现但未配齐的轮号（升序）
missing := c.MissingFields(round)        // 该轮缺失的 Field（规范顺序）
stats   := c.Stats()                     // Receipts/Duplicates/Rounds/Complete/Pending

// 包级便捷函数
samples, err := clocksync.Synthesize(receipts)        // 新收集器 + 返回完整样本
merged, err  := clocksync.MergeSamples(sampleSlice)   // 样本级按轮去重/冲突检测
```

去重语义：同一 `(Round, Field)` 再次到达且 `Value` 相同 → 计为
`Stats.Duplicates`，不产生新样本；值不同 → 返回
`*clocksync.ReceiptConflictError`（含轮号、字段、旧值、新值），且**不覆盖**
已存值；未知 `Field` 返回 `clocksync.ErrInvalidField`。`Collector` 内部带
互斥锁，可并发 `Add`。

### 4.3 频率区间（有理）

```go
fr, err := clocksync.NewFrequencyRange(
    clocksync.Rat(9999, 10000),   // Min = 0.9999 (-100 ppm)
    clocksync.Rat(10001, 10000))  // Max = 1.0001 (+100 ppm)
// 或按 ppm 构造（区间围绕标称频率 1）：
fr = clocksync.MustPPMFrequencyRange(-100, 100)
fr, err = clocksync.PPMFrequencyRange(-100, 100)
// 校验：端点非 nil、Min>0、Min<=Max，否则 errors.Is(err, clocksync.ErrInvalidFrequencyRange)
```

### 4.4 求解与主机时间范围

```go
model, err := clocksync.Solve(samples, fr)
// 一站式：摄入回执 -> 要求所有出现的轮配齐 -> Solve
model, err = clocksync.SynthesizeAndSolve(receipts, fr)

model.Unique                       // 频率是否被多轮钉死（FreqLo == FreqHi）
f, o, ok := model.UniquePoint()    // 唯一 (f,o)；非退化段时 ok=false
fb := model.FrequencyBounds()      // TimeRange{Min,Max *big.Rat} 可行频率
ob := model.OffsetBounds()         // 可行偏移范围
model.OffsetAt(f)                  // o(f) = Intercept + Slope*f
model.HostTimeRange(slaveRat)      // *big.Rat 从机读数 -> 主机时间精确范围
model.HostTimeRangeNS(slaveInt64)  // int64 读数便捷封装（端点仍为有理）
model.HostTimeAt(slaveReading, f) // 指定频率下的单点映射
model.PropagationAt(round, f)      // 某轮在候选 f 下的 p_r(f)
model.Rounds[i].H, .Q, .L, .X     // 每轮精确中间量
model.Rounds[i].Propagation        // 唯一模型下的 p_r；段模型为 nil，用 PropagationAt
```

`TimeRange` 提供：

```go
tr.Min, tr.Max *big.Rat
minF, maxF := tr.Float64Bounds()              // 仅用于日志/展示
floorLo, ceilHi, ok := tr.Int64Envelope()     // (floor(Min), ceil(Max)) 的 int64 整数包络
```

### 4.5 不相容错误

```go
var inc *clocksync.IncompatibleError
if errors.As(err, &inc) {            // 且 errors.Is(err, clocksync.ErrIncompatible)
    for _, c := range inc.Reasons {  // 汇总全部冲突，不丢轮
        _ = c.Code                   // ConflictCollinearity / ConflictFrequency /
                                     // ConflictPropagation / ConflictBounds /
                                     // ConflictDuplicateRound
        _ = c.Round                  // 责任轮号；全局冲突为 0
        _ = c.Message                // 含精确有理数值
    }
    inc.HasRound(3)                  // 是否点名某轮
    inc.Codes()                      // 出现的冲突码
}
```

其他哨兵错误：`ErrNoSamples`（空样本集）、`ErrInvalidFrequencyRange`、
`ErrInvalidField`。重复回执值冲突是独立的 `*ReceiptConflictError`。

### 4.6 最小端到端示例

```go
receipts := []clocksync.Receipt{ /* 任意顺序的六槽回执，可含重复 */ }
fr := clocksync.MustPPMFrequencyRange(-100, 100)
model, err := clocksync.SynthesizeAndSolve(receipts, fr)
if err != nil {
    var inc *clocksync.IncompatibleError
    if errors.As(err, &inc) {
        // 材料不相容：inc.Reasons 点名所有问题轮，调用方不应自行删轮拟合
        log.Fatal(inc)
    }
    log.Fatal(err)
}
f, o, _ := model.UniquePoint()
rng := model.HostTimeRangeNS(someSlaveReading)
fmt.Printf("f=%s o=%s host range=[%s, %s]\n",
    f.RatString(), o.RatString(), rng.Min.RatString(), rng.Max.RatString())
```

可运行的完整示例见 `example_test.go`（`ExampleCollector`、`ExampleSolve`，
其 `// Output:` 由 `go test` 实际校验）。

---

## 5. 验证范围与实测证据

以下结果均在本工作区由本人实际执行得到（环境：macOS Darwin 27.0.0 /
darwin-arm64，`go version go1.20.2 darwin/arm64`；离线、无第三方依赖）。

| 命令 | 实测结果 |
|---|---|
| `gofmt -l .` | 无输出（全部文件格式合规） |
| `go test ./... -count=1` | `ok  clocksync  0.403s`（最终代码） |
| `go test ./... -count=1 -v` | 20 个 `Test*` 全部 `PASS`，2 个 `Example*` 全部 `PASS` |
| `go test ./... -count=1 -race` | `ok  clocksync  0.429s`（无数据竞争） |
| `go test ./... -count=1 -vet=all` | `ok  clocksync  0.230s`（全部 vet 分析器通过） |

测试全部使用**本地确定性合成数据**（`solve_test.go` 的 `synthRound` 按
`S(h)=f·h+o` 反推：取前向到达主机时刻 `A=den·a`、后向从机发送主机时刻
`B=den·b`，保证有理频率下四个时刻仍为精确整数，且 `p` 由构造严格相等），
覆盖题面要求的正常场景、边界与交错：

**合成/配齐与交错去重**

- `TestCollectorAssemblesCompleteRound`：六槽配齐后逐字段等于原始 `Sample`。
- `TestCollectorOutOfOrderAndInterleaved`：3 轮 18 条回执按固定锯齿序交错
  到达、两向修正最后到达，结果按轮号 1/2/3 精确还原。
- `TestSynthesizeAndSolveEndToEndShuffled`：3 轮 18 条回执经
  `rand.NewSource(20261204)` 的 Fisher–Yates 洗牌并撒入 3 条重复，
  一站式恢复 `f=10001/10000`、`o=-10`。
- `TestCollectorDuplicateReceiptsProduceOneSample`：15 次 Add、9 次相同
  重复计数，只产出 1 个样本且内容不变；`ExampleCollector` 同样实测通过。
- `TestCollectorConflictingDuplicateValue`：同槽不同值返回
  `*ReceiptConflictError` 且旧值不被覆盖。
- `TestCollectorPendingAndMissingFields` /
  `TestSynthesizeAndSolveRejectsIncompleteRound`：修正迟到时轮次保持
  pending、不产生样本；缺槽的一站式入口报错并列出未配齐轮号。
- `TestSynthesizeConvenienceAndMerge`：包级 `Synthesize` 与
  `MergeSamples` 的相同重复折叠、同轮异样本冲突。
- `TestCollectorConcurrentAdds`：8 goroutine × 50 轮并发摄入 400 轮，
  `-race` 下通过。

**求解、边界与范围映射**

- `TestSolveRecoversRationalModelAcrossRounds`：3 轮、`f=10001/10000`
  （恰为 +100 ppm 区间上界）、`o=-50000`，含一轮 `p=0`；断言精确恢复
  `f`、`o`，每轮 `T2` 映射回构造的 `A`、`T3` 映射回 `B`（单点与范围
  端点一致），并核对每轮 `p`。
- `TestSolveLowerRateAtIntervalEdge`：`f=9999/10000`（−100 ppm 下界）
  被接受并精确恢复。
- `TestSolveSingleRoundProducesFrequencySegmentAndRange`：手算精确场景
  （`H=Q=100, L=10, X=0`，区间 `[1/2,3/2]`）断言可行频率段、偏移段
  `[-50,50]`，以及从机读数 200/100/0/150 的主机时间范围分别为
  `[500/3,300]`、`[100,100]`、`[-100,100/3]`、`[400/3,200]`；
  `Int64Envelope` 与内部候选频率单调包含性均有断言。
- `TestSolvePropagationBoundsTrimFrequencySegment`：`f·L+X≥0` 把单轮
  频率段裁剪到 `[1,3/2]`（`L>0` 下界）与 `[1/2,1]`（`L<0` 上界），
  并校验对应范围端点；区间完全落在不可行侧时返回 `ConflictBounds`。

**不相容不得丢轮（题面硬性要求）**

- `TestSolveNegativePropagationNamesTheBadRound`：3 轮共线、第 3 轮构造
  `p=-7`；返回 `IncompatibleError`，含 `ConflictPropagation` 且点名
  `round 3`、消息带 `-7`，而 `p≥0` 的第 1、2 轮不被指控。
- `TestSolveCollinearityConflictKeepsAllRounds`：第 1、2 轮按 `f=1`
  合成、第 3 轮按 `f=2` 合成（输入故意乱序）；错误点名第 3 轮并给出
  竞争频率 `5/2` 与 `1`。
- `TestSolveParallelMidpointsSameHDifferentQ`：同 `H` 不同 `Q` 的平行
  中点触发 `ConflictCollinearity` 并点名第 2 轮。
- `TestSolveFrequencyOutsideIntervalIsIncompatible`：恢复频率
  `10001/10000` 超出 `[-50,+50] ppm` 区间，返回 `ConflictFrequency`。
- `TestSolveRejectsEmptyAndInvalidInputs`：空样本 `ErrNoSamples`；
  nil/非正/倒置频率区间均为 `ErrInvalidFrequencyRange`。

测试未覆盖（如实说明）：未对接真实交换机/真实时钟硬件，所有数据均为本地
合成；未做性能/压测基准；未实现 PTP/NTP 报文编解码（题面只要求样本合成
与可行模型求解）。

---

## 6. 设计取舍与防御性判断

- **精确有理而非最小二乘**：题面给出有理频率区间且要求“相等且非负”的
  硬约束，真实一致数据在精确算术下严格共线；因此求解器用 `big.Rat`
  判定等式与不等式，任何偏差都视为材料不相容并报错，而不是拟合后丢弃
  “最差一轮”。整数时间戳在生成一致合成数据时通过让主机事件时刻取分母
  倍数来保证；真实采集若存在量化噪声，应在上游先定义容差策略（本库不
  引入题面未规定的容差）。
- **全量冲突聚合**：`Solve` 扫描全部轮次并收集所有冲突到
  `IncompatibleError.Reasons`，调用方拿到的是完整材料诊断。
- **重复即幂等、冲突即拒绝**：相同回执重复只计数；同槽异值是数据完整性
  错误，不静默覆盖。
- **单位约定**：修正按与时间戳相同的时间单位（ns）作为时长直接参与
  加减；若交换机修正字段使用不同缩放，应由调用方先换算为 ns 再传入。
- 本库只实现题面规定的时钟同步合成与一致性防御判断，不包含任何报文攻击、
  利用或规避逻辑。
