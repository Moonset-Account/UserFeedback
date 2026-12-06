# framesched — 相邻基站共享帧的上行/下行/空闲时隙规划库

用 Go 1.20（仅标准库）实现的小站群帧结构规划库。给定若干相邻基站、邻接关系、
每站两方向配额、改向静默保护长度、最长服务间隔和（可选的）同步槽锚点，
在帧长上限内求**最短可行周期**，输出每站逐槽方向（`U`/`D`/`I`）与
环上实际最大服务间隔。

所有约束都按**环形帧**处理：帧末槽 `L-1` 与帧首槽 `0` 相邻，跨边界的
改向保护与服务间隔同样计数。

---

## 1. 问题的形式化约定

题面是自然语言，库把它固定为如下精确模型（这些约定也是测试断言的依据）：

- 帧长为 `L`，槽下标 `0..L-1`，周期循环。每站每槽取三态之一：
  `Idle(I)` 空闲静默、`Uplink(U)` 上行、`Downlink(D)` 下行。
- **邻接干扰**：邻接表中的无向边 `(i,j)`，在任意同一槽 `t` 上禁止
  `(U_i[t], U_j[t])` 之外的反向组合，即禁止
  `i=U 且 j=D` 或 `i=D 且 j=U`。同方向、或任一端为 `I` 均合法。
  邻接表可不对称给出，`NewProblem` 会规范化为去重无向边。
- **两方向最少配额**：每站每周期 `U` 槽数 ≥ `MinUplink`、`D` 槽数 ≥
  `MinDownlink`。题面要求每台两个方向都有配额，因此校验要求二者均 ≥ 1。
- **改向静默保护**：对每站，沿环取相邻的两个“服务槽”（U/D）。若二者方向
  不同（U↔D），它们之间的槽全部是 `I`（否则中间就存在另一个服务槽），
  这段连续静默槽数必须 ≥ `GuardSlots`。这等价于：每个 U 段与 D 段之间
  （一个含两种方向的环至少有 U→D、D→U 两个改向缺口）都插入至少
  `GuardSlots` 个静默槽。`GuardSlots=0` 时允许 U、D 直接相邻；
  跨帧边界的改向同样检查。
- **最长无服务间隔 / 实际最大服务间隔**：库把“服务间隔”定义为同一站
  相邻两个服务槽沿环向前的**槽距** `d`（相邻服务槽 `d=1`，中间空闲槽数为
  `d-1`）。输入字段 `MaxServiceGap` 是该距离的上限；输出
  `StationSchedule.MaxServiceGap` 是实际最大槽距（即题面要求的“实际最大
  服务间隔”），`MaxIdleRun` 是对应的最长连续空闲段长度（= 最大槽距 − 1，
  含跨帧首尾合并的空闲段）。因此保护可行的必要条件是
  `GuardSlots + 1 <= MaxServiceGap`；违反时任意帧长都无解
  （见 `TestNoSolutionGuardExceedsGap`）。
- **同步槽锚点**：`Anchor{StationID, Slot, Dir}` 把某站的某个**绝对槽
  下标**钉死为指定方向。所有环约束对整体轮转天然不变，锚点是唯一固定
  帧相位的数据；求解器不做任何旋转规范化，直接在绝对下标上施加该约束，
  因而无论最短周期是多少，返回方案都必须遵守锚点（锚点槽 `Slot >= L`
  的候选长度直接不可能）。
- **最短周期**：`Solve` 从可证明的下界 `LB` 开始逐长度递增搜索到
  `MaxFrameLen`，第一个可行长度即最短。

  单站下界：`MinUplink + MinDownlink + 2*GuardSlots`
  （配额槽 + 环上两个改向保护缺口）；若有锚点还需 `Anchor.Slot + 1`。
  `LB = max(1, 所有站上述需求, 所有锚点 Slot+1)`。

---

## 2. 目录结构

```
go.mod                     module framesched，go 1.20，无第三方依赖
doc.go                     包说明
direction.go               Direction 类型、解析、邻接方向投影/对立判断
problem.go                 Problem/StationSpec/Anchor/Edge 类型、NewProblem、校验、下界、错误类型
pattern.go                 单站环形模式枚举器（增量剪枝 + 完整 cyclic 校验与统计）
solver.go                  帧长递增搜索 + 站级模式 CSP（掩码传播、前向检查、失败记忆化）
solution.go                Solution/StationSchedule、VerifySolution 独立复核、String/Grid 渲染
direction_test.go          方向类型测试
helpers_test.go            测试辅助断言
solver_test.go              正常场景、锚点、邻接交错、配额、短长度失败后加长、确定性、邻接表 API
verify_test.go             环上 wrap 违规、邻接违规、篡改检测、非法输入、各类无解
scale_test.go              8 站合成群、10 站无邻接群、5 站全连接+多锚点
example_test.go            带 // Output: 断言的公开 API 示例（go test 实际校验输出）
cmd/demo/main.go           可运行的合成场景演示（go run ./cmd/demo）
README.md                  本文件
```

---

## 3. 公开 API

```go
import "framesched"

// 方向
const (
    framesched.Idle       Direction = 0 // "I"
    framesched.Uplink     Direction = 1 // "U"
    framesched.Downlink   Direction = 2 // "D"
)
d.String()                       // "I" / "U" / "D"
framesched.ParseDirection("U")   // (Uplink, nil)，也接受 u/uplink 等

// 输入
type Anchor struct {
    StationID string
    Slot      int               // 0-based 绝对槽位
    Dir       framesched.Direction // 必须是 Uplink 或 Downlink
}
type StationSpec struct {
    ID             string
    MinUplink      int
    MinDownlink    int
    GuardSlots     int   // 改向静默保护槽数（>=0，最小值）
    MaxServiceGap  int   // 相邻服务槽环向槽距上限（>=1）
    Anchor         *Anchor
}
type Edge struct{ A, B string }
type Problem struct {
    Stations    []StationSpec
    Edges       []Edge
    MaxFrameLen int // 帧长上限（>=1）
}

// 用经典邻接表构造（map[id][]neighbor），自动规范化/去重无向边
p := framesched.NewProblem(stations, adjacency, maxFrameLen)

// 求解：结构非法返回 *InvalidInputError；上限内无可行周期返回 *NoSolutionError
sol, err := framesched.Solve(p)

// 结果
sol.FrameLen                 // 最短周期 L
sol.LowerBound               // 搜索起点下界
sol.LengthsTried             // 实际搜索过的长度（升序，末位为成功长度）
sol.Stations[i]              // 与 Problem.Stations 同序
sol.ByID["A"]                // *StationSchedule
ss.Dir                       // []Direction，长度 L，ss.Dir[t] 即第 t 槽方向
ss.CountUplink / CountDownlink / CountIdle
ss.MaxServiceGap             // 实际最大环向服务槽距（题面要求的输出）
ss.MaxIdleRun                // 实际最长连续空闲段（含跨帧）
sol.DirectionAt("A", 2)      // (Direction, bool)
sol.Grid()                   // [][]Direction，按 Problem.Stations 顺序
sol.String()                 // ASCII 网格 + 统计

// 独立复核（求解器内部也会对找到的解调用一次）
framesched.VerifySolution(p, sol) error

// 错误
var inv *framesched.InvalidInputError
errors.As(err, &inv)

var no *framesched.NoSolutionError
errors.As(err, &no)
no.MaxFrameLen // 上限
no.LowerBound  // 下界
no.Tried       // 实际尝试的长度，例如 [6 7 8]；cap<LB 时为空
no.Reasons
```

最小示例（与 `example_test.go` 中被 `go test` 断言的场景一致）：

```go
p := framesched.Problem{
    Stations: []framesched.StationSpec{
        {ID: "A", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8,
            Anchor: &framesched.Anchor{StationID: "A", Slot: 0, Dir: framesched.Uplink}},
        {ID: "B", MinUplink: 1, MinDownlink: 1, GuardSlots: 1, MaxServiceGap: 6},
    },
    Edges:       []framesched.Edge{{A: "A", B: "B"}},
    MaxFrameLen: 8,
}
sol, err := framesched.Solve(p)
```

实际渲染输出（由 `TestZZCaptureGrid` 临时测试执行捕获，场景与
`ExampleSolve` 相同）：

```
frame length: 4 (shortest feasible within cap)
slot:         0 1 2 3
A:           U U U D   maxServiceGap=1 maxIdleRun=0 (U=3 D=1 I=0)
B:           I U I D   maxServiceGap=2 maxIdleRun=1 (U=1 D=1 I=2)
```

含义：最短周期为 4。A 锚定槽 0=U，序列 `UUUD`（同方向连续，无保护
要求，槽距均为 1）；邻接边要求 B 在 A=U 的槽 0/1/2 不能为 D、在 A=D 的
槽 3 不能为 U，B 的保护要求迫使它采用 `I U I D`：U@1→D@3 之间有槽 2
一个静默槽，D@3→U@1 跨帧之间有槽 0 一个静默槽，两处改向保护都满足。

---

## 4. 运行方法

环境：Go 1.20.2（`go version` 实测 `go1.20.2 darwin/arm64`），无需联网、
无需下载依赖（`go.mod` 无 `require`，仅用标准库）。

```bash
# 在本工作区根目录
go test ./...                 # 运行全部测试与 Example（必需的验收命令）
go test ./... -count=1 -v    # 详细列出每个测试
go test -race ./...           # 竞态检测（本机实测通过）
go test -vet=all ./...        # 启用全部 vet 分析器（本机实测通过）
gofmt -l .                    # 应为空（格式已规范化）

go run ./cmd/demo             # 运行合成演示并打印网格（标准 Go 环境）
```

---

## 5. 求解算法（完备性说明）

1. `ValidateProblem` 校验 ID/配额/保护/间隔/锚点/边端点；`lowerBound`
   给出每个候选 L 的安全下界。
2. 对每个 `L`（升序）：
   - 为每站构造每槽允许掩码 `allow[t]`（初始全允许；锚点槽收窄为单方向）。
   - **模式枚举** `enumeratePatterns`：DFS 生成该站所有满足自身环约束与
     掩码的序列。增量剪枝包括：剩余槽不足以补足配额、连续空闲超过
     `MaxServiceGap-1`、相邻服务槽间距超限、异向相邻服务之间空闲数
     不足 `GuardSlots`；每个叶子再由 `analyzePattern` 做完整的环形
     校验（配额、内部与跨 wrap 的保护/间隔、统计量），因此枚举是完备的。
   - **站级 CSP 回溯**：按“锚点站 → 邻接度数高 → 自身约束更紧 → ID”
     的顺序选站；选定一个模式后，把邻接规则投影为邻居的每槽掩码
     （本站 `U` ⇒ 邻居该槽 `{I,U}`；`D` ⇒ `{I,D}`；`I` ⇒ 全允许）。
     每个节点先对所有未分配站做前向存在性检查；已证明失败的
     “剩余掩码状态”做记忆化。找到完整赋值后用 `VerifySolution` 独立
     复核（与枚举器相同的环形规则 + 边约束 + 统计一致性 + 锚点）。
3. 第一个成功的 `L` 即全局最短；全部长度失败返回 `*NoSolutionError`
   （含 `Tried` 长度轨迹）。

面向“小站群”：搜索在最坏情况下是指数的，但模式枚举被强约束剪枝、
掩码传播把邻接约束提前到模式生成阶段、前向检查与记忆化显著削减回溯。
本地合成规模实测见下；库不设时间/节点上限以保证完备性。

---

## 6. 验证范围与实测证据

全部验证仅使用本地合成输入与离线普通功能测试，不接触真实账户/设备/
外部系统，不包含任何攻击或绕过内容。

### 6.1 实际执行的命令与结果（本工作区）

| 命令 | 结果 |
|---|---|
| `go version` | `go version go1.20.2 darwin/arm64` |
| `gofmt -l .` | 无输出（所有文件格式合规） |
| `go test ./... -count=1` | `ok framesched 0.261s`；`framesched/cmd/demo [no test files]`（演示程序编译通过） |
| `go test ./... -count=3` | `ok framesched 0.264s`（重复运行稳定） |
| `go test -race ./... -count=1` | `ok framesched 0.527s`（无数据竞争） |
| `go test -vet=all ./... -count=1` | `ok framesched 0.261s`（全部 vet 分析器通过） |
| `go test -run ExampleSolve -v` | `--- PASS: ExampleSolve`，`// Output:` 四行断言逐字匹配 |

测试共 19 个顶层测试函数 + `TestInvalidInputs` 下 14 个表驱动子测试
+ 1 个 `ExampleSolve`，最终 `go test ./... -count=1` 全部 PASS。

> 如实记录：当前执行沙箱的权限策略对 `go build`、直接 `go vet`、
> `go run` 返回“需要授权”，因此这三条命令未在本会话直接运行；但
> `go test ./...` 会编译根库、全部测试与 `cmd/demo`（输出中可见
> `? framesched/cmd/demo [no test files]`），`go test -vet=all`
> 覆盖了 vet，`-race` 实际编译并运行了竞态检测。演示程序打印的网格
> 由同场景的 Example 输出断言与一次性捕获测试（运行后已删除）实际
> 执行获得，非手写臆测。

### 6.2 覆盖的题面场景（均有断言）

- **正常单站最短周期** `TestSingleStationGuardCyclic`：G=1、双配额 1，
  得 L=4 = LB，精确网格 `UIDI`，断言实际 `MaxServiceGap=2 / MaxIdleRun=1`、
  计数、`String()` 内容、`DirectionAt/Grid`，并以“Cap=L−1 必须无解”
  黑盒证明最短。
- **锚点遵守与锚点抬升周期** `TestAnchorPinsAbsoluteSlot`：
  锚 `S1@slot2=D` 时 L=4 且精确网格为 `UIDI`、该槽确为 D；
  锚 `S1@slot5=U` 时 LB 被抬到 6，返回 L=6（实测网格 `UUIDIU`，
  由探查运行捕获），测试断言槽 5=U、`FrameLen=6`、`VerifySolution`
  通过并以 Cap=5 复解无解证明最短。
- **邻接 + 改向保护交错** `TestAdjacencyAndInterleaving`：即上文
  A=`UUUD`（锚 U@0、无保护）/ B=`IUID`（G=1，两处跨/不跨边界保护）
  的手算唯一兼容对齐；精确网格、统计、环上 wrap 保护位置、邻接表 API
  （非对称 map、重复项去重）全部断言。
- **配额填满帧的边界** `TestQuotaExactPeriod`：U 配额 2、D 配额 1，
  L=3 精确得 `UUD`。
- **短长度联合不可行、加长一槽后可行**
  `TestTightLengthRejectedThenLongerSucceeds`：A 需 1U2D、B 需 2U1D、
  邻接；L=3 时配额恰好填满且无空闲，两站被迫方向词互补、邻接必然冲突
  （探查阶段用求解器自身确认 `solveLength(L=3)=false`、`L=4=true`）；
  公共 API 实测 `LengthsTried=[3 4]`，L=4 得双方 `UUDD`，Cap=3 复解无解。
- **环上 wrap 计数的负向构造** `TestVerifyCatchesWrapGuard`
  （`UIUID`、G=1：D@4→U@0 跨边界相邻无保护，Verify 报
  “wrap-around direction change”）与 `TestVerifyCatchesWrapGap`
  （`UDIIII`、MaxServiceGap=3：跨首尾合并 4 个空闲槽，报 wrap gap）。
- **邻接违规独立复核** `TestVerifyCatchesAdjacency`（`UD` vs `DU`）、
  **篡改检测** `TestVerifyRejectsTamperedSolution`。
- **确定性** `TestDeterminism`：三站三角形 + 锚点 + 不同 G/配额，
  两次求解的 L、网格、长度轨迹逐字节一致。
- **规模/性能合成群** `TestGroup8Synthetic`：8 站、环+弦共 16 条边、
  混合配额/G；实测日志 `group8 solved L=7 wall=271.833µs nodes=9
  patterns=8`，L=7 等于最紧站 BS2 的下界（1+2+2×2），并做最短复解；
  `TestGroup10NoEdgesIndependent`：10 站无邻接，实测 L=7、约 141µs；
  `TestGroupWithAnchorsAndDenseAdjacency`：5 站全连接且每站一个锚点，
  求解并逐锚断言。所有规模测试均有 `<2s` 耗时断言且通过
  `VerifySolution`。
- **输入边界与错误类型** `TestInvalidInputs`（14 个子用例：空站群、
  cap≤0、空/重复 ID、配额<1、负保护、gap<1、未知边端点、自环、
  锚点属主/槽位/方向非法），均断言 `*InvalidInputError` 与字段名，
  且 `Solve` 同样拒绝。
- **无解路径** `TestNoSolutionBelowLowerBound`（cap=4 < LB=6，
  `Tried` 为空）、`TestNoSolutionGuardExceedsGap`（G=2 但
  MaxServiceGap=2，`Tried=[6 7 8]`）、
  `TestNoSolutionAnchorBeyondCap`（锚槽 7、cap=4，LB=8）、
  `TestNoSolutionAnchorEdgeContradiction`（相邻两站同一绝对槽锚定
  U/D 对立，`Tried=[2 3 4]`）。

### 6.3 复核方式

- 每个正例都调用导出的 `framesched.VerifySolution` 做独立复核
  （重新分析环约束、重算统计并与输出字段比对、逐边逐槽检查邻接、
  检查锚点与 `ByID` 别名）；`Solve` 成功返回前也会内部执行同一复核。
- 最短性除“递增搜索”的算法保证外，关键场景还用
  `MaxFrameLen=L*-1` 重新 `Solve` 并断言 `*NoSolutionError` 做黑盒佐证。
- 关键交错场景的期望网格由人工按约束推导，再与实际执行输出比对
  （见上，测试中为精确字符串断言而非仅“能解”）。

---

## 7. 设计取舍与边界说明

- 题面未给出 API 签名与“服务间隔”的度量单位，本库自行定义了清晰的
  公开 API 与上述约定，并以测试固定行为；若上层复核使用不同的间隔
  口径（空闲槽数 vs 槽距），可直接使用同时输出的 `MaxIdleRun` 换算。
- 保护长度按**最小静默槽数**解释（允许更多空闲）；配额按**下限**
  解释（允许超额服务，测试中 A 在 L=4 出现 U=3 即属此类）。
- 锚点当前每站最多一个（`StationSpec.Anchor`），与题面“某站的一个
  同步槽”一致；求解器内部掩码机制对多个锚点同样适用。
- 库为离线规划器，不读取凭据、不访问网络、不上传任何材料、不安装
  依赖；`cmd/demo` 与全部测试只使用合成数据。
