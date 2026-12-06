# wfqreplay

用 Go 1.20.2 实现的固定速率出口、按流权重选包的 WFQ/PGPS 风格回放器。
所有虚拟标记和实际起止时刻都使用 `math/big.Rat` 精确分数，不使用浮点数。

## 实现语义

输入包含链路速率 `Rate`、若干流权重，以及带整数到达时刻、包长和所属流的数据包。

### 1. 理想流体公平时钟

虚拟时钟 `V` 按理想 GPS/流体公平服务器推进。设在时刻 `t` 理想服务器中仍有
积压的流集合为 `B(t)`，权重和为

```text
W(t) = Σ_{f ∈ B(t)} w_f
```

则在一个活跃集合不变的区间内：

```text
dV/dt = Rate / W(t)
流 f 的流体服务速率 = Rate * w_f / W(t)
```

模拟器用精确分数处理两类事件：

- 整数到达时刻；
- 某个流的理想流体积压恰好降为 0 的时刻。

流在理想服务器中变空后立即从 `W(t)` 中移除；即使它的最后一个包仍在真实
出口队列中或正在不可抢占的发送，也不再参与后续虚拟时钟的权重分配。

若所有流都没有理想积压，GPS 服务器空闲，`V` 冻结；真实时间轴直接跳到下一
个整数到达时刻。

### 2. 包的虚拟标记

对同一流按入队顺序（先按到达时刻、再按输入下标稳定排序）处理第 `k` 个包：

```text
VirtualStart  = max(V(arrival), PreviousVirtualFinish[flow])
VirtualFinish = VirtualStart + Length / Weight
```

`Length / Weight` 是精确分数。相同 `VirtualFinish` 的包按 `EnqueueOrder`
决定选择顺序。

### 3. 真实出口回放

真实出口速率为 `Rate`，每个包一次发完且不能中断。调度循环在每个发送边界：

1. 收入所有 `Arrival <= 当前真实时刻` 的包；
2. 队列为空时跳到下一个到达时刻；
3. 从已到达包中选择 `(VirtualFinish, EnqueueOrder)` 最小的包；
4. 记录：

```text
ActualStart  = 当前真实时刻
ActualFinish = ActualStart + Length / Rate
```

发送期间到达的包不会抢占当前包，只在下一个发送边界进入选择。

### 4. 特殊交错区间

结果中的 `IdealEmptyEvents` 记录理想流变空事件；`SpecialIntervals` 显式给出
题面要求的特殊时段：

```text
IdealEmptyAt < 该理想忙碌 epoch 最后一个包的 ActualFinish
```

此时 `[IdealEmptyAt, ActualFinish]` 就是“理想服务器中该流已空，但最后一个
包仍排在真实出口”的区间。核心测试 `TestIdealEmptyWhileLastPacketRemainsAtEgress`
构造了该交错，并断言了精确标记、事件时刻、实际区间和发送顺序。

## 公开 API

模块名：`wfqreplay`，仅使用 Go 标准库。

```go
import "wfqreplay"

in := wfqreplay.Input{
    Rate: 10, // 长度单位 / 时间单位
    Flows: []wfqreplay.FlowSpec{
        {ID: "A", Weight: 1},
        {ID: "B", Weight: 100},
    },
    Packets: []wfqreplay.PacketSpec{
        {ID: "X", Flow: "A", Arrival: 0, Length: 100},
        {ID: "A", Flow: "B", Arrival: 1, Length: 1},
    },
}

result, err := wfqreplay.Schedule(in)
if err != nil {
    panic(err)
}

for _, p := range result.PacketTraces { // 按 Input.Packets 原下标顺序
    fmt.Println(p.ID, p.VirtualStart.RatString(), p.VirtualFinish.RatString(),
        p.ActualStart.RatString(), p.ActualFinish.RatString(), p.SendOrder)
}
fmt.Println(result.SendIDs) // 实际发包顺序
```

主要类型：

- `wfqreplay.Input`
  - `Rate int64`：正整数链路速率。
  - `Flows []FlowSpec`：可选的流 ID 与正整数权重。
  - `Packets []PacketSpec`：包列表。
- `wfqreplay.FlowSpec`：`ID string`、`Weight int64`。
- `wfqreplay.PacketSpec`
  - `ID string`：可空，空则生成 `p<原下标>`。
  - `Flow string`：流 ID，不能为空。
  - `Arrival int64`：非负整数到达时刻。
  - `Length int64`：正整数包长。
  - `Weight int64`：当未在 `Flows` 中定义该流时使用；若两处都给出，必须一致。
- `wfqreplay.Result`
  - `PacketTraces []PacketTrace`：每个输入包一条，保持原输入顺序。
  - `SendOrder []int`：实际发送顺序对应的输入下标。
  - `SendIDs []string`：实际发送顺序对应的包 ID。
  - `IdealEmptyEvents []IdealEmptyEvent`：理想 GPS 流变空事件及精确时刻、V 值。
  - `SpecialIntervals []SpecialInterval`：理想已空而真实最后一包未发完的区间。
- `wfqreplay.PacketTrace`
  - `EnqueueOrder`：按 `(Arrival, InputIndex)` 得到的一基入队序。
  - `VirtualStart`、`VirtualFinish`、`ActualStart`、`ActualFinish`：`*big.Rat`。
  - `SendOrder`：一基实际发送序号。
- `wfqreplay.ErrInvalidInput`：输入校验错误可通过 `errors.Is` 判断。

## 运行方法

要求 Go 1.20.x（开发与实测环境为 `go version go1.20.2 darwin/arm64`）。
无需联网、无需下载第三方依赖。

```bash
go test ./...
go test -count=1 -v ./...
gofmt -l .
```

## 本地合成数据验证范围

所有验证均使用仓库内合成输入和普通 Go 单元测试，不访问网络、真实账户、设备或
外部系统。

已覆盖：

1. **正常同权重场景**：两个同时到达、同标记包按输入/入队序发送。
2. **权重影响选包**：权重 2、长度 10 的包标记为 `5`，优先于权重 1、标记 `10` 的包。
3. **同流多包标记衔接**：验证 `VirtualStart=max(V(arrival), previous Finish)`、
   分数增量 `Length/Weight`、以及发送期间到达的包不可抢占。
4. **分数实际时长**：如速率 4、长度 3 的实际时长为 `3/4`，速率 3、长度 3 为 `1`。
5. **空闲后复算**：第一个忙碌期结束后虚拟时钟冻结；间隔 100 个时间单位后新流
   到达仍能正确生成标记和实际起止时刻。
6. **理想空流与真实出口交错**：高权重小流在理想服务器中于 `1101/1000` 变空，
   但真实出口先被长包占用，该流最后一包到 `101/10` 才发完；另一个在 `t=5`
   到达的流因正确移除已空流权重而得到 `V(5)=49`、标记 `59`。测试同时断言
   `SpecialIntervals`。
7. **到达与理想完成交错**：`TestStaggeredArrivalsAndFractionalTransmission`
   覆盖小包提前排空、真实出口短暂空闲、后续到达与前包完成时刻相接。
8. **选择序独立复核**：`TestScheduleSatisfiesExactReplayInvariantsAndOracleOrder`
   检查每个包的标记增量、实际时长、到达约束、区间不重叠，并用独立的
   `(tag, enqueue order)` 选择 oracle 复算完整发送顺序。
9. **输入乱序与默认 ID**：确认结果切片保持原输入下标，而入队序按到达时间稳定排序。
10. **非法输入**：非正速率、空包列表、空流、负到达、零包长、缺失/冲突权重均返回错误。

实测命令与结果：

```text
$ go test -count=1 ./...
ok  	wfqreplay	0.616s

$ go test -count=1 -cover ./...
ok  	wfqreplay	0.393s	coverage: 94.5% of statements
```

 verbose 运行中上述全部顶层测试及 `TestInvalidInputsAreRejected` 的子用例均为
 `PASS`。`gofmt -l .` 无输出；模块没有第三方依赖。

## 范围说明

本仓库实现题面规定的离线调度计算与防御性输入校验；不包含网络收发、真实链路
驱动、攻击/绕过逻辑或外部服务调用。输入整数使用 `int64`，分数运算使用任意精度
有理数，因此不会因标记分母或时间累加产生浮点误差。
