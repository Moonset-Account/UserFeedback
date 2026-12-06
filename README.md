# readahead — 容器启动预读与淘汰规划器

使用 Go 1.20.2 实现的本地、无第三方依赖包。输入最多 12 个有序触页事件，输出使**累计阻塞时间最短**的同层连续段预读、缓存淘汰和每次触页等待区间。

## 1. 模型与时间约定

- `PageLocation.Offset` 是层内**页序号**（从 0 开始），不是字节偏移；若原始数据是字节偏移，调用方先除以页大小。
- 所有时间字段都是 `time.Duration`（Go 中为纳秒）。测试用 `ms(n)` 构造毫秒。
- `TouchEvent.ComputationGap` 表示**该触页完成之后、下一个触页之前**的确定性计算间隙；最后一个事件的 gap 不使用。
- 初始缓存默认为空；`Input.InitialCache` 仅用于暖缓存测试或扩展场景。
- 一个读段由同一 `Layer` 上的闭区间 `[StartOffset, EndOffset]` 构成，页数为
  `EndOffset-StartOffset+1`，费用为
  `FixedLatency + PageCount * PerPageLatency`。
- 读通道只有一个：返回的读操作按开始时间排序后互不重叠；零时长边界允许首尾相接。
- 读段完成后，段内所有坐标页进入缓存；若超过 `MaxResidentPages`，搜索枚举所有满足容量的最小淘汰集合。
- 等待时刻按以下语义计算：
  - 触页时页面已驻留：不产生等待。
  - 页面缺失且通道空闲：在读段开始的触页时刻开始等待，在读段完成时刻结束。
  - 已有在读段且该段包含目标页：等待从**触页到达时刻**开始，而不是从预读读段发起时刻开始，到该读段完成结束。
  - 已有不包含目标页的在读段：先等当前读段完成，再立即发起包含目标页的读段；等待区间覆盖两段时间。
  - 计算间隙中可以连续发起多个读段；读段可以跨越下一个触页时刻，此时其剩余时间计入下一次等待。

## 2. 公开 API

入口函数：

```go
func Solve(in Input) (*Result, error)
```

主要输入类型：

```go
type Input struct {
    Pages        map[PageID]PageLocation
    Trace        []TouchEvent
    Config       Config
    InitialCache []PageID // 可选
}

type TouchEvent struct {
    Page           PageID
    ComputationGap time.Duration
}

type PageLocation struct {
    Layer  Layer
    Offset int64
}

type Config struct {
    FixedLatency       time.Duration
    PerPageLatency     time.Duration
    MaxResidentPages   int
}
```

主要输出类型：

```go
type Result struct {
    Reads         []ScheduledRead // 已按开始时间排序并编号
    Waits         []WaitInterval  // 每个缺失触页事件的实际等待区间
    Evictions     []Eviction      // 淘汰时刻与被淘汰页坐标
    TotalBlocking time.Duration   // 所有 WaitInterval.Duration 之和
    FinishTime    time.Duration   // 最后一次触页实际完成时刻
    EventCount    int
    ReadCount     int
}

type WaitInterval struct {
    EventIndex int
    Page       PageID
    Start      time.Duration
    End        time.Duration
    Duration   time.Duration
    Reason     string
}

type ScheduledRead struct {
    Sequence       int
    Layer          Layer
    StartOffset    int64
    EndOffset      int64
    PageCount      int
    Start, End     time.Duration
    Duration       time.Duration
    Cost           time.Duration
    Kind           string // "on-demand" 或 "read-ahead"
}

type Eviction struct {
    At    time.Duration
    Pages []PageLocation
    Count int
}
```

导出错误包括 `ErrInvalidInput`、`ErrTooManyEvents` 和 `ErrNoPlan`；事件数上限为常量 `MaxTraceEvents = 12`。

## 3. 运行方法

在本目录执行：

```bash
go test ./... -count=1
```

查看每个合成场景的详细输出：

```bash
go test ./... -count=1 -v
```

只运行核心场景：

```bash
go test ./... -count=1 -run 'TestSingle|TestContiguous|TestCrossLayer|TestCache|TestCapacity|TestMultiple' -v
```

运行 12 事件基准（只测量一次求解）：

```bash
go test -bench BenchmarkSolveTwelveConsecutive -benchtime=1x -run '^$' .
```

包只使用 Go 标准库，`go.mod` 声明 `go 1.20`，不需要联网或安装依赖。

## 4. 使用示例

```go
package main

import (
    "fmt"
    "time"

    "readahead"
)

func main() {
    in := readahead.Input{
        Pages: map[readahead.PageID]readahead.PageLocation{
            "a": {Layer: "rootfs", Offset: 0},
            "b": {Layer: "rootfs", Offset: 2}, // offset 1 是可搭车的间隙页
        },
        Trace: []readahead.TouchEvent{
            {Page: "a", ComputationGap: 11 * time.Millisecond},
            {Page: "b"},
        },
        Config: readahead.Config{
            FixedLatency:     10 * time.Millisecond,
            PerPageLatency:  1 * time.Millisecond,
            MaxResidentPages: 4,
        },
    }

    plan, err := readahead.Solve(in)
    if err != nil {
        panic(err)
    }

    fmt.Println("total blocking:", plan.TotalBlocking)
    for _, w := range plan.Waits {
        fmt.Printf("event %d page %s wait [%v, %v] (%v)\n",
            w.EventIndex, w.Page, w.Start, w.End, w.Duration)
    }
    for _, r := range plan.Reads {
        fmt.Printf("read #%d %s pages [%d,%d] at [%v,%v] kind=%s\n",
            r.Sequence, r.Layer, r.StartOffset, r.EndOffset,
            r.Start, r.End, r.Kind)
    }
}
```

## 5. 求解方法

1. 校验事件数、页表、非负延迟/间隙、偏移和缓存上限。
2. 为每个层收集触页偏移，生成所有以触页偏移为端点的连续区间。最优段不需要延伸到最外侧触页之外；最多 12 个事件时候选段不超过 78 个。页数超过缓存上限的段直接排除。
3. 使用 Dijkstra 在事件驱动状态图上搜索：
   - 触页状态：事件序号、名义到达时刻、缓存集合、当前在读段；
   - 间隙规划状态：事件序号、通道空闲时刻、下一触页截止时刻、缓存集合；
   - 动作包括停止预读、选择一个候选段、完成在读段并枚举淘汰集合。
4. 边权是该动作造成的新增触页阻塞；Dijkstra 第一次到达终态即得到最小累计阻塞。父指针重建完整读/等待/淘汰序列。
5. 测试中的独立回放器重新计算读费用、通道不重叠、缓存容量、等待起点/终点、总阻塞和 `FinishTime`。

该搜索是精确穷举，不是启发式近似；状态数随候选段、缓存集合和时间标签增长，但题目把触页事件限制为 12，并使用小规模合成缓存参数。

## 6. 已验证的本地合成范围

所有测试数据均为仓库内构造的合成输入，不访问真实容器、账户、设备或网络。

| 测试 | 验证内容 |
| --- | --- |
| `TestSinglePageBlocksForOneSegmentCost` | 单页、固定延迟+逐页费用、等待 `[0,11ms]` |
| `TestContiguousGapBundleTradeoff` | 同层稀疏偏移搭车间隙页；长间隙单独预读、间隙恰好等于读耗时、差 1 tick 残留等待、零间隙整段捆绑 |
| `TestCrossLayerPrefetchOverlapReturnsActualWaitBounds` | 跨层不能捆绑；预读读段在间隙发起并跨越下一触页；等待从触页时刻 `16ms` 到读完成 `22ms`，而读在 `11ms` 已开始 |
| `TestMultipleReadAheadsSerializeInOneGap` | 同一计算间隙内两个预读串行执行，通道不重叠 |
| `TestCacheCapacityOneDrivesEvictionAndRefetch` | 容量 1、重复触页、淘汰后重新读入和淘汰时刻 |
| `TestCapacityTwoBundleAndVictimChoice` | 容量 2、连续三页、捆绑与单页选择、强制淘汰 |
| `TestCapacityThreeAllowsFullContiguousBundle` | 容量足够时 `[0,4]` 五页段一次覆盖三个触页 |
| `TestWarmInitialCacheIsHitAtTimeZero` | 可选初始缓存命中 |
| `TestEmptyTraceReturnsEmptyPlan` | 零事件边界 |
| `TestInputValidationBoundaries` | 13 事件拒绝、缺页、零容量、负参数、未知初始缓存、初始缓存超容量 |
| `TestTwelveConsecutivePagesAllResidentFindsBundle` | 恰好 12 事件；最优为一个 12 页段，阻塞 13ms |
| `TestTwelveEventsSmallCacheWithGapsRemainsValid` | 12 事件、容量 3、交替间隙下的完整时间线校验 |
| `TestTwelveCrossLayerEvents` | 12 个不同层、12 个单页读 |
| `TestDeterministicRandomSyntheticPlansAreValidAndBound` | 24 个固定种子的随机小规模输入；每个结果通过独立时间线校验，且不劣于朴素逐事件单页上界 |
| `ExampleSolve` | 编译并校验 README 中的公开 API 示例及其确定性输出 |

测试辅助函数 `assertValidPlan` 会实际重放结果，而不是只检查求解器返回值；因此断言覆盖读费用公式、读通道串行、缓存上限、淘汰记录、每个等待区间与轨迹/gap 的一致性以及总阻塞求和。

## 7. 实测环境

- Go：`go version go1.20.2 darwin/arm64`
- 平台：macOS Darwin 27.0.0 / arm64
- 依赖：仅 Go 标准库
- 已执行 `gofmt -l .`：无未格式化文件。
- 完整测试命令与结果以当前工作区实际运行为准；12 事件连续页压力用例在本机约 2.7s 完成，缓存容量 3 的 12 事件用例约 0.9s。
