# ringsim —— 事件驱动的环网令牌协议模拟器

纯 Go（Go 1.20.2，仅标准库）实现的确定性事件驱动模拟器，对应题面的令牌环
（token ring）协议。所有输入都是离线合成数据，不访问任何真实账户、设备或
外部系统；不包含任何利用、入侵或绕过载荷，只实现题面规定的防御性协议判断与
安全违例检测。

## 1. 协议模型（题面规则的形式化）

- **环与后继**：N 个节点编号 `0..N-1`，节点 `i` 的后继固定为 `(i+1) mod N`。
- **持权发送**：节点只有持有“当前代”令牌时才能发送。一次发送输出
  `LegalSend` 并附带持权依据 `Basis`；发送完毕把令牌交给后继（输出
  `TokenHandover`）。无令牌时到达的发送请求进入排队，节点一旦持权即依次
  服务，服务完才转交令牌；空闲节点持权停留，不会无故转交。
- **代次与租期**：初始为第 1 代，节点 0 持权。每代记录租期截止时钟
  `LeaseEnd`。逻辑时钟只进不退。
- **分裂与选举**：链路断开（或节点宕机）沿后继方向把环切成多个连通组件。
  租期结束后，每个组件由最小 NodeID 协调者发起选举，投票报文沿环收集组件
  成员确认；只有拿到**原始成员严格多数**（`2*votes > N`，分母固定为建环时的
  N）的一侧才能开启新一代并铸造新令牌，输出 `GenerationOpened` 及多数依据；
  不足多数的一侧输出 `ElectionFailed`，租期未到同样失败。
- **合环与回流**：断链期间链路方向队列保留缓存报文。修复后，旧代缓存令牌与
  迟到的选举确认会回流。节点按代次拒绝旧代报文（`StalePacketRejected`），
  同一 `TokenID` 的重复令牌由去重缓存抑制，避免重复持权。
- **违例检测（只检测、不利用）**：
  - `dual-hold`：同一代有两个及以上存活节点同时持权；
  - `spurious-send`：节点在没有排队请求时仍尝试发送（通过测试钩子模拟）。

模拟器不会阻止这些异常，而是把它们作为 `Violation` 输出，供交错枚举定位
最短前缀。

## 2. 公开 API

### 构造与驱动

| 符号 | 说明 |
| --- | --- |
| `NewRing(n, initialLease, leaseLength int64) *Simulator` | 建 N 节点环，节点 0 持第 1 代令牌 |
| `(*Simulator).Step(e Event) []Output` | 处理一个输入事件，返回新增输出 |
| `(*Simulator).Trace() []Output` | 截至目前的全部输出记录 |
| `(*Simulator).Clock() int64` / `N() int` | 当前逻辑时钟 / 原始成员数 |

### 输入事件（均实现 `Event` 接口）

- `RequestEvent{Node}`：产生一个发送请求。
- `TickEvent{Clock}`：推进逻辑时钟，并在租期到期时触发选举。
- `LinkFaultEvent{A,B}` / `LinkRepairEvent{A,B}`：断开 / 修复相邻双向链路。
- `NodeFaultEvent{Node}` / `NodeRestartEvent{Node}`：宕机（丢失内存令牌、清空
  相邻在途队列，稳定存储的代次保留）/ 重启。
- `DeliverEvent{From,To}`：投递某方向链路队首报文（“收包”事件）。
- `RecvEvent{Node, Packet}`：让节点直接接收一个报文，用于注入回流报文。
- `PumpEvent{Steps}`：按确定性顺序自动投递最多 Steps 个可投递队列报文。

### 输出记录（均实现 `Output` 接口，`Kind()` 给出类型串）

`LegalSend`、`TokenHandover`、`GenerationOpened`、`ElectionFailed`、
`StalePacketRejected`、`Violation`。其中合法发送与开代记录都带 `Basis`
持权/多数依据字段。

### 报文与状态查询

- `NewTokenPacket(gen, seq, leaseEnd, from) Packet`：构造令牌报文（测试注入用）。
- `PacketGeneration(Packet) Generation`。
- `HeldTokenGeneration(id)`、`CurrentGeneration(id)`、`PendingRequests(id)`、
  `IsAlive(id)`、`IsLinkUp(a,b)`、`QueueDepth(from,to)`。
- `DebugForceSendAttempt(id)`：测试钩子，制造无请求却发送的 `spurious-send`。

### 快照续跑

- `(*Simulator).SaveSnapshot() *Snapshot`
- `(*Snapshot).Restore() *Simulator`
- `(*Snapshot).Encode() ([]byte, error)` 与 `DecodeSnapshot([]byte)`：
  基于 `encoding/gob` 的离线序列化，可从中途快照继续。

### 交错枚举

- `CausalEvent{ID, Event, After}`：带因果前驱的独立事件。
- `EnumerateInterleavings(base *Snapshot, events []CausalEvent, limit int)
  (*InterleavingReport, error)`：枚举所有保留因果偏序的全序（拓扑排序 +
  回溯），对每个交错独立续跑，统计违例并给出最短违例前缀
  `ShortestViolatingPrefix`、违例类型与前缀长度。事件数上限
  `MaxEnumerateEvents`（默认 10），超过返回错误以防组合爆炸。

## 3. 运行方法

```bash
go test ./...            # 运行全部测试
go test -race ./...      # 带竞态检测
go test -cover ./...     # 语句覆盖率
go test -v ./...         # 逐用例输出
```

无外部依赖，`go.mod` 仅声明模块 `ringsim` 与 `go 1.20`，不需要联网或安装
第三方包。

## 4. 验证范围（本地合成数据）

测试全部使用构造的合成事件，覆盖题面要求的正常、边界与交错场景：

- 正常路径：持权立即发送与持权依据、发送后令牌转交、无令牌请求排队、持权后
  批量服务、Pump 确定性排空、单节点自环。
- 分裂选举：5 节点断链后多数侧（3/5）开启第 2 代、少数侧（2/5）选举失败；
  4 节点 2/4 不构成严格多数；租期边界（`clock==leaseEnd` 不选举，越过才选举）；
  节点宕机切分后两侧均不足多数、重启恢复连通后再开新代。
- 合环回流：旧代缓存令牌按代次拒绝、迟到/跳跃代次选举确认拒绝、同一
  TokenID 重复令牌抑制、合环采纳新一代后回流旧令牌被拒。
- 故障语义：宕机丢失内存令牌与相邻在途报文、重启保留代次但不复活令牌、
  故障/重启幂等、无效与越界事件被安全忽略。
- 快照续跑：gob 编码/解码后继续施加相同事件，两条输出轨迹用
  `reflect.DeepEqual` 断言完全一致；快照与源实例隔离。
- 违例检测：注入第二枚同代令牌触发 `dual-hold`；测试钩子触发
  `spurious-send`，均校验事件序号与涉及节点。
- 交错枚举：独立事件全序计数（3!=6）、全序因果链只剩 1 种线性化、定位
  `dual-hold`/`spurious-send` 的长度为 1 的最短前缀、同长度前缀字典序决胜、
  枚举上限截断标记、未知前驱/自依赖/重复 ID 的入参校验。

当前 `go test -race -cover` 语句覆盖率约 91%，未覆盖部分主要是不可达兜底
分支、getter 与防御性 nil 检查。所有结论均来自本地实际执行的断言；没有任何
针对真实目标的访问或攻击类测试。

## 5. 关键设计取舍

- 组件划分用“阻挡边累计秩（rank）”：沿后继方向累计跨过的断链/宕机边数，
  同秩节点同属一个组件，从而在环被单条边切开时也能得到互不重叠的两段。
- 选举报文到达组件成员表边界时由控制面直接送回本选举协调者计票，避免报文在
  分裂处被无限缓存；协调者计票入口绕过普通收包的代次检查，因为它处理的是
  本组件旧代视角下的回流确认。
- 每条相邻链路维护两条独立方向 FIFO 队列，断链只置 `Up=false` 而保留队列，
  以真实模拟缓存报文在合环时回流。
