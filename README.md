# shiftauth — 机房班次认证核对器

使用 Go 1.20 标准库实现的离线班次认证核对器。输入事先验证过的三类合成记录：

1. `ArrivalSlip`：人员到场凭条，包含人员 ID 与容许时间区间；
2. `CheckInReceipt`：工位签到回执，包含登记人员、工位 ID 与连续在场区间；
3. `HandoverRecord`：有向交接记录，包含交出者、接收者与容许交接时间区间。

核对器穷举小班组的合法解释，输出：

- 所有合法解释中保持不变的人员/工位配对；
- 每次交接在全部合法解释中的精确可行时段集合；
- 每个不同的人员/工位轮换安排的一个完整代表；
- 当存在至少两种轮换时，`Alternatives` 固定返回两套签名不同的可行安排。

本项目不使用第三方依赖，不访问网络、凭据或真实设备；测试全部使用本地合成时间与 ID。

## 时间与判定约定

- 所有 `Interval` 都是闭区间 `[Start, End]`，端点属于区间。例如 `[08:00, 09:00]` 在 `09:00` 仍有效。
- 一条交接中，交出者和接收者必须分别能由：
  - 同一人员的一条到场凭条；
  - 同一人员的一条工位签到回执；
  共同覆盖交接可行窗口。
- 单次交接的可行窗口是交接区间、双方到场区间、双方回执区间的共同交集。
- 单次交接中两个角色必须使用不同工位。
- 同一名人员参与的两次交接，若其本次候选可行窗口相交（闭区间端点相接也算相交），则该人员在两次交接中的工位必须相同；窗口不相交时允许轮换到不同工位。
- 每条签到回执只作为其 `PersonID + WorkstationID + Interval` 所表示的连续在场段使用。同一人员、同一工位的多个不相交回执段会被视为不同的支撑解释，并可能产生多个可行时段。

上述“相交”按每次安排求出的候选可行窗口判断，而不是只比较原始记录区间；因此被回执区间收窄后已经不相交的窗口可以支持轮换。

## 公开 API

核心入口：

```go
report, err := shiftauth.Analyze(input)
// 或 report, err := shiftauth.Verify(input)
```

`Analyze` 先调用 `Input.Validate` 检查空 ID、倒置区间、交接双方相同等结构问题；结构合法但不存在完整解释时，不返回错误，而是返回：

```go
report.Feasible == false
report.Arrangements == nil/empty
report.Issues // 面向排查的原因
```

主要类型：

```go
type Interval struct {
    Start time.Time `json:"start"`
    End   time.Time `json:"end"`
}

type ArrivalSlip struct {
    ID       string
    PersonID string
    Interval Interval
}

type CheckInReceipt struct {
    ID            string
    PersonID      string
    WorkstationID string
    Interval      Interval
}

type HandoverRecord struct {
    ID         string
    GiverID    string
    ReceiverID string
    Interval   Interval
}

type Input struct {
    Arrivals  []ArrivalSlip
    Receipts  []CheckInReceipt
    Handovers []HandoverRecord
}
```

结果类型：

- `Report.Feasible`：是否存在完整合法安排。
- `Report.People`、`Report.Workstations`：从输入记录归纳并排序的人员与工位清单。
- `Report.Handovers[i].FeasibleWindows`：该交接在所有完整合法解释中的可行时间区间并集；多个不相交区间会分别列出。
- `Report.Handovers[i].CertainAssignments`：该交接每个角色在所有不同工位安排中都不变的绑定；若工位随解释变化，则该角色不出现。
- `Report.CertainRoleAssignments`：上述不变角色绑定的扁平列表。
- `Report.CertainPairs`：由不变角色绑定去重排序得到的 `{PersonID, WorkstationID}`。
- `Report.Arrangements`：按签名排序的所有不同人员/工位调度，每个调度带一个包含具体回执 ID、到场凭条 ID、窗口和代表时刻的完整计划。
- `Report.Alternatives`：最多前两个签名不同的安排；存在多种轮换时长度为 2。
- `Report.HasAlternativeRotations()`：是否至少有两套不同轮换。
- `Report.InterpretationCount`：包含重复回执选择在内的完整解释数量。
- `Report.ScheduleCount`：不同人员/工位签名数量。
- `Report.Issues`：不可行时的本地证据或全局约束诊断。

`Arrangement.Plans[i]` 中：

```go
type HandoverPlan struct {
    HandoverID         string
    Window             Interval // 所选记录下的闭区间可行窗口
    RepresentativeTime time.Time // 当前取 Window.Start，必在 Window 内
    Giver              RoleAssignment
    Receiver           RoleAssignment
}
```

`RoleAssignment` 包含 `HandoverID`、`Role`（`giver`/`receiver`）、`PersonID`、`WorkstationID`，以及代表安排实际选中的 `ArrivalSlipID` 和 `ReceiptID`。确定性绑定列表中的记录 ID 留空，因为不变的是人员/工位配对，而不是某个重复回执。

辅助函数：

- `shiftauth.NewInterval(start, end)`
- `Interval.Valid()`、`Contains(t)`、`Intersect(other)`、`Overlaps(other)`
- `shiftauth.IntersectIntervals(a, b)`
- `shiftauth.MergeIntervals(intervals)`
- `(*Report).Handover(id)`

## 使用示例

```go
package main

import (
    "fmt"
    "time"

    "shiftauth"
)

func main() {
    base := time.Date(2026, time.December, 6, 0, 0, 0, 0, time.UTC)
    at := func(h int) time.Time { return base.Add(time.Duration(h) * time.Hour) }
    iv := func(a, b int) shiftauth.Interval {
        return shiftauth.NewInterval(at(a), at(b))
    }

    input := &shiftauth.Input{
        Arrivals: []shiftauth.ArrivalSlip{
            {ID: "a-alice", PersonID: "alice", Interval: iv(0, 100)},
            {ID: "a-bob", PersonID: "bob", Interval: iv(0, 100)},
        },
        Receipts: []shiftauth.CheckInReceipt{
            {ID: "r-a-w1", PersonID: "alice", WorkstationID: "W1", Interval: iv(0, 100)},
            {ID: "r-a-w2", PersonID: "alice", WorkstationID: "W2", Interval: iv(0, 100)},
            {ID: "r-b-w1", PersonID: "bob", WorkstationID: "W1", Interval: iv(0, 100)},
            {ID: "r-b-w2", PersonID: "bob", WorkstationID: "W2", Interval: iv(0, 100)},
        },
        Handovers: []shiftauth.HandoverRecord{
            {ID: "H1", GiverID: "alice", ReceiverID: "bob", Interval: iv(10, 90)},
            {ID: "H2", GiverID: "bob", ReceiverID: "alice", Interval: iv(20, 80)},
        },
    }

    report, err := shiftauth.Analyze(input)
    if err != nil {
        panic(err)
    }

    fmt.Println(report.Feasible, report.ScheduleCount, len(report.Alternatives))
    if report.HasAlternativeRotations() {
        for _, arrangement := range report.Alternatives {
            for _, plan := range arrangement.Plans {
                fmt.Printf("%s: %s@%s -> %s@%s [%s,%s]\n",
                    plan.HandoverID,
                    plan.Giver.PersonID, plan.Giver.WorkstationID,
                    plan.Receiver.PersonID, plan.Receiver.WorkstationID,
                    plan.Window.Start, plan.Window.End,
                )
            }
        }
    }
}
```

该合成输入存在两套相反轮换：

- `H1: alice@W1 -> bob@W2`；`H2: bob@W2 -> alice@W1`
- `H1: alice@W2 -> bob@W1`；`H2: bob@W1 -> alice@W2`

因此每个角色的工位都不能在所有解释中确定，`CertainPairs` 为空，而 `Alternatives` 返回上述两套不同安排。

仓库还包含一个只打印该场景的离线示例程序：

```bash
go run ./cmd/demo
```

## 运行方法

在当前工作区根目录执行：

```bash
go test ./...
```

查看详细测试：

```bash
go test -v ./...
```

仅运行根包测试：

```bash
go test -count=1 .
```

格式化检查：

```bash
gofmt -l .
```

预期 `gofmt -l .` 无输出。项目只有 Go 标准库，`go.mod` 不声明任何外部依赖。

## 已执行的验证与覆盖范围

以下结果来自本工作区实际执行：

```text
$ gofmt -l .
（无输出）

$ go test -count=1 ./...
?   shiftauth/cmd/demo [no test files]
ok  shiftauth 0.257s
```

详细测试 `go test -v ./...` 中以下用例全部通过：

- `TestFixedPairingAndDeterminedWindow`：正常固定配对，验证人员/工位清单、确定配对、交接可行窗口、代表时刻和所选记录 ID。
- `TestClosedEndpointIsCovered`：到场区间、回执区间与交接区间仅在闭端点相交，验证端点时刻合法。
- `TestValidationRejectsMalformedInput`：`nil` 输入、倒置区间、空人员、交出者等于接收者、无效回执区间、空工位。
- `TestInfeasibleEvidenceCases`：缺少到场凭条、双方只能使用同一工位。
- `TestInterleavingOverlapBoundaryAndRotation`：
  - 重叠窗口中同一人被迫使用不同工位 → 不可行；
  - 两个窗口在端点 `10:00` 相接且工位冲突 → 不可行；
  - 窗口不相交时允许同一人轮换工位 → 可行，并断言四个角色绑定。
- `TestMultipleRotationsReturnTwoDistinctArrangements`：小班组双向交接的两种相反轮换，断言返回两套签名不同安排、无确定配对、窗口正确、结果确定性及 JSON 往返。
- `TestMultipleReceiptSegmentsGiveExactDisjointWindows`：同一人员/工位的两个不相交连续回执段，验证精确并集为两个可行时段、工位配对仍确定。
- `TestIntervalHelpers`：闭区间相交、端点相接合并和包含判断。

测试中的 `assertLegalArrangement` 不直接调用求解器的判定函数，而是从公开输入和返回安排重新查找记录、重算共同窗口，并独立检查：

- 交接双方人员未被改变；
- 同一交接两个工位不同；
- 返回窗口等于四个记录区间的重新交集；
- 代表时刻位于窗口内；
- 所有窗口相交的交接对中，同一人员的工位一致。

验证范围仅限上述本地合成输入和普通功能测试。当前实现面向题面所述“小班组”，采用穷举枚举；没有实现也没有运行任何真实账户、设备、外部网络、凭据读取或攻击/绕过载荷。区间采用闭区间和窗口相交语义；若后续需要把交接建模为带持续时间的事件或增加工位互斥等额外规则，需要扩展输入模型与约束。
