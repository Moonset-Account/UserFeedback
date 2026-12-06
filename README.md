# buscommitter —— 可回放总线副作用的指令提交器（Go 1.20.2）

仿真平台用的确定性指令提交/回放内核。输入合成的指令流（指令序号、普通内存读、
读依赖、分支改向）与乱序到达的内存完成事件，内核严格按程序顺序提交，并复现两类
总线副作用的真实排序约束：

- 每条指令可并行发出多条普通内存读，完成事件可乱序到达；指令在**自身全部读与
  读依赖都已落定**后才可提交。
- **外设读**在提交时读取合成设备并**清除指定寄存器状态**；**外设写**在提交时
  **改变设备寄存器**。两类外设访问都只在「该指令是队列中最老的活指令」且
  「没有更早指令产生首个可见异常」时才执行。
- 较新指令先报告故障时，故障先挂在其所属指令上、绝不提前可见；提交循环按程序
  顺序等待老指令决策：
  - 若更老的已提交分支**改向**，所有更年轻的在队指令被冲刷，其早到故障随冲刷
    丢弃（不在有效路径上）；
  - 若路径保持有效，则程序顺序上最老的故障成为**首个可见异常**，提交序列在该
    指令处终止，更年轻队列（含尚未执行的外设访问）一并中止。
- 队列槽位带 **generation**。冲刷释放槽位、新指令复用槽位后，晚回的旧请求即使
  携带旧 generation 标签，也会被「请求身份 + 槽位当前 generation + 属主冲刷
  墓碑」三重校验拒绝，**不可能更新新指令**；所有被拒事件进入 `Result.Ignored`
  审计记录。

纯标准库、无第三方依赖、无网络访问、无 goroutine（编排顺序由调用方决定），
适合在本地用合成数据做功能与交错验证。

## 目录

```
go.mod                     # module buscommitter, go 1.20，无 require
committer.go               # 核心类型、Engine：提交/完成/冲刷/异常/外设/槽位世代
script.go                  # Script/Action/RunScript 声明式回放
committer_test.go          # 核心语义与交错场景测试
scenarios_test.go          # 回放 testdata/*.json 场景 + 确定性测试
example_test.go            # 可执行 Example（go test 校验输出）
cmd/busreplay/main.go      # 离线 JSON 场景回放 CLI（execute 可测）
cmd/busreplay/main_test.go # CLI 输出/JSON/用法测试
testdata/ordering_peripherals.json       # 正常：乱序读 + 外设读写顺序与状态变化
testdata/fault_path_slot_reuse.json      # 关键交错：早到故障→分支冲刷→槽位复用→晚回旧请求
README.md
```

## 运行方法

环境：`go version go1.20.2 darwin/arm64`（仅用 Go 1.20 标准库）。

```bash
# 题面要求的验证命令（本仓库实测通过，证据见下文）
go test ./...

# 竞态检测 + 禁缓存复跑
go test -race ./... -count=1

# 覆盖率
go test ./... -count=1 -coverprofile=/tmp/buscover.out

# 格式化/静态检查
gofmt -l .          # 无输出即干净
go vet ./...        # 注：本沙箱策略拦截 go vet/go build/go run，
                    # 但 go test 默认运行一部分 vet 检查且全部通过

# CLI 回放内置合成场景（普通 shell 中）
go run ./cmd/busreplay -scenario testdata/ordering_peripherals.json
go run ./cmd/busreplay -scenario testdata/fault_path_slot_reuse.json
go run ./cmd/busreplay -scenario testdata/fault_path_slot_reuse.json -json
```

> 本会话的沙箱权限策略只放行 `go test` 等少数命令，`go build`/`go run`/
> `go vet`/`go tool` 被拦截，因此没有直接执行独立二进制；CLI 的全部行为
> （含 JSON 解析、flag 解析、两种报告渲染、退出码）由
> `cmd/busreplay/main_test.go` 直接调用 `execute(...)` 对同一份
> `testdata/*.json` 实测断言，`go test ./...` 也会编译 `cmd/busreplay` 包。
> 下文转录即 `go test -v ./cmd/busreplay` 中 `t.Logf` 打印的真实输出。

## 公开 API

导入路径：`buscommitter`（包名 `committer`）。

### 构造与驱动

```go
e := committer.NewEngine(committer.Config{
    QueueCapacity: 8,                         // <=0 时默认 16
    InitialRegs:   map[string]uint64{"r1": 0x1234},
    InitialDevice: map[uint64]uint64{0x20: 0x55},
})

err := e.Submit(committer.Inst{
    Seq: 1, Op: committer.OpLoad,             // 序号必须严格递增
    Reads: []committer.ReadReq{{ID: "R1", Addr: 0x10, Size: 4}},
    ReadDeps: []string{},                    // 可选：提交前必须完成的读请求 ID
    // 外设读：Op: committer.OpPeriphRead, Addr: 0x20, ClearRegs: []string{"r1"}
    // 外设写：Op: committer.OpPeriphWrite, Addr: 0x100, Data: 0xAA
    // 分支：  Op: committer.OpBranch, BranchTaken: true, Target: 100
})

d, err := e.DeliverCompletion(committer.Completion{
    RequestID: "R1", Generation: 0,           // Generation 为总线回带的槽位世代标签，0=不带标签
    OK: true, Data: 0x42,
    Fault: &committer.FaultInfo{Code: committer.FaultBusError, Message: "..."}, // OK=false 时
})
rep := e.Drain()                             // 推进所有当前可提交的指令
res := e.Result()                            // 提交序列/异常/外设记录/审计/最终状态
```

`Engine` 其余观测方法：

- `Binding(seq uint64) (slot int, generation uint64, ok bool)`：查指令绑定的
  槽位与世代（编写带标签事件、验证槽位复用时使用）。
- `QueueDepth() int`：仍在队列中的活指令数。
- `Stopped() bool`：是否已在首个可见异常处终止。
- `Device() *Device`（`Read/Write`）、`Registers() map[string]uint64`：
  场景预置与断言用状态。

`DeliverCompletion` 对未知请求、重复完成、冲刷后旧请求、世代标签不匹配一律
**不返回错误**，而是返回 `Delivery{Applied:false, Ignored:*IgnoredEvent}`
并追加到 `Result.Ignored`；只有空 `RequestID` 这类调用方错误返回
`ErrEmptyRequestID`。`Submit` 的校验错误为可 `errors.Is` 的哨兵：
`ErrSeqOutOfOrder`、`ErrDuplicateSeq`、`ErrQueueFull`、`ErrDuplicateRequest`、
`ErrEmptyRequestID`、`ErrUnknownDependency`、`ErrStaleDependency`
（依赖指向已冲刷指令的请求）、`ErrUnknownOp`、`ErrEngineStopped`。

### 输出结构（`Result`）

- `CommitSequence []CommitEntry`：程序顺序的决策流。每条含 `Seq/Op/Outcome`
  （`committed`/`fault`）、分支 `Redirect`、读完成计数 `TotalReads/
  CompletedReads`、外设记录指针 `Periph`、故障 `Fault/FaultRequestID`。
  最后一条是首个可见异常对应的 `fault` 条目（若有）。
- `FirstException *VisibleException`：`{Seq, Op, RequestID, Fault, CommitIndex}`，
  即程序顺序上最老的存活故障；无异常为 `nil`。
- `Peripherals []PeriphRecord`：外设访问审计，按实际执行（=提交）顺序，含
  `Order/Seq/Kind(read|write)/Addr/Value/DeviceAfter/Cleared[]
  {Name,OldValue}`。
- `Flushed []FlushEntry`：被分支改向或异常中止而未提交的指令，含
  `Reason(branch_redirect|exception)/BySeq/Slot/Generation/
  DiscardedFault`（早到但被丢弃的故障原样保留）。
- `Ignored []IgnoredEvent`：被拒完成事件，`Reason` 取值
  `unknown_request` / `duplicate_completion` / `stale_after_flush` /
  `stale_generation`，并带可读 `Detail`。
- `Registers map[string]uint64`、`Device map[uint64]uint64`：回放结束时的
  寄存器文件与设备寄存器映射（与 Engine 内部是同一 map）。
- `Submitted/CommittedCount/FlushedCount/Stopped` 计数与终止标志。

### 声明式回放

需要把整段交错（提交/完成/ Drain 的精确次序）固化为数据时，用
`RunScript`：

```go
rep, err := committer.RunScript(committer.Script{
    Name: "my-scenario",
    Config: committer.Config{QueueCapacity: 4},
    Actions: []committer.Action{
        {Type: committer.ActionSubmit,    Inst: &inst},
        {Type: committer.ActionComplete,   Completion: &comp},
        {Type: committer.ActionDrain},
    },
})
// rep.Result / rep.Engine / rep.Deliveries / rep.Drains
```

JSON 场景的字段名即结构体的 `json` tag（见 `testdata/*.json`），CLI 与
`scenarios_test.go` 共用同一套解析与执行路径。

## 提交器状态机（实现约定）

1. **入队与发射**：`Submit` 做全部校验后从空闲槽分配槽位，`slot.gen++`
   （首次为 1），把每条 `ReadReq.ID` 绑定到
   `{ownerSeq, slot, issuedGen}` 并登记到全局请求表（冲刷后保留墓碑）。
   指令的全部普通读视为在提交时并行发出。
2. **完成投递**：按 ID 查绑定 → 若事件带 `Generation` 且不等于槽位
   **当前**世代，记 `stale_generation` 拒绝 → 若属主已冲刷/槽位占用人已
   变更/绑定世代不一致，记 `stale_after_flush` 拒绝 → 若该请求已有适用
   完成，记 `duplicate_completion` → 否则恰好应用一次（失败事件把故障挂到
   属主指令）。
3. **Drain 主循环**：只看队首（最老活指令）。未 `settled`（任一自身读或
   依赖请求未收到完成）即停止，等待后续事件。
4. **队首带故障**：输出 `fault` 提交条目与 `FirstException`，引擎置
   stopped，释放队首槽并以 `exception` 原因冲刷全部更年轻队列（保留其
   已到故障），随后所有 `Submit` 返回 `ErrEngineStopped`。
5. **队首正常**：输出 `committed` 条目；若为外设访问，**此刻**执行副作用
   并追加 `PeriphRecord`（读：`device.Read(Addr)` 后把 `ClearRegs`
   所列寄存器清零并记录旧值；写：`device[Addr]=Data`）；出队并释放槽位
   （世代保留到下次分配再递增）。若为 `Branch` 且 `BranchTaken=true`，
   以 `branch_redirect` 冲刷剩余全部更年轻活指令并释放其槽位。
6. 一次 `Drain` 可连续提交多条已就绪指令，直到遇到未就绪队首、异常或队列
   空；调用方通过安排 `DeliverCompletion` 与 `Drain` 的相对顺序精确复刻
   任意乱序/交错。

设计上的显式约定（题面未给定编码处）：序号为严格递增的程序序键；分支是否
改向完全以输入 `branch_taken` 为准，被冲刷的是该分支之后仍在队列中的顺序
推测路径；已提交指令及其外设副作用不回滚；外设读所清除的寄存器由场景通过
`ClearRegs` 声明（对应读目的寄存器状态），设备初值由 `InitialDevice`
注入、未配置地址读为 0。

## 验证范围与实测证据

全部输入均为仓库内合成数据（Go 结构体或 `testdata/*.json`），测试只做
本地功能/交错断言，不接触真实账户、设备或外部系统，不生成任何攻击/利用
载荷。

实际执行（本工作区，Go 1.20.2）：

```text
$ go test ./...
ok  	buscommitter                         0.247s
ok  	buscommitter/cmd/busreplay           0.243s

$ go test -race ./... -count=1
ok  	buscommitter                         0.378s
ok  	buscommitter/cmd/busreplay           0.538s

$ go test ./... -count=1 -coverprofile=/tmp/buscover.out
ok  	buscommitter                         coverage: 95.8% of statements
ok  	buscommitter/cmd/busreplay           coverage: 79.7% of statements

$ gofmt -l .
（无输出）
```

`go test -v` 中全部测试与 Example 均 PASS：根包 14 个顶层 `Test` 函数
（其中 `TestSubmitValidationAndQueueCapacity` 含 7 个子用例、
`TestTestdataScenarios_ReplayAndExpectations` 含 2 个 JSON 场景子用例，
共 9 个子测试）加 1 个可执行 `ExampleEngine_replay`；`cmd/busreplay`
包另有 3 个 CLI 测试。需求点与测试的对应：

| 题面要求 | 实测断言（测试） |
| --- | --- |
| 序号程序序提交；同指令多普通读并行、乱序完成 | `TestCommitInProgramOrder_OutOfOrderParallelReads`、`ExampleEngine_replay`、`TestTestdataScenarios/ordering_peripherals.json` |
| 外设读清除寄存器状态 | `TestPeripheralSideEffects_OrderedAtCommit`（r1 0x1234→0，r2 不变，清除旧值入记录）、脚本场景 r9 清零、CLI 断言 |
| 外设写改变设备并留记录 | 同上（device[0x100]=0xAA、记录字段逐项断言） |
| 外设访问只能在最老且无更早异常时执行 | 同测试中 R1 未完成时 Drain 无任何外设记录/状态变化；`TestOlderFaultWins...AndBlocksPeriph`（seq1 故障后 seq2 外设写不执行、设备不变） |
| 读依赖作为提交门槛 | `TestReadDependenciesGateCommit`（R2 早到仍被队首 R1 阻塞；依赖齐后 1→2→3 连提交并触发外设写）；`.../unknown_dependency`、`.../dependency_on_flushed_request` |
| 新指令先报故障，等老指令决定有效路径；分支改向则故障随冲刷消失 | `TestNewerFaultFirst_TakenBranchFlushesIt`（R3 故障先到且输出为空；R1 完成后提交 1、2 并冲刷 3，`DiscardedFault=bus_error`，`FirstException=nil`） |
| 分支不改向时早到的新故障成为首个可见异常 | `TestNewerFaultFirst_NotTakenBranchBecomesVisible`（轨迹 ok1/ok2/fault3，`FirstException.Seq=3`，引擎 stopped，再 Submit 返回 `ErrEngineStopped`） |
| 老指令故障优先于更早到达的新故障 | `TestOlderFaultWinsOverEarlierNewerFault_AndBlocksPeriph`（R3 故障先到、R1 故障后到；首个可见异常为 seq1/permission；seq2、seq3 以 exception 冲刷，seq3 故障保留为 discarded） |
| 冲刷后槽位复用，晚回旧请求不得更新新指令 | `TestSlotReuse_LateStaleResponseCannotUpdateNewInstruction`（容量 3：seq3 的 slot2/gen1 被 seq6 以 gen2 复用；旧 R3 的旧世代标签→`stale_generation`、无标签→`stale_after_flush`、带当前世代但属主已冲刷→仍拒绝；三次拒绝后 Drain 零提交、队列深度 3；R5/R4/R6 各自完成后才按 4,5,6 提交）；`TestLateResponseAfterFlushBeforeSlotReuse`（复用前晚到同样拒绝）；`TestRunScript_FlushAndStaleReplay`；JSON 场景与 CLI 测试 |
| 提交序列 / 首个可见异常 / 外设记录输出 | 上述全部 `Result` 断言 + `TestExecute_JSONOutputAndUsage`（`-json` 输出含 `commit_sequence`/`peripherals`） |
| 重复/未知完成事件不污染状态 | `TestCompletionAnomalies_DuplicateAndUnknown`（未知、重复各入审计；重复完成不导致双提交） |
| 序号/槽位/请求 ID/Op 等边界与错误 | `TestSubmitValidationAndQueueCapacity`（容量 1 满队 `ErrQueueFull`、提交后释放可复用；7 个哨兵错误子用例） |
| 回放确定性 | `TestRunScript_DeterministicJSON`（同一脚本两次 `Result` JSON 字节一致） |

关键交错场景的真实 CLI 报告（由 `go test -v ./cmd/busreplay` 的日志捕获，
与 `cmd/busreplay` 测试内的子串断言一致）：

```text
== commit sequence (5) ==
  seq=1   op=load         outcome=committed
  seq=2   op=branch       outcome=committed branch_redirect=true
  seq=4   op=load         outcome=committed
  seq=5   op=load         outcome=committed
  seq=6   op=load         outcome=committed
== flushed (1) ==
  seq=3   reason=branch_redirect    by_seq=2 slot=2 gen=1 discarded_fault=bus_error
== peripheral access records (0) ==
== ignored completion events (2) ==
  #3 request=R3     reason=stale_generation     gen=1 event generation 1 does not match slot 2 current generation 2 (request issued at generation 1, owner seq=3)
  #4 request=R3     reason=stale_after_flush    gen=0 request "R3" belongs to seq=3 which was flushed or whose slot 2 was reused
== first visible exception: none ==
== final register state: map[] ==
== final device state: map[] ==
submitted=6 committed=5 flushed=1 stopped=false
```

正常外设场景报告：

```text
== commit sequence (4) ==
  seq=1   op=load         outcome=committed
  seq=2   op=periph_write outcome=committed periph=write addr=0x100 value=0xaa
  seq=3   op=periph_read  outcome=committed periph=read addr=0x20 value=0x55
  seq=4   op=load         outcome=committed
== peripheral access records (2) ==
  #1 seq=2   write addr=0x100    value=0xaa device_after=0xaa cleared=[]
  #2 seq=3   read  addr=0x20     value=0x55 device_after=0x55 cleared=[r1]
== first visible exception: none ==
== final register state: map[r1:0 r2:65535] ==
== final device state: map[32:85 256:170] ==
submitted=4 committed=4 flushed=0 stopped=false
```

## 安全与合规说明

本仓库只实现题面规定的防御性排序/隔离判断（程序序提交、外设访问门控、
故障路径决策、槽位世代防陈旧更新）。所有测试数据均为本地合成输入；代码不
读取凭据、不联网、不上传任何材料、不安装依赖，也不包含任何攻击、漏洞利用
或规避载荷。
