# readplan — 旋转盘阵列读取计划器

给定若干块旋转盘、每块磁盘上块副本的放置（磁道、起始角、长度）、寻道拍数表和块之间的读取依赖，选出一份读取计划：为每个块选择读哪一份副本、按什么顺序占用主机总线，使**最后一块的传输完成时间最早**。输出包括全局总线时间线和逐盘的「寻道 / 等待 / 传输」步骤。

## 模型

- 时间以整数拍（tick）计量。盘以恒定角速度旋转：时刻 `t` 磁头下方的绝对角为
  `(Disk.StartAngle + t) mod Disk.TicksPerRev`。
- 一个副本占据某盘某磁道的弧段 `[StartAngle, StartAngle+Length)`。只有恰好从
  `StartAngle` 开始才能读，并且连续传输 `Length` 拍。
- 寻道 `|from-to|` 道耗时 `SeekTicks[距离]`；距离超出表长时复用最后一项。寻道期间盘继续转，因此寻道结束时的角相位就是该时刻的盘相位。
- 每盘可独立寻道，但所有盘共用一条主机总线，一次传输独占总线整个长度。盘上没有暂存，所以磁头转到块起点而总线忙时，只能**故意空转整圈**等待；这正是题面允许的「让近盘跳过一圈，给只能从另一盘读的块让出总线」。
- 只有在它依赖的所有块**传输完成后**，某块才可读。

## 公开 API

```go
const MaxBlocks = 9

type Disk struct {
    TicksPerRev int   // 一圈的拍数 (>0)
    StartTrack  int   // t=0 时磁头所在磁道
    StartAngle  int   // t=0 时盘相位；t 时刻绝对角 = (StartAngle+t)%TicksPerRev
    SeekTicks   []int // 距离 d 的寻道拍数；超出表长用最后一项
}

type Replica struct {
    Disk       int
    Track      int
    StartAngle int // 0 <= StartAngle < TicksPerRev
    Length     int // 1 <= Length <= TicksPerRev
}

type Block struct {
    ID       string
    Replicas []Replica
    Depends  []string // 必须先完成传输的块 ID
}

type Problem struct {
    Disks  []Disk
    Blocks []Block
}

type ReadStep struct {
    Block                       string
    Disk, FromTrack, Track      int
    SeekStart, SeekEnd          int // 寻道区间
    EarliestStart               int // 寻道结束后磁头首次对准块起点的时刻
    TransferStart, TransferEnd  int // 总线上的传输区间
    SkippedTurns                int // 为让总线而空转的整圈数
}
func (s ReadStep) WaitTicks() int // = TransferStart - SeekEnd

type DiskTimeline struct { Disk int; Steps []ReadStep }

type Plan struct {
    Makespan int            // 最后一块的传输完成时刻
    Bus      []ReadStep     // 按 TransferStart 非降序的总线时间线
    Disks    []DiskTimeline // 同一批读取按盘分组
}

func Validate(p Problem) error       // 结构校验（不检查最优性）
func Solve(p Problem) (*Plan, error) // 返回最优计划或校验错误
```

`Validate` 检查：块数不超过 9、ID 唯一非空、每块至少一个副本、副本的盘/磁道/角度/长度范围、盘参数与寻道表、依赖存在且无自依赖、依赖图无环。
`Solve` 先做同样的校验，再用「贪心上界 + 深度优先枚举（小写界与支配状态记忆化）」搜索，返回全局最优 makespan。

## 运行

```sh
go test ./...          # 全部测试
go test -run ExamplePlan -v ./...   # 查看一个示例时间线
```

Go 1.20.2；模块 `readplan`，无第三方依赖。

## 验证范围（实测）

`go test ./...` 全部通过。测试覆盖：

- **精确时间线**：单块起始角等待（`TestSingleBlockExactTimeline`）、寻道期间旋转导致的首个可读时刻（`TestSeekDuringRotation`）。
- **故意跳圈让总线**：`TestSkipTurnToYieldBus` 断言最优解先读只能从盘 1 读的块，盘 0 因此 `SkippedTurns==1`、在 20–24 拍传输，makespan 24；参考暴力解同样为 24。
- **依赖与副本选择**：`TestDependenciesAndReplicaChoice` 的链式依赖下副本/次序与独立参考解一致。
- **九块上限**：`TestNineBlocks`（链式依赖）、`TestNineBlocksRandom`；`TestTenBlocksRejected` 断言 10 块被拒。
- **校验错误**：`TestValidationErrors` 覆盖重复 ID、空副本、越界盘、角度/长度越界、未知/自依赖/环依赖、非法寻道表与盘相位。
- **确定性**：`TestDeterministicPlans` 断言两次求解逐步骤相同。
- **独立参考对拍**：`solver_test.go` 内自带一个从原始几何重新推导的暴力参考解（`refMakespan` 全枚举 + `refMakespanDFS` 剪枝版），`TestRandomAgainstReference` 用 120 组随机小问题逐步比对 makespan，并用 `checkPlan` 校验每条不变量（副本存在、寻道表、对准时刻、整圈等待数、依赖先后、总线不重叠、盘内磁头不重叠/不空等、makespan 等于最后完成）。`TestReferenceNineBlocks` 另对拍若干 4 块问题。
- **规模与性能**：`TestWideNineBlockStress` 跑 40 组随机 9 块问题（多盘、互质周期），最慢约 7 ms，均通过 `checkPlan`；`TestStressNineTightDisks` 用短周期（4/6/8 拍）加压。
- **示例**：`ExamplePlan` 用 `go test` 的 Output 断言一份 24 拍、含一次跳圈的时间线。

## 最优性与边界说明

- 搜索对每块枚举所有副本、对可读块枚举所有先后次序，并用可采纳下界（每块最短长度之和、以及每块单独占用总线的最早完成）与支配状态记忆化剪枝；返回的 makespan 与独立暴力参考解在全部实测用例上一致。
- `Length <= TicksPerRev`；大于一圈的传输没有定义（块在一圈内重复出现，语义含混），因此被校验拒绝。
- 依赖只决定「何时可读」，不强制总线次序，因此不含依赖的块可与其它盘上的读取充分交错。
- 盘上不做缓存、不预取：磁头在块起点遇到忙总线时只会整圈空转，`SkippedTurns` 如实记录。
