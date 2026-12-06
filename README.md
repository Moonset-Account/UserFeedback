# 承诺引用解析器（Promise Reference Resolver）

为消息中间件实现的 **promise pipelining（承诺管道化）引用解析器**，纯 Go 1.20
实现，无任何第三方依赖、无网络访问、无 goroutine，全部行为可在本地用合成数据
确定性复现。

## 它解决什么问题

调用方可以在一个远程请求的**答复还没回来之前**，就把后续调用发送到“这个答复
的某个结果字段”上。解析器负责：

1. 登记这些暂时无法派发的调用，记录它们指向的待决答复承诺与字段路径；
2. 在承诺结清（返回对象 / 返回错误 / 转交另一承诺）后解析字段路径并真正派发；
3. 维护每条承诺当前仍有多少引用，使“提前释放”可被观测；
4. 处理取消与释放消息，保证一条调用的取消不会撤掉别人的请求。

## 公开 API

类型定义见 `messages.go`，状态机实现见 `resolver.go`。

### 构造

| 符号 | 说明 |
| --- | --- |
| `New(objects []ObjectDef) (*Resolver, error)` | 用合成对象拓扑构造解析器。对象字段可指向另一对象，也可指向某承诺的字段；字段允许前向引用稍后才由 `Send` 创建的承诺。 |

### 输入消息（按中间件队列顺序逐条调用）

| 方法 | 对应消息 | 语义 |
| --- | --- | --- |
| `Send(req Request) (PromiseID, error)` | 请求 | 登记调用并返回其答复承诺 ID（约定为 `"p:"+请求ID`）。目标为待决承诺字段时进入等待并持有一条引用；目标已可解析时立即派发。 |
| `ReplyObject(p, obj)` | 对象答复 | 用具体对象结清承诺，级联派发等待者。 |
| `ReplyError(p, reason)` | 错误答复 | 拒绝承诺，原因沿依赖传播给所有等待调用。 |
| `ReplyForward(p, target)` | 转交答复 | 把 `p` 转交给另一承诺（可仍待决），引用与等待者整体迁移；识别闭环并以 `FailureCycle` 结清环上承诺。 |
| `Cancel(id)` | 取消 | 取消一条**尚未派发**的调用，只释放它自己持有的引用，不触碰别人的请求；已派发/已结清的调用返回 `ErrUnknownRequest`。 |
| `Release(p)` | 释放消息 | 放弃对承诺持有的一条引用；计数降到零以下返回 `ErrOverReleased`。 |

### 输出与观测

| 方法 | 说明 |
| --- | --- |
| `Events() []Event` | 按产生顺序返回事件流：`EventCall`（实际派发）、`EventFail`（失败/取消结清）、`EventRelease`（对象随引用归零释放）。 |
| `RefCount(p) int` | 某条承诺当前仍有的引用数量，未知承诺返回 `-1`。 |
| `RefCounts() map[PromiseID]int` | 全部承诺引用计数快照。 |
| `IsReleased(p) bool` | 承诺引用是否曾降到零——**提前释放检测点**。 |
| `CallStatus(id) string` | 调用状态：`pending` / `dispatched` / `failed` / `canceled`。 |

### 关键数据类型

- `Ref{Object}` 表示具体对象目标；`Ref{Promise, Path}` 表示待决答复承诺的字段
  路径目标，`Path` 为空表示承诺根对象本身。
- `Request.After` 声明调用方给定的先后约束：本调用必须在这些请求都派发之后
  才能派发；前件失败/取消会把原因传播给本调用。
- `Failure.Code`：`rejected`（前件错误传播/协议错误）、`canceled`（派发前取消
  或命中已提前释放的承诺）、`cycle`（转交闭环）。

## 核心语义与设计要点

- **每个登记调用只派发一次**；多个引用最终落到同一对象时，各调用独立各派发
  一次，事件按“登记顺序 + After 约束”确定排序。
- **失败沿依赖传播、独立支路继续**：一个承诺被拒绝只影响等待它的调用，
  不影响可独立解析的支路。
- **转交（forward）**：引用计数与等待者列表整体迁到转交链末端的实体承诺；
  转发节点计数槽位迁空并标记 `IsReleased`，后续扣减一律规范化到实体承诺，
  杜绝在已迁空节点上重复扣减。
- **闭环识别**：转交时沿 forward 链检测回到链上（含自环），环上承诺统一以
  `FailureCycle` 拒绝并结清全部等待者。
- **字段路径中的嵌套承诺**：字段可内嵌另一承诺及其相对路径；解析在该承诺处
  挂起并保留“剩余路径”，承诺结清后继续走剩余路径，支持多跳等待。
- **引用计数不变量**：等待者持有的引用在派发、失败、取消或转交迁移时按规则
  转移/释放；待决承诺引用归零即标记释放，再被引用时无法结清，调用以
  `canceled` 失败；对象承诺引用归零产生 `release` 事件。
- **确定性**：单线程、无随机、无 map 遍历依赖的输出顺序；级联扫描固定按登记
  顺序，任何一步变化后从头重新扫描直到不动点。

## 运行方法

```bash
go test ./...          # 运行全部测试
go test -v ./...       # 查看每个用例
go test -race ./...    # 竞态检测（实现无并发，应干净通过）
gofmt -l .             # 格式检查，应无输出
```

## 验证范围

全部测试仅使用本地合成的对象拓扑与消息序列，不接触真实账户、设备或外部系统，
不包含任何攻击、漏洞利用或绕过用例。`resolver_test.go` 覆盖：

| 测试 | 覆盖的题面要求 / 边界 |
| --- | --- |
| `TestDirectObjectDispatch` | 直接对象目标立即派发；答复承诺初始引用计数 |
| `TestPipelinedFieldPath` | 答复回来前先发往待决答复字段；答复后按路径派发 |
| `TestMultipleRefsSameObjectDispatchOnceEach` | 多引用汇聚同一对象，每条调用恰好派发一次 |
| `TestFailurePropagatesIndependentBranchesContinue` | 失败原因沿依赖传播；独立支路继续 |
| `TestAfterOrderingConstraint` | 调用方给定先后约束的派发顺序 |
| `TestCancelOnlyAffectsOwnCall` | 取消未派发调用不撤掉别人的请求/引用 |
| `TestCancelPropagatesToDependents` | 取消前件向依赖调用传播 canceled |
| `TestEarlyReleaseObservedByRefCount` | 提前释放可由引用计数/`IsReleased` 观测；过度释放报错 |
| `TestReleaseEventAfterObjectSettlement` | 对象承诺引用归零产生 release 事件 |
| `TestForwardToPendingPromise` | 转交给待决承诺：引用与等待者迁移后正确派发 |
| `TestForwardToSettledObject` | 转交给已以对象结清的承诺，等待者立即派发 |
| `TestForwardToRejectedPromise` | 转交给已拒绝承诺，等待者收到拒绝原因 |
| `TestForwardCycleRejectsWaiters` / `TestForwardSelfCycle` | 转交闭环与自环识别，等待者以 cycle 结清 |
| `TestMultiHopForwardChain` | 多跳转交链下的路径解析与计数迁移 |
| `TestInterleavedMessageSequence` | 发送/释放/取消/答复穿插到达的交错场景 |
| `TestNestedPromiseInsideField` | 字段内嵌待决承诺，结清后沿剩余路径继续解析 |
| `TestMissingFieldFailsCall` | 字段路径不存在时调用以 rejected 失败、不挂起 |
| `TestDiamondOrdering` | 菱形依赖下汇合调用满足全部 After 约束且只派发一次 |
| `TestProtocolErrors` | 重复请求/重复答复/未知承诺/未知对象等协议错误 |

## 复核记录

- 实测命令 `go test -count=3 -race ./...` 全部通过；`gofmt -l .` 无输出。
- 开发过程中通过临时诊断测试复现并修复了三个真实缺陷，诊断用例已删除：
  转交后在已迁空节点重复扣减导致负计数、等待者恢复时丢失剩余字段路径、
  字段内嵌承诺的相对路径未与外层剩余路径拼接。
- `go vet` 在当前沙箱中需要额外授权未能执行；以 `go test`（含编译）与
  `-race` 作为替代实测证据，无未使用的函数或变量残留。
