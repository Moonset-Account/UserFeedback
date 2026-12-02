# sigcard：双通道签名卡指令状态机

使用 Go 1.20 标准库实现的卡端指令组装、共用确认屏显示、显示代号绑定与签认凭条状态机。两个业务通道拥有独立组装状态，可任意交错送入段；只有某通道的收款方、金额、币种三段全部收齐后，才在共用屏激活待签内容。

模块名：`sigcard`  
Go 版本：`go 1.20`（本机复核工具链为 `go1.20.2 darwin/arm64`）  
依赖：仅标准库，无第三方依赖，不需要联网或安装模块。

## 1. 线格式与消息摘要

每个业务指令固定包含三个逻辑段：

| 段号 | 常量 | 字段 |
|---:|---|---|
| `1` | `SegmentPayee` | 收款方 `Payee` |
| `2` | `SegmentAmount` | 金额 `Amount` |
| `3` | `SegmentCurrency` | 币种 `Currency` |

单个段帧编码为：

```text
+----------------+------------------+-----------------+
| segment number | payload length   | UTF-8 field     |
| 1 byte         | 2 bytes, big endian | length bytes |
+----------------+------------------+-----------------+
```

长度前缀是字段自身的字节长度，上限 `65535`。公开编解码函数：

```go
frame, err := sigcard.EncodeSegment(sigcard.Segment{
    Number: sigcard.SegmentPayee,
    Value:  "星河支付商户",
})

segment, err := sigcard.DecodeSegment(frame)
result, err := card.FeedWire(sigcard.ChannelJia, frame)
```

完整消息的规范字节流是三个连续的长度前缀字段：

```text
u16(len(payee)) + payee + u16(len(amount)) + amount + u16(len(currency)) + currency
```

`FieldSet` 不做 trim、大小写或币种格式归一化，摘要覆盖实际收到的字节：

```go
digest, canonical, err := sigcard.MessageDigest(fields)
// digest 是 canonical 的 SHA-256 小写十六进制；canonical 即上述完整消息字节。
```

段号属于传输定位元数据，不混入完整业务消息摘要；凭条另外携带通道，因此通道和消息内容仍可分别绑定。

## 2. 状态机语义

### 2.1 交错组装与重传

- `Card.FeedSegment(channel, segment)` 按通道维护独立的三段状态。
- 三段可按任意顺序到达，也可以在两个通道之间交错调用。
- 三段全部收到后：
  1. 组装 `FieldSet`；
  2. 计算完整消息 SHA-256；
  3. 为本次屏幕呈现生成显示代号，格式为 `<通道>-<该通道呈现序号四位>`，例如 `甲-0001`、`乙-0001`；
  4. 将该显示设为共用屏当前显示，并通过 `FeedResult.Display` 返回。
- 相同段号、相同字节的重传是幂等的：`FeedResult.Duplicate == true`，不重启组装、不更换显示代号、不改变当前屏幕。
- 相同段号但字节不同，判定为段身份冲突：
  - 当前通道的本次组装被作废并清空；
  - 若冲突段属于当前屏幕通道，共用屏清空；
  - 返回包装 `ErrSegmentConflict` 的 `*Rejection`，稳定错误码为 `SEGMENT_CONFLICT`；
  - 作废后继续送段会得到 `ErrInputInvalidated` / `INPUT_INVALIDATED`；
  - 调用 `ResetChannel(channel)` 后可开始新指令。
- 一个通道的冲突不会影响另一通道的组装、显示或确认。

### 2.2 共用屏切换与显示代号

共用屏同一时刻只有一个 `ActiveDisplay`。

- 某通道最后一段收齐时，自动显示该通道内容，相当于最新完成的通道抢占共用屏。
- `SwitchChannel(channel)` 模拟物理通道切换：
  - 目标通道不是当前屏幕通道时，重新展示其完整消息并签发**新的显示代号**；
  - 目标通道已经在屏上时，返回当前显示，不轮换代号。
- `ShowChannel(channel)` 总是为一次展示创建新的显示代号。
- 因此“甲首次显示 → 切乙 → 退回甲”后，甲的第一次代号（如 `甲-0001`）已成为旧代号；退回甲得到的是 `甲-0002`。

这一语义保证确认事件必须针对按下/送达时屏幕上的那次显示代号，而不能用历史显示代号绕过最新屏幕状态。

### 2.3 确认与签认凭条

物理确认键按下使用：

```go
receipt, err := card.ConfirmCurrent()
```

它在锁内读取当前屏幕代号，等价于“确认键针对按下时的显示代号”。

异步或延迟送达的确认事件使用：

```go
receipt, err := card.SubmitConfirmation(sigcard.ConfirmationEvent{
    ID:   "event-1",
    Code: currentDisplay.Code,
})
```

只有同时满足以下条件才会签发凭条：

1. 卡未拔；
2. 代号非空且确实由本卡签发；
3. 该代号尚未成功签过；
4. 该代号正是共用屏当前代号；
5. 对应通道指令仍完整且未被段冲突作废。

成功的 `Receipt` 包含：

- `Channel`：业务通道；
- `DisplayCode`：本次确认对应的显示代号；
- `MessageDigest`：完整长度前缀消息的 SHA-256；
- `Fields`：收款方、金额、币种原文；
- `ID`、`EventID`、`SignedAt`；
- `Algorithm = "Ed25519"`、`SignerPublicKey`、`Signature`。

签名覆盖 `ReceiptSigningBytes(receipt)` 的确定性长度前缀编码。可用以下方式验证：

```go
ok := receipt.Verify(card.PublicKey())
ok = card.VerifyReceipt(receipt)
```

修改金额、通道、摘要或显示代号后，签名验证会失败。

### 2.4 可区分的拒绝结果

所有状态机拒绝均返回 `*sigcard.Rejection`；它实现 `Unwrap()`，因此可用标准库区分类别：

```go
var rejection *sigcard.Rejection
if errors.As(err, &rejection) {
    switch {
    case errors.Is(err, sigcard.ErrStaleDisplayCode):
        // 旧显示代号：例如甲第一次显示的事件在退回甲并生成新代号后送达。
    case errors.Is(err, sigcard.ErrConfirmationConsumed):
        // 同一显示代号已签过，重复确认/旧确认重放。
    case errors.Is(err, sigcard.ErrCardRemoved):
        // 拔卡后的直接确认，或拔卡前留在队列中的事件在拔卡后处理。
    }
}
```

主要稳定错误码：

| 错误码 | Sentinel | 含义 |
|---|---|---|
| `STALE_DISPLAY_CODE` | `ErrStaleDisplayCode` | 代号曾签发，但不是当前屏幕代号 |
| `CONFIRMATION_CONSUMED` | `ErrConfirmationConsumed` | 代号已产出过凭条 |
| `CARD_REMOVED` | `ErrCardRemoved` | 卡已移除，会话终止 |
| `SEGMENT_CONFLICT` | `ErrSegmentConflict` | 同段号不同字节 |
| `INPUT_INVALIDATED` | `ErrInputInvalidated` | 冲突后当前输入已作废 |
| `UNKNOWN_DISPLAY_CODE` | `ErrUnknownDisplayCode` | 代号从未签发 |
| `NO_ACTIVE_DISPLAY` | `ErrNoActiveDisplay` | 确认键按下时屏幕为空 |
| `NO_COMPLETED_MESSAGE` | `ErrNoCompletedMessage` | 通道三段未收齐就尝试展示 |
| `INVALID_FRAME` | `ErrInvalidFrame` | 长度前缀帧截断、长度不符、尾随字节或非法 UTF-8 |
| `INVALID_SEGMENT_NUMBER` | `ErrInvalidSegmentNumber` | 段号不在 `1..3` |
| `FIELD_TOO_LONG` | `ErrFieldTooLong` | 字段超过 uint16 长度前缀范围 |

### 2.5 拔卡前遗留事件队列

```go
_ = card.EnqueueConfirmation(sigcard.ConfirmationEvent{
    ID:   "left-before-removal",
    Code: display.Code,
})

card.RemoveCard()

results := card.DrainConfirmations()
// 每个结果包含 EventID，以及 Receipt 或 Rejection。
// 拔卡前入队、拔卡后 drain 的事件会得到 Code=CARD_REMOVED。
```

`RemoveCard` 清空当前屏幕并把卡置为移除态，但不删除队列；`DrainConfirmations` 会按 FIFO 处理全部遗留事件，并把每个失败转换成结构化结果，而不是中断整批处理。

`Card` 的导出方法使用互斥锁，可被两个通道的 goroutine 并发调用；并发交错有专门测试并通过 `-race`。

## 3. 公开 API 摘要

### 构造与配置

```go
card := sigcard.NewCard()
card := sigcard.NewCard(sigcard.WithClock(func() time.Time { return fixedTime }))
```

- `NewCard(options ...Option) *Card`
- `WithClock(now func() time.Time) Option`
- `(*Card).PublicKey() ed25519.PublicKey`

### 编解码与摘要

- `type FieldSet struct { Payee, Amount, Currency string }`
- `type Segment struct { Number int; Value string }`
- `const SegmentPayee / SegmentAmount / SegmentCurrency`
- `EncodeFields(FieldSet) ([]byte, error)`
- `EncodeSegment(Segment) ([]byte, error)`
- `DecodeSegment([]byte) (Segment, error)`
- `MessageDigest(FieldSet) (digest string, canonical []byte, err error)`
- `ReceiptSigningBytes(Receipt) []byte`
- `(Receipt) Verify(ed25519.PublicKey) bool`

### 状态机操作

- `FeedSegment(channel Channel, segment Segment) (FeedResult, error)`
- `FeedWire(channel Channel, frame []byte) (FeedResult, error)`
- `ResetChannel(channel Channel) error`
- `ShowChannel(channel Channel) (Display, error)`
- `SwitchChannel(channel Channel) (Display, error)`
- `ConfirmCurrent() (Receipt, error)`
- `SubmitConfirmation(event ConfirmationEvent) (Receipt, error)`
- `EnqueueConfirmation(event ConfirmationEvent) error`
- `DrainConfirmations() []ConfirmationResult`
- `ActiveDisplay() (Display, bool)`
- `LatestDisplay(channel Channel) (Display, bool)`
- `PendingConfirmationEvents() []ConfirmationEvent`
- `Receipts() []Receipt`
- `VerifyReceipt(Receipt) bool`
- `RemoveCard()`
- `IsRemoved() bool`

通道可以使用任意非空字符串；包内提供 `ChannelA="A"`、`ChannelB="B"`、`ChannelJia="甲"`、`ChannelYi="乙"` 便于测试和示例。

## 4. 快速示例

```go
package main

import (
	"fmt"

	"sigcard"
)

func main() {
	card := sigcard.NewCard()
	jia := sigcard.FieldSet{
		Payee:    "星河支付商户",
		Amount:   "1280.50",
		Currency: "CNY",
	}
	values := []string{jia.Payee, jia.Amount, jia.Currency}

	for number, value := range values {
		result, err := card.FeedSegment(sigcard.ChannelJia, sigcard.Segment{
			Number: number + 1,
			Value:  value,
		})
		if err != nil {
			panic(err)
		}
		if result.Complete {
			fmt.Println("screen code:", result.Display.Code)
			fmt.Println("digest:", result.Display.Digest)
		}
	}

	receipt, err := card.ConfirmCurrent()
	if err != nil {
		panic(err)
	}
	fmt.Printf("receipt=%s channel=%s code=%s digest=%s\n",
		receipt.ID, receipt.Channel, receipt.DisplayCode, receipt.MessageDigest)
}
```

也可以直接发送真实长度前缀帧：

```go
frame, _ := sigcard.EncodeSegment(sigcard.Segment{
	Number: sigcard.SegmentPayee,
	Value:  "Nordic Vendor AB",
})
result, err := card.FeedWire(sigcard.ChannelB, frame)
```

## 5. 运行方法

在当前工作区根目录执行：

```bash
go test ./...
```

查看每个测试的详细断言输出：

```bash
go test -v ./...
```

执行竞态检测：

```bash
go test -race -count=1 ./...
```

查看覆盖率：

```bash
go test -count=1 -cover ./...
```

格式化检查：

```bash
gofmt -l .
```

本实现只使用 Go 标准库，`go.mod` 中没有外部依赖，不需要联网下载模块。

## 6. 本次实际验证范围与证据

以下结果来自当前工作区的本地合成数据测试，未连接真实卡、网络目标或凭据服务。

已实际执行并通过：

```text
$ go test -count=1 ./...
ok  	sigcard	0.412s

$ go test -race -count=1 ./...
ok  	sigcard	0.464s

$ go test -count=1 -cover ./...
ok  	sigcard	0.419s	coverage: 90.8% of statements
```

`gofmt -l .` 无输出，表示所有 Go 文件格式符合 `gofmt`。

测试文件：

- `wire_test.go`
  - 三段及中文 UTF-8 字段的帧编解码往返；
  - 手工构造长度前缀字节，校验完整消息规范字节和 SHA-256 摘要；
  - 短帧、未知段号、长度不符、尾随字节、非法 UTF-8；
  - 段号越界、字段超过 uint16；
  - 最大 `65535` 字节负载往返。
- `card_test.go`
  - `TestPromptScenarioInterleavingSwitchStaleConfirmationAndRemoval`：完整复现题面主场景：
    1. 甲、乙通道前两段交错送入；
    2. 甲最后一段收齐并显示 `甲-0001`；
    3. 相同段重传幂等且不换屏；
    4. 乙收齐后切到 `乙-0001`；
    5. 退回甲得到新代号 `甲-0002`；
    6. 送达第一次甲显示 `甲-0001` 的确认事件，断言 `STALE_DISPLAY_CODE` / `ErrStaleDisplayCode`，且不产生凭条；
    7. 当前甲屏 `ConfirmCurrent()` 成功，凭条绑定甲通道、甲完整消息摘要和 `甲-0002`，Ed25519 签名验证通过；
    8. 重复确认得到 `CONFIRMATION_CONSUMED` / `ErrConfirmationConsumed`；
    9. 切乙并确认新乙代号，验证第二通道完整消息；
    10. 为新的甲展示 `甲-0003` 入队一个拔卡前事件；
    11. `RemoveCard()` 后，直接确认和 `DrainConfirmations()` 中的遗留事件均得到 `CARD_REMOVED` / `ErrCardRemoved`；
    12. 断言 stale、consumed、removed 三类拒绝码互不相同。
  - `TestSegmentConflictInvalidatesInputAndKeepsOtherChannelUsable`：中间段相同重传继续；同段号异字节触发冲突；作废后拒绝后续段；乙通道不受影响；`ResetChannel` 后甲恢复；显示后冲突清屏；乙仍可切换并签认。
  - `TestWireDeliveryRetransmissionAndMalformedFrame`：通过长度前缀字节完成组装、幂等重传、冲突和畸形帧拒绝。
  - `TestConfirmationLifecycleAndQueueResults`：空屏、未知代号、空代号、未完成展示、空通道；队列成功、重放、未知事件三种结果；凭条篡改和零公钥验证失败。
  - `TestShowChannelAlwaysMintsFreshPresentation`：显式重新展示同一通道会轮换显示代号；切回已在屏通道保持当前代号。
  - `TestConcurrentInterleavedChannelFeeds`：两个通道共六个段由 goroutine 并发送入，等待完成后校验两个通道的摘要。

验证边界包括中文多字节 UTF-8、空字符串字段的编解码、uint16 最大长度、乱序/交错段、重复重传、字节冲突、旧代号、重复签认、队列遗留事件和拔卡生命周期。测试使用的收款方、金额、币种均为本地合成数据。
