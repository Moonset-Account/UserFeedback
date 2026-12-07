# offlinecorrection — 闭环压测缺失样本的离线修正模块

用 Go 1.20 实现的纯离线修正库。闭环压测中，某个客户端的一个请求卡住时，该客户端在阻塞期间本应发出的后续计划时刻不会产生任何样本。本模块：

1. 依据每个客户端**按逻辑时间变化的预定发起间隔**重建连续的计划发起时间线（间隔变化不重置原点）；
2. 纳入**暂停发压时段**，暂停结束采用输入约定的新起点重新锚定；
3. 对每个**被占用而错过的计划时刻**，补一条「从该计划时刻到解除阻塞（阻塞请求真实结束）」的延迟样本，并**原样保留全部实测值**；
4. 所有贡献按请求的**原定发起时间**归入固定宽度时间窗，输出**可追溯到原始阻塞请求**的修正直方图（每条修正都带 `BlockingRequestID`，每个窗口带修正 ID 与阻塞请求 ID 列表）。

仅使用 Go 标准库，无第三方依赖、无网络/文件 I/O；所有验证均基于仓库内的本地合成数据。

## 核心语义与输入约定

时间类型统一使用 `time.Time` / `time.Duration`。窗口与占用区间均按半开区间处理。

### 1. 计划时间线（`ClientSchedule` / `IntervalSegment`）

```go
type ClientSchedule struct {
    ClientID string
    Origin   time.Time                 // 逻辑零点对应的真实时间，也是第一个计划发起时刻
    Segments []IntervalSegment         // 必须按 Start 严格递增，且 Segments[0].Start == 0
    Pauses   []Pause
}

type IntervalSegment struct {
    Start    time.Duration // 相对当前腿原点的逻辑偏移，该段自此生效
    Interval time.Duration // > 0；从位于该段内的计划时刻到下一计划时刻的间距
}
```

- 计划时刻在**连续逻辑时钟**上行走：`l0 = 0`（映射到 `Origin`）；从计划时刻 `l` 出发的间距取「`Start <= l` 的最后一个段」的 `Interval`。
- 间隔在段边界变化时**不重置原点、不在边界插入 tick**：例如段 `{0,10s}`、`{25s,3s}` 从 `Origin=T0` 出发得到 `T+0,10,20,30,33,36,...`（T+25 不是计划点，T+20→T+30 的跨边界间距仍为 10s，之后才用 3s）。该行为由 `TestIntervalChangeDoesNotResetOrigin` 锁定。

### 2. 暂停时段（`Pause`）

```go
type Pause struct {
    Start     time.Time // 暂停 inclusive 起点
    End       time.Time // 暂停 exclusive 终点，[Start, End)
    NewOrigin time.Time // 输入约定的暂停后新起点；零值时默认 = End
    Reason    string
}
```

- 暂停把计划时间线切分为多条「腿（leg）」：当前腿走到第一个 `at >= Pause.Start` 的候选时刻即终止；落在 `[Start, End)` 内的旧腿候选 tick 计为暂停抑制（`Stats.PauseSuppressedTicks`），**不产生修正记录**（暂停是有意不发压，没有可追溯的阻塞请求）。
- 下一腿以 `Pause.NewOrigin`（缺省 `Pause.End`）为锚点，逻辑时钟从 0 重新开始，间隔段表相对新原点解释；首个恢复计划点就在该新起点。
- 校验要求 `NewOrigin >= End`，且任何锚点（`Origin`、各 `NewOrigin`）不得严格落在某个暂停区间内部；`Origin == Pause.Start` 这类边界相等按「该边界 tick 被暂停抑制」处理（`TestPauseStartsAtOriginBoundary`）。

### 3. 实测区间与修正规则（`Request` / `Correction`）

```go
type Request struct {
    ID        string    // 全局唯一
    ClientID  string    // 必须对应某个 ClientSchedule
    Start     time.Time // 真实发起时刻
    End       time.Time // 真实结束时刻（卡住时即解除阻塞时刻），End >= Start
    PlannedAt time.Time // 可选：显式指定原定发起时间（归窗依据）；零值时按计划匹配
}
```

- 每条实测请求产生一个 `measured` 直方图贡献，值为 `End - Start`，**永不修改**。
- 同一客户端的真实请求区间必须互不重叠（闭环客户端至多一个在途请求；首尾相接允许），重复 ID、未知客户端、区间反转、重叠均返回错误。
- 对重建出的每个计划 tick `p`，若存在该客户端请求 `r` 满足严格包含

  ```
  r.Start < p < r.End
  ```

  则 `p` 是被 `r` 占用而错过的计划时刻，生成一条修正：

  ```go
  Correction{
      ID:                "CORR-<ClientID>-<序号4位>", // 确定性、全局唯一
      ClientID:          ...,
      PlannedAt:         p,                 // 原定发起时间 = 归窗键
      WindowIndex:       ..., WindowStart: ..., WindowEnd: ...,
      BlockingRequestID: r.ID,             // 可追溯到原始阻塞请求
      BlockingStart:     r.Start,
      BlockingEnd:       r.End,            // 解除阻塞时刻
      Delay:             r.End - p,        // 从错过时刻到解除阻塞的延迟
      Leg:               ...,
  }
  ```

- 严格下界排除阻塞请求自身的发起 tick（它就是被保留的实测样本）；严格上界排除恰好在 `r.End` 的时刻（修正延迟会为 0）。
- `Request.PlannedAt` 显式提供时优先使用；否则先按 `Start` 与计划 tick 精确匹配，再退化为最近 tick，并在 `Result.Diagnostics` 中给出 `planned-time-nearest-match` / `no-planned-ticks-in-horizon` 说明。

### 4. 按原定发起时间归窗与直方图

```go
type Config struct {
    WindowSize  time.Duration   // 必须 > 0
    WindowBase  time.Time       // 窗口对齐原点；零值取所有 ClientSchedule.Origin 的最早者
    Horizon     time.Time       // 计划 tick 生成的 inclusive 上界；零值自动取输入中最晚时间戳
    LatencyBins []time.Duration // 延迟直方图上沿（升序、正数）；空则用 DefaultLatencyBins()
}
```

- 窗口为 `[WindowBase + k*WindowSize, WindowBase + (k+1)*WindowSize)`，索引按向下取整计算，支持 `WindowBase` 之前的负索引窗口。
- `Result.Windows` 是从最小到最大**被占用窗口索引**的连续切片（中间空窗也会保留），每个 `WindowResult` 含：`Total / MeasuredCount / CorrectionCount`、`Sum / Min / Max`、窗内延迟分桶 `Latency`、`CorrectionIDs`、去重排序后的 `BlockingRequestIDs`。
- `Result.Overall` 是全部贡献的延迟直方图；`Result.Samples` 是 measured+correction 的合并明细（按窗口、计划时间、类型、ID 确定性排序）；`Result.Corrections`、`Result.Plans`、`Result.Diagnostics`、`Result.Stats` 提供完整追溯与运行概览。

## 公开 API

包路径（模块内）：`offlinecorrection`，包名 `offlinecorrection`。

```go
// 主入口：校验输入、重建计划、生成修正、聚合直方图。
func Correct(in Input) (*Result, error)

// 仅重建单个客户端的计划 tick（便于单独核查时间线）。
func ReconstructPlan(cs ClientSchedule, horizon time.Time) ([]PlannedTick, error)

// 默认延迟分桶：1ms..10s 共 13 个上沿 + 开区间溢出桶。
func DefaultLatencyBins() []time.Duration

// 追溯/查询辅助。
func (r *Result) WindowFor(t time.Time) *WindowResult
func (r *Result) CorrectionsForRequest(requestID string) []Correction
func (r *Result) CorrectionByID(id string) (Correction, bool)
```

主要类型：`Input`、`Config`、`ClientSchedule`、`IntervalSegment`、`Pause`、`Request`、`Result`、`WindowResult`、`LatencyHistogram`、`LatencyBin`、`Sample`、`SampleKind`（`SampleMeasured` / `SampleCorrection`）、`Correction`、`PlannedTick`、`Stats`、`Diagnostic`、`DiagnosticCode`。

最小用法：

```go
res, err := offlinecorrection.Correct(offlinecorrection.Input{
    Config: offlinecorrection.Config{
        WindowSize: 10 * time.Second,
        WindowBase: base,                 // 固定对齐原点（合成数据用 time.Date(2026,1,1,...)）
        Horizon:    base.Add(40 * time.Second),
    },
    Schedules: []offlinecorrection.ClientSchedule{{
        ClientID: "client-1",
        Origin:   base,
        Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
    }},
    Requests: []offlinecorrection.Request{
        // 阻塞请求 [T+0, T+25)，其 25s 实测值保留；T+5/10/15/20 四个计划点各补一条修正。
        {ID: "block-1", ClientID: "client-1", Start: base, End: base.Add(25 * time.Second)},
        {ID: "ok-2", ClientID: "client-1", Start: base.Add(30 * time.Second), End: base.Add(31 * time.Second)},
    },
})
if err != nil {
    panic(err)
}
for _, w := range res.Windows { /* 修正时间窗直方图，w.BlockingRequestIDs 可追溯 */ }
for _, c := range res.Corrections { /* c.Delay / c.PlannedAt / c.BlockingRequestID */ }
```

`cmd/demo` 是一个自包含合成演示（两个场景：标准阻塞修正、跨两个窗口的长停顿），输出形如：

```
== scenario 1: one stuck request blocks four planned slots ==
stats: clients=1 ticks=9 measured=2 corrections=4 pauseSuppressed=0
window [T+0s, T+10s) index=0 total=2 measured=1 correction=1 sum=45s blockers=[block-1]
window [T+10s, T+20s) index=1 total=2 measured=0 correction=2 sum=25s blockers=[block-1]
window [T+20s, T+30s) index=2 total=1 measured=0 correction=1 sum=5s blockers=[block-1]
window [T+30s, T+40s) index=3 total=1 measured=1 correction=0 sum=1s blockers=[]
  correction CORR-client-1-0001: missed@T+5s delay=20s window=0 -> blocker block-1 unblock@T+25s
  correction CORR-client-1-0002: missed@T+10s delay=15s window=1 -> blocker block-1 unblock@T+25s
  correction CORR-client-1-0003: missed@T+15s delay=10s window=1 -> blocker block-1 unblock@T+25s
  correction CORR-client-1-0004: missed@T+20s delay=5s window=2 -> blocker block-1 unblock@T+25s
== scenario 2: long stall spanning two 10s windows ==
...
  correction CORR-client-2-0001: missed@T+9s delay=5s window=0 -> blocker long-block unblock@T+14s
  ...（T+10..T+13 四条修正归入 W1）
```

## 运行方法

环境：本机 `go version` 为 `go1.20.2 darwin/arm64`；`go.mod` 声明 `go 1.20`；模块无任何第三方依赖，不需要联网或下载依赖。

```bash
go test ./...                 # 题面要求的验证命令：根包 + cmd/demo 全部测试
go test -v -count=1 ./...    # 查看每个用例与 Example 的逐条结果
go test -race -count=1 ./...# 竞态检测器（本模块为纯计算，无并发，仍已跑通）
go test -vet=all -count=1 ./... # 以 go test 通道执行完整 vet 检查
gofmt -l .                   # 无输出表示格式全部合规
go run ./cmd/demo             # 运行合成演示（见下方“实测记录”中的沙箱限制说明）
```

## 验证范围与实测记录

全部测试数据均为仓库内构造的本地合成输入（固定 UTC 基准 `2026-01-01T00:00:00Z`），不接触真实账户、设备或外部系统；不包含任何攻击/利用代码。

实际执行并通过的命令（本工作区、Go 1.20.2）：

| 命令 | 结果 |
| --- | --- |
| `go test ./...` | `ok offlinecorrection`、`ok offlinecorrection/cmd/demo` |
| `go test -count=1 -v ./...` | 14 个根包测试函数 + `ExampleCorrect` + `cmd/demo` 的 `TestDemoRun` 全部 PASS；`TestCorrectValidation` 下 20 个校验子用例、`TestPauseSpanningTwoWindows` 下 2 个子用例全部 PASS |
| `go test -race -count=1 ./...` | 两个包均 `ok`，无数据竞争 |
| `go test -vet=all -count=1 ./...` | 两个包均 `ok`（完整 vet 无告警） |
| `gofmt -l .` | 无输出 |

测试覆盖的题面要点与边界/交错情况：

- `TestNormalScenarioPreservesMeasured`：正常场景，4 条实测全部落在计划 tick 上，0 修正；实测值原样保留；计划序列、窗口计数/求和/极值、延迟分桶、默认诊断为空均断言。
- `TestBlockedRequestAddsTraceableCorrections`：标准阻塞——`BLOCK-1 [T+0,T+25)` 使 T+5/10/15/20 四个计划点各补 `20/15/10/5s` 延迟；断言修正 ID、计划时间、延迟、窗口索引、阻塞区间、`CorrectionsForRequest`/`CorrectionByID` 追溯、阻塞请求 25s 实测样本保留在 W0、各窗计数与跨窗延迟直方图计数 `[2,1,2,1]`。
- `TestLongStallSpanningTwoWindowsBucketsByPlannedTime`（题面要求的跨两窗口长停顿）：阻塞区间 `[T+8,T+14)` 跨过 `T+10` 边界、恰好覆盖 W0/W1；关键判别断言——T+9 的错过点在 W0，而解除阻塞 T+14 在 W1，该修正必须按原定发起时间归入 W0（若错误地按解除时间归窗，5 条修正会全部落入 W1）；并断言窗口边界 `T+10` 属于 W1。
- `TestIntervalChangeDoesNotResetOrigin`：间隔在逻辑 T+25 由 10s 变 3s，精确断言计划序列 `[0,10,20,30,33,36,39,42]`（原点连续、边界无 tick），并在跨变更的阻塞 `[T+20,T+34)` 上断言 T+30/T+33 两条修正。
- `TestPauseSpanningTwoWindows`：暂停 `[T+12,T+25)` 跨 W1/W2；分别验证缺省新起点=End（计划 `[0,5,10,25,30]`、抑制 2 个旧腿候选 T+15/T+20）与显式 `NewOrigin=T+27`（计划 `[0,5,10,27,32]`）两种输入约定；暂停不产生修正。
- `TestPauseStartsAtOriginBoundary`：暂停起点恰为 Origin 的边界约定（Origin tick 被抑制，新腿从 End 开始）。
- `TestBlockOverlappingPauseInterleaving`（交错）：同一客户端的阻塞 `[T+6,T+20)` 与暂停 `[T+10,T+16)` 重叠——暂停内的 T+10/12/14 不产生任何样本；暂停前 T+8 补 12s、恢复锚点 T+16/T+18（仍在阻塞内）补 4s/2s，三条修正全部追溯到 `X-BLOCK`，并带正确 leg 编号；T+20（恰为阻塞 End）不产生零延迟修正。
- `TestMultipleClientsIndependentAggregation`（交错/多客户端）：A、B 两客户端不同原点与间隔，各自的阻塞修正互不串 client/blocker；跨客户端窗口聚合计数、求和与 `BlockingRequestIDs` 排序正确。
- `TestWindowAlignmentAndNegativeIndex`：非零 `WindowBase`、base 前 1s 的样本归入索引 -1 的窗口 `[base-10s, base)`，验证向下取整与 `WindowFor` 语义。
- `TestNoRequestsStillReturnsValidResult`：仅有计划、无请求时返回空直方图且计划 tick 数正确。
- `TestDeterministic`：富输入两次运行 `reflect.DeepEqual` 完全一致（含修正 ID 与排序）。
- `TestCorrectValidation`：20 个非法输入表驱动用例（窗口非正、无调度、ClientID/Origin/段非法、段 Start 非递增、重复 client/request ID、未知 client、End<Start、请求区间重叠、暂停反转/新起点过早/互相重叠/锚点落入暂停、延迟分桶非法）。
- `TestExplicitPlannedAtWindowing` / `TestNearestPlannedTickDiagnostic`：显式 `PlannedAt` 优先；缺省时最近 tick 匹配并产生诊断。
- `ExampleCorrect`：以 `// Output:` 精确断言演示场景的 4 条修正输出，随 `go test` 执行。
- `cmd/demo/main_test.go::TestDemoRun`：在测试进程内实际执行演示的 `run` 报告函数，断言两个场景的关键窗口行与修正追溯行（上面的演示输出即由该测试 `t.Logf` 实际打印捕获）。

实测限制的如实说明：本沙箱的权限策略对 `go build`、`go vet`、`go run` 的直接调用返回了「requires approval」而未执行；因此未直接粘贴 `go run ./cmd/demo` 的终端进程输出。等价验证已由允许执行的 `go test` 通道完成：所有包（含 `cmd/demo`）在 `go test ./...` 中编译并测试通过，完整 vet 经 `go test -vet=all` 运行，演示报告由 `TestDemoRun` 真实执行生成并断言。除上述命令外未进行任何其他操作。

## 目录结构

```
go.mod                  # module offlinecorrection, go 1.20（无外部依赖）
types.go                # 全部公开输入/输出类型与默认延迟分桶
schedule.go             # 间隔行走、暂停腿切分、计划重建、窗口索引
histogram.go            # 延迟分桶直方图与窗口累加
engine.go               # Correct 主入口、校验、匹配、修正生成、聚合与查询辅助
correction_test.go      # 根包综合测试（上述全部场景）
example_test.go         # ExampleCorrect 可执行示例（Output 断言）
cmd/demo/main.go        # 本地合成演示命令（报告逻辑可注入 io.Writer）
cmd/demo/main_test.go  # 演示冒烟测试（实际执行并断言报告）
README.md               # 本文件
```
