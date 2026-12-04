# l2topology：二层交换域拓扑重选仿真

一个用 Go 1.20 实现的小型二层交换域（简化 RSTP）确定性仿真器。所有协议
消息都进入一个可控的 FIFO 队列，外部可以**逐事件推进**，在每一步后检查
端口角色、转发状态与实际转发边，从而逐步看清一次二层拓扑重选的全过程。

## 模型与题面对应关系

### 通告比较顺序（`Vector.Less`）

每个通告向量按以下顺序做字典序比较，顺序靠前的字段优先：

1. 根编号 `Root`
2. 累计端口代价 `Cost`
3. 发送桥编号 `Sender`
4. 发送端口编号 `Port`

桥把“自身为根、代价 0”的向量与所有启用端口上收到的通告（加链路代价后）
比较，选出根端口（RP）；其余端口在各自链路段上用**本端口通告向量与对端
通告向量逐段比较**，通告更优者为指定端口（DP），更差者为替代端口（ALT）。
向量完全相同时由发送桥编号、再由端口编号决胜。

### Proposal / Agreement 同步握手

启用新的桥间转发边之前：

1. 指定端口先保持 **Discarding**，发出带单调递增**提议轮号**的 `Proposal`；
2. 对端若因此选定该端口为根端口，先执行 **Sync**：把本桥除新根端口和边缘
   端口之外的所有指定端口停止转发，消除会冲突的旧下游；
3. 对端回带**对应提议轮号**的 `Agreement`，自己先进入转发；
4. 提议方只在 `Agreement` 轮号与当前在途提议轮号一致时才进入转发。
   确认途中根路径再次变化会推进轮号，旧轮号的确认到达后计入
   `Stats.StaleAck` 并被拒绝，转发图保持无环。

边缘端口（`AddEdgePort`）不参与任何握手，创建后立即转发。

### 可控消息队列与过期

- `Step()` 处理队首一个事件，`Drain()` 排尽队列，`Pending()`/`PendingLen()`
  查看待处理事件；
- `Tick()` 让当前指定端口发送普通 Hello（轮号 0，不触发握手）；
- `ScheduleExpire(b, p)` 安排端口通告过期事件。每个端口持有通告代次
  （`infoGen`），收到新通告或断链时代次推进；过期事件只在代次仍匹配时
  生效，因此“在途的旧过期事件”不会误清新通告（计入 `Stats.Rejected`）。

### 链路操作

`Connect` 建立的链路默认断开；`LinkUp`/`LinkDown` 恢复或断开（断链两端立即
停止转发、清除通告与握手记忆，在途消息到达时计入 `Stats.Dropped`）；
`SetCost` 改变在用链路代价并立即重新选路。

## 公开 API

| API | 作用 |
| --- | --- |
| `New() *Sim` | 创建空仿真器 |
| `AddBridge(id BridgeID) error` | 加入桥 |
| `AddEdgePort(b, p) (LinkID, error)` | 加边缘端口，立即转发 |
| `Connect(aB, aP, bB, bP, cost) (LinkID, error)` | 建立默认断开的桥间链路 |
| `LinkUp(id) / LinkDown(id) error` | 恢复 / 断开链路 |
| `SetCost(id, cost) error` | 修改链路代价 |
| `Step() (string, error)` | 处理队首事件，返回事件描述 |
| `Drain() int` | 排尽队列，返回处理事件数 |
| `Pending() []string` / `PendingLen() int` | 查看待处理事件 |
| `Tick()` | 指定端口发送普通 Hello |
| `ScheduleExpire(b, p) error` | 安排通告过期事件 |
| `ForwardingEdges() []ForwardingEdge` | 列出当前实际转发边（含边缘边） |
| `HasCycle() bool` | 桥间转发边无向图回环检测（边缘边不计） |
| `RootOf(b) BridgeID` | 查询桥当前选出的根 |
| `Ports() []PortView` | 全部端口角色/状态快照 |
| `Stats() Stats` | 处理、丢弃、过期、陈旧确认等计数 |
| `Snapshot() string` | 可读的角色/状态文本 |

类型 `Vector`、`BPDU`、`Role`（`RoleRoot/RoleDesignated/RoleAlternate`）、
`State`（`StateDiscarding/StateForwarding`）、`Kind`
（`KindProposal/KindAgreement/KindHello`）均为导出类型。

## 运行方法

```bash
go test ./...          # 运行全部测试
go test -race ./...    # 竞态检测
go test -cover ./...   # 覆盖率（当前约 88%）
go test ./... -v       # 查看逐用例结果
```

仅使用 Go 标准库，无外部依赖，不需要联网。

## 验证范围（本地合成数据）

测试全部位于 `l2sim/sim_test.go`，使用合成拓扑，逐步断言且每个中间状态都
检查 `HasCycle()`：

| 测试 | 覆盖场景 |
| --- | --- |
| `TestVectorOrdering` | 四级比较顺序的字典序边界 |
| `TestTwoBridgeHandshakeStepByStep` | 正常握手逐步推进：提议前不转发 → 对端同步单边转发 → 轮号确认后双向转发 |
| `TestEdgePortImmediateForwarding` | 边缘端口立即转发且不参与回环 |
| `TestTieBreakByBridgeAndPortID` | 同向量时按发送桥/端口编号决胜出 DP 与 ALT |
| `TestLineTopologyFailover` | 链路断开后分量重选最小根、恢复后回到全局最小根 |
| `TestExpiryAndStaleExpireGeneration` | 旧代次过期事件被拒；真实过期后替代路径提升为根端口 |
| `TestStaleAckWhileRootPathChanges` | **题面核心交错**：确认途中根路径再换一次，陈旧确认被拒（断言 `StaleAck` 计数），全过程无环，二次换路与故障切换仍收敛 |
| `TestPartitionReconnect` | 两个独立分量各自选根，合并后收敛到全局最小根 |
| `TestQueueControlAndDroppedMessages` | 空队列报错、断链后在途消息全部丢弃 |
| `TestInputValidation` | 重复桥/端口、非正代价、未知 id 等非法输入 |
| `TestRandomMeshNoCycleAtEveryStep` | 固定随机种子的 6 节点全连接网格，200 次随机启用/断链/改代价交错，每一步无环；排尽后每个连通分量连到分量内最小根，全恢复后全网根为 0 |

**收敛不变量**：消息排尽后，每个物理连通分量内所有桥的 `RootOf` 都等于
该分量内最小桥编号（测试辅助函数 `assertComponentRoots` 断言）。

## 已知边界

- 仿真为单线程确定性模型，不模拟真实时延、丢包或定时器，时序完全由队列
  与外部调用控制；
- 每条链路建模为点到点链路，不实现共享介质选举；
- `go vet` 在当前沙箱中需要额外授权未能执行，静态正确性以 `go build`、
  `go test -race` 与全部断言通过为实测依据。
