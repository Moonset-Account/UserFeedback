# disccompare

`disccompare` 是一个仅使用 Go 标准库实现的音频盘读取比对模块。它比较两台光驱对同一张封存音频盘的按轨读取结果，枚举两台设备固定偏移范围内所有可行的偏移差，返回每个相容偏移差下经逐对声道验证的原盘区间，并在全局偏移差矛盾时定位产生冲突的两段读数。

当前模块使用 Go 1.20.2 验证，无第三方依赖。

## 核心约定

### 1. 立体声样本始终成对

```go
type Sample struct {
    Left  int64
    Right int64
}
```

一个 `Sample` 表示一个完整的左右声道采样点。比较时使用结构体相等，不会把交错的左右整数拆成两个独立序列后错位配对。

如果输入是交错整数数组 `[L0, R0, L1, R1, ...]`，使用：

```go
samples, err := disccompare.InterleavedToStereo(values)
```

奇数长度会返回错误，避免声道丢失或错配。

### 2. 坐标和偏移差

所有区间均为半开区间 `[Start, End)`，坐标单位是采样点。

- `Track.Samples` 是该轨实际读到的立体声样本。
- `Track.Unreadable` 使用轨内局部坐标。
- `Reading.Unreadable` 使用把各轨按顺序拼接后的读取时间线坐标。
- `Reading.OffsetRange{Min, Max}` 是闭区间，表示该设备本地样本 0 对应的原盘坐标可能范围。
- `Delta = OffsetB - OffsetA`。

在该约定下，A 的本地下标 `i` 与 B 的本地下标 `j` 对齐时满足：

```text
原始盘坐标 = OffsetA + i = OffsetB + j
j = i - Delta
```

两台设备的范围产生的完整可行差值范围是：

```text
DeltaMin = B.OffsetRange.Min - A.OffsetRange.Max
DeltaMax = B.OffsetRange.Max - A.OffsetRange.Min
```

`Report.FeasibleDeltaRange` 以半开区间 `[DeltaMin, DeltaMax+1)` 表示该范围。

### 3. 证据规则

对每个与实际样本窗口有交集的候选 `Delta`，模块逐对齐位置扫描：

1. 任一设备在该位置属于合并后的读不到区间，则该位置不是证据，会切断连续相同区间，但不判定为矛盾。
2. 两个样本都可读时，必须 `Left` 和 `Right` 同时相等。
3. `{Left:0, Right:0}` 是真实静音读数，按普通样本参与比较。
4. 只比较两个输入切片中实际存在的位置；超出任一切片的位置不会补零。因此“盘外补零”不会制造相同证据。
5. 连续的、双方可读且完全相等的采样点合并为一个最大 `SharedInterval`。
6. 整个候选 `Delta` 对所有轨道共用；不会为某一轨或某一小段单独寻找另一个偏移。只要存在一个双方可读且不相等的样本对，该 `Delta` 即标记为 `contradiction`。

候选状态有三种：

- `compatible`：有联合可读证据、至少一个匹配区间且没有不等样本对。
- `contradiction`：至少存在一个联合可读的不等样本对。
- `no_evidence`：重叠位置全部被读不到区间覆盖，或没有联合可读样本。

与实际样本窗口完全不相交的差值不会生成评估；它们没有证据效力，也不会被列为 `Compatible`。

### 4. 原盘区间与绝对位置

`SharedInterval.Disc` 使用该 `Delta` 下确定性的最小可行 A 偏移作为代表放置：

```text
Disc = [OffsetA_min + A.Flat.Start, OffsetA_min + A.Flat.End)
```

`Evaluation.OffsetARange` 给出该差值下所有可行的 `OffsetA` 半开范围。若调用方知道实际绝对偏移，可用：

```go
discInterval := match.DiscIntervalForOffsetA(actualOffsetA)
```

偏移差由样本对齐唯一约束；两个允许范围中可能存在的公共整体平移不影响 `Delta`、源片段和匹配证据。`SharedInterval.A` 与 `SharedInterval.B` 同时给出两台设备拼接时间线区间以及按轨分解的 `TrackSpan`，因此即使匹配段跨越轨界，也能看到它覆盖了哪些轨的哪些局部样本。

### 5. 矛盾定位

矛盾评估中的 `Conflict` 包含：

- 候选 `Delta` 和对齐下标 `AtA`、`AtB`；
- 两侧精确的 `SampleRef`：设备 ID、轨序号、轨 ID、拼接下标、轨内下标；
- 两侧实际样本值 `AValue`、`BValue`；
- 以矛盾点为中心的 `WindowA`、`WindowB` 两段读数窗口，窗口中复制了成对样本；
- 窗口覆盖的轨段分解。

默认 `Compare` 每个差值保留第一个矛盾，并通过 `Report.Contradictions` 按差值升序汇总。需要全部矛盾时使用 `FindConflicts`，或用 `CompareWithOptions` 设置 `ConflictLimit: -1`。

## 公开 API 概览

```go
type Sample struct { Left, Right int64 }
type Interval struct{ Start, End int }
type OffsetRange struct{ Min, Max int }
type Track struct {
    ID         string
    Samples    []Sample
    Unreadable []Interval
}
type Reading struct {
    ID          string
    Tracks      []Track
    OffsetRange OffsetRange
    Unreadable  []Interval
}

func Compare(a, b Reading) (*Report, error)
func CompareWithOptions(a, b Reading, opts Options) (*Report, error)
func EvaluateDelta(a, b Reading, delta int, opts Options) (Evaluation, error)
func FindConflicts(a, b Reading, delta, context, limit int) ([]Conflict, error)
func CompatibleDeltas(report *Report) []int

func InterleavedToStereo(data []int64) ([]Sample, error)
func StereoToInterleaved(samples []Sample) []int64
```

主要结果类型：

```go
type Report struct {
    FeasibleDeltaRange Interval
    Evaluations        []Evaluation
    Compatible         []Evaluation
    Contradictions     []Conflict
}

type Evaluation struct {
    Delta              int
    OffsetA, OffsetB   int
    OffsetARange       Interval
    Status             Status
    ComparableSamples  int
    MatchedSamples     int
    ConflictCount      int
    MatchIntervals     []SharedInterval
    Conflicts          []Conflict
}

type SharedInterval struct {
    Disc Interval
    A    ReadingSpan
    B    ReadingSpan
}

type Conflict struct {
    Delta        int
    AtA, AtB     int
    A, B         SampleRef
    AValue       Sample
    BValue       Sample
    WindowA      ReadingSpan
    WindowB      ReadingSpan
}
```

`Options`：

```go
type Options struct {
    ConflictContext int // 矛盾点两侧保留的对齐样本对数；0 在 CompareWithOptions 中表示仅矛盾点
    ConflictLimit   int // 每个 delta 保留的矛盾数；0 使用默认值 1；负数表示全部
}
```

`Compare` 内部使用 `ConflictContext = 4`、`ConflictLimit = 1`。

## 使用示例

```go
package main

import (
    "fmt"

    disccompare "disccompare"
)

func main() {
    a := disccompare.Reading{
        ID: "drive-A",
        OffsetRange: disccompare.OffsetRange{Min: 0, Max: 1},
        Tracks: []disccompare.Track{
            {
                ID: "track-1",
                Samples: []disccompare.Sample{
                    {Left: 1, Right: 10},
                    {Left: 2, Right: 20},
                    {Left: 0, Right: 0}, // 真实静音
                    {Left: 4, Right: 40},
                },
            },
            {
                ID: "track-2",
                Samples: []disccompare.Sample{
                    {Left: 5, Right: 50},
                    {Left: 6, Right: 60},
                    {Left: 7, Right: 70},
                },
            },
        },
    }

    b := disccompare.Reading{
        ID: "drive-B",
        OffsetRange: disccompare.OffsetRange{Min: 2, Max: 3},
        Tracks: []disccompare.Track{
            {ID: "track-1", Samples: []disccompare.Sample{{Left: 0, Right: 0}, {Left: 4, Right: 40}}},
            {ID: "track-2", Samples: []disccompare.Sample{{Left: 5, Right: 50}, {Left: 6, Right: 60}, {Left: 7, Right: 70}}},
        },
    }

    report, err := disccompare.Compare(a, b)
    if err != nil {
        panic(err)
    }

    for _, delta := range disccompare.CompatibleDeltas(report) {
        ev := evaluation(report, delta)
        fmt.Println("compatible delta:", delta)
        for _, match := range ev.MatchIntervals {
            fmt.Printf("disc=%v A=%v B=%v\n", match.Disc, match.A.Flat, match.B.Flat)
        }
    }

    for _, conflict := range report.Contradictions {
        fmt.Printf("contradiction delta=%d A=%+v value=%+v B=%+v value=%+v\n",
            conflict.Delta, conflict.A, conflict.AValue, conflict.B, conflict.BValue)
    }
}

func evaluation(report *disccompare.Report, delta int) disccompare.Evaluation {
    for _, ev := range report.Evaluations {
        if ev.Delta == delta {
            return ev
        }
    }
    return disccompare.Evaluation{}
}
```

该合成例子中，可行差值范围为 `[1,4)`，只有 `Delta=2` 相容；相同原盘区间的代表坐标为 `[2,7)`，并跨 A 的轨界（flat 4）和 B 的轨界（flat 2）。`Delta=1` 与 `Delta=3` 均返回矛盾定位。

## 运行方法

在当前工作区根目录执行：

```bash
go test ./...
```

查看详细测试：

```bash
go test -v ./...
```

运行竞态检查：

```bash
go test -race -count=1 ./...
```

查看覆盖率：

```bash
go test -cover -count=1 ./...
```

本模块没有外部依赖，不需要联网，也不会读取凭据或访问真实设备/账户。

## 本地合成数据验证范围

`compare_test.go` 中的测试全部使用内存合成样本，不接触真实光盘、设备或外部系统。已覆盖：

| 测试 | 验证内容 |
| --- | --- |
| `TestBasicGlobalOffsetAndCrossTrackInterval` | 双设备范围推导、符号约定、唯一全局 `Delta=2`、跨轨最大相同区间、轨内分解、静音匹配、相邻错误差值的矛盾证据 |
| `TestOffsetSignAndDiscCoordinates` | `Delta = OffsetB - OffsetA` 的方向、代表原盘坐标、多个可行绝对放置及 `DiscIntervalForOffsetA` |
| `TestAllPeriodicSilenceDeltasAreCompatible` | 全 `(0,0)` 真实静音下多个周期偏移均相容，并校验各偏移实际重叠长度 |
| `TestSilenceAndChannelPairingAreSignificant` | 静音计数；左右声道交换导致矛盾；交错数据成对转换；奇数交错输入报错 |
| `TestUnreadableIntervalsSplitEvidence` | 乱序/重叠读不到区间合并、单侧和双侧掩码、匹配区间被缺口切分且不误判矛盾 |
| `TestNoOverlapAndNoImplicitZeroPadding` | 无实际重叠的大偏移不产生相容证据；小偏移只比较真实重叠位置，不补零 |
| `TestGlobalDeltaContradictionLocatesTwoReadSegments` | 局部重复段可在 `Delta=1` 下单独对齐并跨轨界，但同一全局差值在更早位置矛盾；校验精确引用、样本值和两侧上下文窗口 |
| `TestConflictLimitsAndAllConflicts` | 矛盾总数、每差值保留上限、零上下文点窗口、`FindConflicts` 返回全部矛盾 |
| `TestInvalidInputs` | 反转偏移范围和非法选项返回可识别错误 |
| `TestIntervalHelpers` | 半开区间包含、长度、相交和相邻区间语义 |
| `ExampleCompare` | 可执行 README 风格 API 示例，断言静音样本、相容差值和区间输出格式 |

所有测试和示例均使用本地合成数据；`go test` 不访问网络。

实际执行结果：

```text
$ go test -count=1 -v ./...
=== RUN   TestBasicGlobalOffsetAndCrossTrackInterval
--- PASS: ...
...
PASS
ok  	disccompare	...

$ go test -race -count=1 ./...
ok  	disccompare	...

$ go test -cover -count=1 ./...
ok  	disccompare	...	coverage: 86.7% of statements
```

覆盖率未达到 100% 的部分主要是错误分支和少量辅助路径；核心比对、掩码、跨轨区间和矛盾定位均有断言覆盖。

## 安全与边界说明

本实现只包含题面要求的离线防御性比对逻辑：对输入区间做规范化和边界裁剪，对样本做相等性判断，不生成、执行或分析任何光驱攻击、漏洞利用或绕过载荷。所有验证数据均为本地构造的整数样本。
