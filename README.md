# secretlink — 双路 XOR 份额的有序接收、校验与发布组件

保密链路把一条定长消息 `M` 拆成两个异或份额：随机掩码 `R` 走 A 路
（`PositionRouteA = 0`，载荷为 `R`），`M XOR R` 走 B 路
（`PositionRouteB = 1`）。接收侧 `secretlink.Receiver` 按
`(流代号 StreamID, 序号 Seq, 批次代号 BatchID, 份额位置 Position)`
接收份额；只有同一批次的两个位置都到齐、XOR 重建出整条消息、且注入的
可信侧校验函数通过后，才按流内序号顺序向订阅者公布。

本仓库是一个纯 Go 标准库实现，`go.mod` 声明 `go 1.20`，在 **Go 1.20.2
darwin/arm64** 下实测通过；不依赖任何第三方包，测试全程使用本地合成数据
（HMAC-SHA256 作为“可信侧认证值/签认”的替身，确定性 SHA-256 派生掩码），
不联网、不读取凭据。

## 题面要求与实现对照

| 题面要求 | 实现位置 / 行为 |
| --- | --- |
| 定长消息拆为两个异或份额分路传送 | `Delivery.Position` 为 `0/1`；完成时 `XOR(A,B)` 重建；`WithMessageSize(n)` 可强制定长，未配置时要求两路等长 |
| 两路都到齐并验证后才能公布 | `receiveLocked` 仅在同批次两个槽位都非空时重建并调用 `MessageVerifier`；校验失败返回 `ErrVerificationFailed` 且不发布；未注入校验器时 fail-closed 返回 `ErrNoVerifier` |
| 输入含流代号、批次代号、份额位置、字节串、整条消息认证值 | 公开结构 `Delivery{StreamID, Seq, BatchID, Position, Data, Auth}` |
| 校验函数可注入 | `New(secretlink.WithMessageVerifier(fn))`，签名 `func(message, auth []byte) bool` |
| 按流和序号接收 | 每个 `StreamID` 独立维护序号闸门 `nextSeq`、已确认集、跳过集与序号状态 |
| 先到的后续序号要等前序成功或收到签认的明确跳过 | 验证通过的后续序号进入 `StatusReady` 等待；`advanceLocked` 从 `nextSeq` 起释放连续前缀：前序已发布或已有验签通过的 skip 才放行，一次调用可级联按序发布多条 |
| 签认的明确跳过 | `Receiver.Skip(SkipRequest{StreamID, Seq, Proof})` 经可注入 `SkipVerifier` 验签；伪造 proof 返回 `ErrSkipRejected`；重复 skip 幂等 |
| 同一位置出现不同字节时封住这一条 | 同 `(BatchID, Position)` 已存字节与新字节 `!bytes.Equal` 时，把整个批次置为 `sealed`，返回 `*ConflictError`（`errors.Is(err, ErrConflictSealed)`）；若该批次已有“已验证但未排序发布”的消息，立即撤回 |
| 等待可信侧提供替换批次 | 替换批次以**新的 `BatchID`** 走同一个 `Receive` 路径提交；密封批次冻结，任何对它的后续投递返回 `ErrBatchSealed` |
| 两路旧份额都不能借给新批次 | 装配严格按 `BatchID` 建键，代码中不存在跨批次配对路径；测试显式证明 `oldA XOR newB`、`oldB XOR newA` 都不等于原消息 |
| 重复送达相同字节只是补传 | 同位置 `bytes.Equal` 时返回 `StatusRetransmitted`，不改状态、不触发校验/发布；已确认序号的任何重放返回 `StatusAlreadyConfirmed` |
| 掉电前导出状态、重载后已确认消息不二次公布 | `ExportSnapshot/ExportJSON` 导出深拷贝状态（含 `confirmed` 集合与 `nextSeq`）；`LoadSnapshot/LoadJSON` 恢复；已确认序号不会再次 emit；重放旧份额得到 `ErrAlreadyConfirmed` |
| 并发安全 | `Receiver` 内部互斥锁保护全部状态；订阅回调在锁外调用；`go test -race` 通过 |

## 运行方法

```bash
# 在本工作区根目录（含 go.mod）执行
go test ./...            # 全部单元/边界/交错/恢复测试 + Example
go test -v ./...         # 逐条用例输出
go test -race ./...      # 竞态检测（本机已实测通过）
go test -vet=all ./...   # 全量 vet 分析器（本机已实测通过）
go test ./... -count=3   # 重复运行验证稳定性
```

实测结果（本仓库当前内容）：`go test ./... -v` 中 **38 个 `--- PASS`
（含子测试与 `ExampleReceiver_Receive`），0 个 `--- FAIL`**；
`go test -race ./...` 输出 `ok secretlink`；`go test -vet=all -count=3 ./...`
输出 `ok secretlink`。

## 公开 API

### 构造与配置

```go
r := secretlink.New(
    secretlink.WithMessageVerifier(func(message, auth []byte) bool {
        // 例如 hmac.Equal(hmacSHA256(key, message), auth)
        return true
    }),
    secretlink.WithSkipVerifier(func(stream string, seq uint64, proof []byte) bool {
        // 校验可信侧对 (stream, seq) 的签认
        return true
    }),
    secretlink.WithMessageSize(16), // 可选：强制每条消息/份额长度
    secretlink.WithStartSeq(1),     // 可选：流的起始序号，默认 1
)
```

- `New(opts ...Option) *Receiver`
- `WithMessageVerifier(v MessageVerifier) Option`：必需的消息认证函数；不注入时
  配对完成也会以 `ErrNoVerifier` 失败，绝不发布未验证内容。
- `WithSkipVerifier(v SkipVerifier) Option`：跳过签认校验；不注入时 `Skip`
  返回 `ErrNoSkipVerifier`。
- `WithMessageSize(n int) Option`：固定消息长度；投递长度不符返回
  `ErrLengthMismatch`。设为 0（默认）则按份额实际长度推断并要求两路等长。
- `WithStartSeq(seq uint64) Option`：每个流的序号起点，默认 `1`；闸门检查
  `[StartSeq, 被寻址序号)` 的全部前序。

### 接收份额

```go
rc, err := r.Receive(secretlink.Delivery{
    StreamID: "stream-1",
    Seq:      1,
    BatchID:  "batch-001",
    Position: secretlink.PositionRouteA, // 或 PositionRouteB
    Data:     shareA,                     // R 或 M XOR R
    Auth:     macOfWholeMessage,          // 可信侧整条消息认证值
})
// rc.Status: accepted | ready | published | retransmitted |
//             sealed | already-confirmed | verify-failed | skipped
// rc.Published: 本次调用级联释放的消息（按流内序号有序）
```

- `Receive(d Delivery) (Receipt, error)`：校验输入 → 按键存取份额 → 配对重建
  校验 → 推进排序闸门 → 锁外向订阅者发布。
- 错误均为可 `errors.Is` 的哨兵（`ErrInvalidStream`、`ErrInvalidBatch`、
  `ErrInvalidPosition`、`ErrEmptyShare`、`ErrLengthMismatch`、
  `ErrShareLengthMismatch`、`ErrVerificationFailed`、`ErrConflictSealed`、
  `ErrBatchSealed`、`ErrAlreadyConfirmed`、`ErrNoVerifier`、`ErrNoSkipVerifier`、
  `ErrSkipRejected` 等）；冲突时返回 `*ConflictError`，其字段含
  `StreamID/Seq/BatchID/Position/Existing/Incoming`。

### 签认跳过

```go
rc, err := r.Skip(secretlink.SkipRequest{
    StreamID: "stream-1",
    Seq:      2, // 明确不再等待的前序序号
    Proof:    signedSkipProof,
})
```

验签通过后该序号标记为 `skipped` 并推进闸门；若因此释放了更早验证完成的后续
消息，`rc.Status == StatusPublished` 且 `rc.Published` 为有序消息列表。

### 订阅

```go
unsubscribe := r.Subscribe(func(m secretlink.Message) {
    // m.StreamID / m.Seq / m.BatchID / m.Data(重建明文) / m.Auth
})
defer unsubscribe() // 幂等，可重复调用
```

回调在锁外执行，允许在回调中调用 `ExportSnapshot` 等方法；同一次状态转移
释放的多条消息按序号顺序投递。

### 状态导出 / 重载（掉电恢复）

```go
jsonBytes, _ := r.ExportJSON()          // 或 snap := r.ExportSnapshot()
// ... 写入稳定存储、掉电、重启 ...
r2 := secretlink.New(secretlink.WithMessageVerifier(v))
if err := r2.LoadJSON(jsonBytes); err != nil { ... } // 或 r2.LoadSnapshot(snap)
```

- `Snapshot{Version: 1, Streams map[string]*StreamSnapshot}`：含每个流的
  `next_seq` 闸门游标、`confirmed`（已发布记录，去重权威）、`skipped`（验签
  跳过记录）、全部序号下的批次装配（两个份额槽、auth、密封状态、验证结果与
  已重建明文）。
- `LoadSnapshot` 用快照整体替换当前状态并跑一次闸门；版本不符返回
  `ErrSnapshotVersion`，nil 返回 `ErrNilSnapshot`，坏 JSON 返回包装错误。
- 已确认序号恢复后不会再向订阅者发出；对其重放投递一律
  `ErrAlreadyConfirmed`。

### 观察与工具

- `r.HasPublished(streamID string, seq uint64) bool`
- `r.Inspect(streamID string, seq uint64) (SeqView, bool)`：返回
  `Phase`（`unknown/receiving/verify-failed/ready/published/skipped/sealed`）
  与每个 `BatchView{BatchID, HasPosition[2], Sealed, SealReason, Verified,
  VerifyFailed}`，供运维/测试断言密封与替换进度。
- `secretlink.XOR(a, b []byte) ([]byte, error)`：公开的等长异或原语。
- `Status.String()` / `Phase.String()` 提供稳定文本名。

完整可运行示例见 `example_test.go`（`ExampleReceiver_Receive`，随
`go test` 执行并校验输出）。

## 验证范围（均为本地合成数据 + 实际断言）

`secretlink_test.go` 与 `recovery_test.go` 覆盖：

1. **正常场景**：A→B 与 B→A 两种到达顺序下，双路齐全 + HMAC 校验通过，
   订阅者恰好收到一条内容/身份/auth 全部正确的消息；`Example` 端到端输出断言。
2. **校验边界**：错误 auth 标签、传输中篡改单个份额字节但携带正确标签、
   校验器恒假、未注入校验器四种情况均不发布且返回对应错误/相位。
3. **顺序与交错**：seq2 先完整到达只进入 `ready`；seq1 到达后级联按
   `[1,2]` 发布；逐份额交错到达（seq2-A、seq1-A、seq2-B、seq1-B）结果顺序
   仍为 `[1,2]`。
4. **签认跳过**：合法 skip 释放等待中的 seq2；伪造 proof 被拒且状态不变；
   未注入 skip 校验器报错；seq1、seq2 两个缺口需分别签认后才释放 seq3；
   skip 幂等。
5. **冲突密封与替换批次**：同位置不同字节产生 `*ConflictError` 且批次
   `sealed`；密封批次的任何后续投递（原字节补传、另一路）均 `ErrBatchSealed`；
   新 `BatchID` 的替换批次正常完成并以新批次身份发布；冲突可撤回“已验证但
   排队中”的消息；旧批次双份额与新批次单份额的跨批组合不会被装配，跨批 XOR
   被断言不等于原消息；密封状态可经 JSON 重载保留并继续拒绝旧批次。
6. **重复补传**：同位置相同字节多次投递（含附带不同 auth）均为
   `StatusRetransmitted`；配对只完成一次、订阅只收一条；确认后重放返回
   `ErrAlreadyConfirmed`。
7. **掉电恢复**：确认 seq1/seq2 后导出 JSON 与结构化快照，载入全新 Receiver
   并先注册订阅者：加载本身不补发；重放全部旧份额均得到
   `ErrAlreadyConfirmed`，新订阅者计数为 0；另验证“seq2 已验证等待 seq1”
   的中间状态导出重载后，seq1 到达仍能按 `[1,2]` 恢复发布；已签认 skip 重载
   后对迟到份额保持不发布；快照版本/nil/坏 JSON 校验。
8. **输入校验**：空流、空批次、非法位置（2 与 255）、空字节、固定长度不符、
   两路长度不等。
9. **生命周期与防御拷贝**：退订后不再收到且退订幂等；调用方在 `Receive`
   后修改输入切片不影响已存状态与重建结果。
10. **并发交错**：64 个 goroutine 同时重复投递同一消息的两路份额，订阅计数
    恰好 1（`-race` 干净）；32 个 goroutine 各处理独立流的 seq1，全部恰好
    发布一次。

未覆盖/刻意不做：本组件只实现题面规定的防御性接收判断，不包含具体密码协议
（密钥管理、HMAC/签名方案由注入的校验函数承担）、网络传输、持久化文件 IO
（导出/载入为内存结构与 JSON 字节，落盘由宿主完成）与任何攻击载荷。
