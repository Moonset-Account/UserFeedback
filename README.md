# nocsim —— 带虚通道的按拍互连模拟器

纯 Go（Go 1.20，无第三方依赖）实现的周期精确（cycle-accurate）片上网络 /
交换机模拟器，面向带虚通道（Virtual Channel, VC）、有限缓冲、固定路由的短轨迹
复查场景。所有输入均为本地合成数据，不访问任何外部系统。

## 一、模型与定时约定

模拟器把网络建模为一组路由器，每个路由器有若干外部双向端口加一个本地注入 /
弹出端口；每个输入端口含 `VCs` 条虚通道，每条 VC 有 `BufCap` 个缓冲槽。

每个仿真周期内部严格按拍初状态决策、拍末提交，顺序为：

1. **信用到账**：上一周期末已满足两拍延迟的信用事件在本拍拍初加入信用池。
2. **虚通道分配（VA）**：缓冲队首的头片为下一跳预约下游输入 VC。预约是
   “流 × 跳”级别的，体片 / 尾片复用头片的预约；尾片离开某 VC 时才释放该 VC。
3. **交换仲裁（SA）**：两级轮询——
   - 本地级：每个输入端口在其各 VC 间轮询选出一个候选微片；
   - 全局级：每个输出端口在请求它的输入端口间轮询，每拍每个输出端口只放行
     一个微片。
   - **只有获胜者推进轮询指针，竞争失败者不移动指针**；无请求时指针保持。
4. **微片穿越**：获胜微片离开当前 VC、占用下游 VC 一个槽并扣减信用；尾片离开
   时释放当前 VC 的预约。
5. **终端注入**：注入时刻为 `t` 的微片在 `t` 拍末进入本地 VC，从 `t+1` 拍起
   才可参与仲裁。同一终端的包按 FIFO 排队，队首阻塞后续包。

### 信用（流控）定时

- 信用池按“下游目的 VC”键控，初值为该 VC 的缓冲容量。
- 微片在 `t` 拍被下游输入端口取走（弹出）后，安排一个在 **`t+2` 拍拍初可用**
  的返还事件，即“下游取走后一拍信用启程、再一拍回到上游”，对应题面“微片被
  下游取走后一拍返回”的两拍往返语义。
- 外部输入 VC 弹出时返还给邻接发送方的池；本地输入 VC 弹出时返还给本路由器
  终端的池。

### 停滞判定

当所有计划注入都已发生、某一整拍没有任何微片穿越、且拍初确有可仲裁微片时，
模拟器构造**等待关系图**（节点为包，边为“谁在等谁的什么资源”），并区分：

- `StallCyclic`：等待图存在环且无在途信用——循环占用（死锁），运行停机；
- `StallCreditPending`：无环（或环可被在途信用打破），且有信用正在返还，
  下一拍信用到账后自动恢复，快照记录恢复拍 `ResumedAt`；
- `StallNoCycleNoCredit`：防御性兜底，正常配置不应出现。

连续两个停滞拍即判定为真正死锁并停机，给出等待环（含包 ID、资源、原因、
是否有在途信用）。

## 二、公开 API

全部类型定义在 `nocsim` 包（`nocsim/sim.go`）。

### 输入

| 类型 / 常量 | 含义 |
| --- | --- |
| `FlitType`（`Head` / `Body` / `Tail`） | 头 / 体 / 尾微片；单微片包可只写 `Head`，其同时充当尾片 |
| `RouterCfg{Name, Ports, VCs, BufCap}` | 一台交换机；本地口自动位于端口下标 `Ports` |
| `LinkCfg{FromRouter, FromPort, ToRouter, ToPort}` | 一条有向链路 |
| `Topology{Routers, Links}` | 路由器与链路集合 |
| `Hop{Router, OutputPort}` | 固定路由的一跳；末跳 `OutputPort = LocalOut(-1)` 表示本地弹出 |
| `PacketCfg{ID, Source, InjectAt, Flits, Route}` | 一个包：唯一 ID、源路由器、注入拍、H/B/T 序列、逐跳路由 |
| `Config{Topo, Packets, RRStart, MaxCycles}` | 完整输入；`RRStart[router][outPort]` 给出各出口轮询起点（外部口编号，本地口用 `LocalOut`），缺省 0 |

### 输出

| 类型 | 含义 |
| --- | --- |
| `Result{CyclesRan, Halted, HaltReason, Packets, Routers, Stalls}` | 一次运行的完整结果 |
| `PacketResult{PacketID, Delivered, DeliveredCycle, InjectedFlits, HopTrace, AssignedVC}` | 每包逐跳穿越时刻、预约的下游 VC、交付状态 |
| `HopCross{Cycle, Router, InputPort, OutputPort, DownstreamVC}` | 一个微片一次穿越的拍、路由器、入 / 出口与下游 VC（弹出时为 -1） |
| `RouterState{Router, Inputs, RRPointer}` | 末态各输入 VC 占用 / 持有者 / 队首，以及各出口轮询指针 |
| `VCState{Occupancy, Holder, HeadPacket, HeadFlit}` | 单条 VC 的末态 |
| `StallSnapshot{Cycle, Kind, CycleChain, Edges, PendingCredits, ResumedAt}` | 一次零进展拍的等待关系诊断 |
| `WaitEdge{From, To, Reason, PendingCredit, Resource}` | 一条等待边（包 ID → 包 ID） |

入口函数：

```go
res, err := nocsim.Run(cfg)   // 校验配置并仿真到全部交付 / 死锁 / MaxCycles
sim, err := nocsim.New(cfg)   // 仅校验并构造运行态（白盒测试可复用）
```

## 三、运行方法

```bash
go test ./...            # 运行全部测试
go test -race ./...      # 带竞态检测
go test ./... -v         # 列出每个用例
go test ./... -count=2   # 重复运行验证确定性
```

## 四、验证范围（均为本地合成输入，离线普通功能测试）

测试文件 `nocsim/sim_test.go`，共 11 个用例：

| 用例 | 覆盖点 |
| --- | --- |
| `TestSinglePacketPipeline` | 单包 H/B/B/T 流水线、逐跳时刻、两拍信用定时、尾片释放、末态排空 |
| `TestHeadTailSingleFlit` | 边界：单微片包既是头又是尾，最低编号 VC 预约 |
| `TestRoundRobinPointer` | 两源合并到同一弹出出口的严格交替仲裁、初始轮询起点、失败者不动指针、每拍每出口最多一个微片 |
| `TestRRPointerDefaultStart` | 缺省（零）轮询起点时输入口 0 先赢 |
| `TestVCReservationContention` | 头片先占下游 VC、尾片离开才释放，第二包必须等待释放 |
| `TestDeadlockCyclic` | 三路由器环 + 单 VC 单槽，构造三包循环占用，断言停机、等待环、无在途信用、VC 仍被持有 |
| `TestTransientStallResumes` | 四路由器链单流，断言单流不会全局死锁、停滞快照均可自恢复 |
| `TestDiagnoseCreditPending` | 白盒构造“VC 被占 + 信用在途”状态，断言等待边、包 ID 映射与信用待定分类 |
| `TestStaggeredInjection` | 错峰注入、终端 FIFO 队首阻塞、按注入顺序交付 |
| `TestValidationErrors` | 非法 flit 序列、路由不以弹出结尾、路由起点错误、重复包 ID、非法容量等配置校验 |
| `TestPointerStaysForLoser` | 后到流加入竞争后严格交替，验证失败请求不扰乱轮询顺序 |

所有时序断言均基于实际仿真输出核对（关键场景先逐拍追踪确认，再固化为
断言），无外部账户 / 设备 / 网络依赖，不包含任何攻击性或漏洞利用内容。

## 五、已知建模边界

- 单周期路由器：VA、SA、穿越在同一拍内完成，未建模多拍流水级；
- 链路信用往返固定两拍，未参数化；
- 弹出口永不反压（终端可无限接收）；
- VA 在多个头片竞争同一下游 VC 时按（路由器、入口、VC）升序确定性裁决。
