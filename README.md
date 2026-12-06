# channelbinding — 双向安全信道绑定值的本地协议模型

内部消息接入层需要把上层登录绑定到它**实际经过的双向安全信道**。本包在离线、
纯标准库的本地协议模型上实现绑定值的生成与校验，覆盖题面要求的全部机制：

- 两端记录**角色、双端随机量（nonce）、已确认协议选择、双方依次认可的扩展、世代（generation）**；
- 记录经**带类型、带长度前缀的规范编码（TLV）**后求 **SHA-256 摘要**作为绑定值；
- 散布在多条传输片段中的**同一逻辑扩展只计一次**（分片重组 + 逻辑 ID 去重）；
- 重协商候选在**双方均确认前不得替换已绑定上下文**，失败可**丢弃候选**；
- **并发登录各自固定开始时的世代**，完成时若该世代已退役则**重新绑定**到当前世代；
- 支持从**双方方向相反的笔录复算同一结果**，并**定位首个不一致项**（记录级 + 字段级）。

环境：Go 1.20.2（darwin/arm64），模块 `channelbinding`，**零第三方依赖、无需联网**。

---

## 1. 题面要求 → 实现与测试映射

| 题面要点 | 实现位置 | 对应测试 |
| --- | --- | --- |
| 记录角色 / 双端随机量 / 协议选择 / 依次认可扩展 / 世代 | `binding.go`：`Role`、`Party`、`Choice`/`Selection`、`Extension`、`Context`；`NewEndpointContext` 从任一端视角构造角色对称上下文 | `TestBinding_RoleSymmetricFromBothEndpoints`、`TestTranscript_OppositeDirectionsRecomputeSameBinding` |
| 带类型和长度的规范编码再求摘要 | `codec.go`（tag + uvarint 长度 + payload 的 TLV）；`Context.CanonicalBytes`、`Bind`（SHA-256）、`Verify`/`VerifyHex` | `TestCanonicalEncoding_TypedLengthFraming`、`TestBinding_Deterministic`、`TestVerifyBinding` |
| 同一逻辑扩展散布多片段只计一次 | `extension.go`：`Fragment`、`AssembleFragments`（乱序重组、重复重传折叠、冲突/缺片报错）、`SplitExtension`；`NewContext` 再按逻辑 ID 去重 | `TestAssembleFragments_ScatteredInterleavedAndDedup`、`TestAssembleFragments_ErrorClasses`、`TestSplitExtension_RoundTrip` |
| 双方均确认前不换已绑上下文；失败丢弃候选 | `channel.go`：`Channel.ProposeRenegotiation` / `ConfirmRenegotiation`（两角色都确认才提交）/ `AbortRenegotiation`；提交时旧世代标记退役 | `TestChannel_RenegotiationBoundUntilBothConfirm`、`TestChannel_ConfirmationOrderInterleaving`、`TestChannel_AbortDiscardsCandidate`、`TestChannel_ProposalGuards` |
| 并发登录固定开始世代；完成时退役则重绑 | `login.go`：`Channel.StartLogin` 锁定当前世代；`Login.Complete` 返回 `LoginResult.Rebound/BoundGeneration/Binding/PinnedBinding`；`LoginResult.VerifyAgainst` | `TestLogin_PinsGenerationAndRebindsOnRetirement`、`TestLogin_RebindSkipsToLatestGenerationAfterMultipleRenegotiations`、`TestLogin_ConcurrentCompletionsAllRebind`、`TestChannel_MixedLoginPinningInterleaving`、`TestChannel_ConcurrentStressWithRenegotiationAndLogins`（含 `-race`） |
| 双方反向笔录复算同一结果、定位首个不一致 | `transcript.go`：`Event`/`Record`/`Transcript`/`NewTranscript`（方向自动派生）、`RecomputeContext`、`VerifyTranscriptPair`、`FindFirstInconsistency`/`FindAllInconsistencies`、`FirstContextDifference`、`FirstByteDifference` | `TestTranscript_OppositeDirectionsRecomputeSameBinding`、`TestTranscript_FirstInconsistencyCases`（9 个子场景）、`TestTranscript_RecomputeErrors`、`TestTranscript_UnackedExtensionExcludedFromBinding`、`TestFirstContextDifference_LocatesFirstField` |

---

## 2. 公开 API 概览

包名：`channelbinding`（`package channelbinding`）。

### 2.1 绑定上下文与摘要（`binding.go`）

```go
type Role uint8
const (
    RoleInitiator Role = 1 // 发起方
    RoleResponder Role = 2 // 响应方
)
func (r Role) Valid() bool
func (r Role) String() string

type Party struct { Role Role; Nonce []byte }
type Choice struct { Key, Value string }
type Selection struct{ Choices []Choice }
type Extension struct { ID string; Version uint16; Data []byte }

type Context struct {
    Generation uint64          // 世代，从 1 开始单调
    Parties    []Party          // 恰好 initiator + responder 两个
    Selection  Selection        // 已确认协议选择（按 key 规范排序）
    Extensions []Extension      // 双方依次认可顺序，逻辑 ID 已去重
}

func NewContext(generation uint64, parties []Party, sel Selection, exts []Extension) (*Context, error)
func NewEndpointContext(generation uint64, self Role, selfNonce, peerNonce []byte,
    sel Selection, exts []Extension) (*Context, error) // 任一端视角 → 同一上下文
func NewNonce(length int) ([]byte, error)               // crypto/rand 辅助合成

func (c *Context) Clone() *Context
func (c *Context) CanonicalBytes() ([]byte, error)      // 规范 TLV 预影像
func (c *Context) Equal(other *Context) bool

type Digest [32]byte // SHA-256
func (d Digest) Hex() string
func (d Digest) String() string
func (d Digest) Bytes() []byte

func Bind(c *Context) (Digest, error)                    // 生成绑定值
func Verify(c *Context, want Digest) (bool, error)      // 常量时间比较
func VerifyHex(c *Context, wantHex string) (bool, error)
func FirstByteDifference(a, b []byte) (offset int, equal bool)
```

**规范编码约定**：每个字段编码为 `[tag:1B][length:uvarint][payload]`；标量用定宽
大端（世代 8B、角色/类型 1B、版本 2B→按 u64 写入）；结构体为嵌套 TLV。顶层字段
顺序固定为：域分隔串 `channel-binding.local/v1` → 世代 → 两个 `party`（按角色值
排序，故角色对称）→ `selection`（choice 按 key 排序，确认插入顺序不影响摘要）→
`extensions`（保留双方依次认可的顺序，并写入显式序号 `tagExtOrder`）。

### 2.2 扩展分片与去重（`extension.go`）

```go
type Fragment struct {
    ExtensionID string
    Version     uint16
    Index       uint32
    Total       uint32
    Data        []byte
}

func AssembleFragments(frags []Fragment) ([]Extension, error)
// 同 ID → 一个逻辑扩展；乱序按 Index 拼接；相同重复片视为重传丢弃；
// 同 Index 内容冲突 / Total·Version 不一致 → ErrFragmentConflict；
// 缺片 → ErrFragmentIncomplete（附缺失索引）；非法索引 → ErrFragmentInvalid。

func SplitExtension(ex Extension, chunkSize int) ([]Fragment, error) // 合成/对端模拟用
```

### 2.3 信道状态机、重协商与世代（`channel.go`）

```go
type GenerationStatus uint8
const ( GenerationUnknown GenerationStatus = iota; GenerationCurrent; GenerationRetired )

type PendingRenegotiation struct {
    ID          uint64
    Candidate   *Context
    Proposer    Role
    ConfirmedBy map[Role]bool // 两个角色都为 true 才提交
}
func (p *PendingRenegotiation) Clone() *PendingRenegotiation

type Channel struct{ ... } // 并发安全（sync.Mutex）

func NewChannel(self Role, initial *Context) (*Channel, error)

func (c *Channel) SelfRole() Role
func (c *Channel) CurrentGeneration() uint64
func (c *Channel) CurrentContext() *Context
func (c *Channel) Binding() (Digest, error)
func (c *Channel) ContextForGeneration(gen uint64) (*Context, error) // 含已退役世代历史
func (c *Channel) BindingForGeneration(gen uint64) (Digest, error)
func (c *Channel) GenerationStatus(gen uint64) GenerationStatus
func (c *Channel) GenerationRetired(gen uint64) bool
func (c *Channel) HasPending() bool
func (c *Channel) PendingProposal() *PendingRenegotiation

func (c *Channel) ProposeRenegotiation(candidate *Context, proposer Role) (*PendingRenegotiation, error)
// 候选世代必须 > 当前世代；已有 pending 时返回 ErrPendingExists；入参深拷贝。
func (c *Channel) ConfirmRenegotiation(id uint64, confirmer Role) (committed bool, err error)
// 同角色重复确认幂等；两角色均确认时原子提交：旧世代 → retired，候选 → current。
func (c *Channel) AbortRenegotiation(id uint64) (discarded *Context, err error)
// 丢弃候选并返回其深拷贝；已绑定上下文不变；该世代号之后可重新提议。
```

### 2.4 并发登录与重绑（`login.go`）

```go
type Login struct{ ... }
func (c *Channel) StartLogin(id string) (*Login, error) // 固定当前世代
func (l *Login) ID() string
func (l *Login) PinnedGeneration() uint64

type LoginResult struct {
    LoginID          string
    PinnedGeneration uint64 // 开始时固定的世代
    BoundGeneration uint64 // 实际绑定所用世代（重绑后为当前世代）
    Rebound          bool   // 固定世代已退役并已重绑
    Binding          Digest // BoundGeneration 的摘要
    PinnedBinding    Digest // 原固定世代摘要（重绑证据）
}
func (l *Login) Complete() (LoginResult, error)
func (r LoginResult) VerifyAgainst(c *Channel) (bool, error)
```

### 2.5 双向笔录复算与不一致定位（`transcript.go`）

```go
type Direction uint8
const ( DirSent Direction = 1; DirRecv Direction = 2 )

type EventKind uint8
const ( KindEpoch EventKind = 1; KindNonce = 2; KindChoice = 3; KindFragment = 4; KindAck = 5 )

type Event struct {
    ID uint64; Sender Role; Kind EventKind
    Generation uint64; Nonce []byte; Choice Choice
    Fragment Fragment; ExtID string; AckRole Role
}
type Record struct { Event; Dir Direction }
type Transcript struct { Recorder Role; Records []Record }

func NewTranscript(recorder Role, events []Event) (*Transcript, error) // 按 Sender 派生方向

type InconsistencyCode string
const (
    IncSameRecorder InconsistencyCode = "same-recorder-role"
    IncMissingEvent InconsistencyCode = "missing-event"
    IncExtraEvent   InconsistencyCode = "extra-event"
    IncOrderMismatch InconsistencyCode = "order-mismatch"
    IncDirectionMismatch InconsistencyCode = "direction-mismatch"
    IncPayloadMismatch InconsistencyCode = "payload-mismatch"
    IncMalformedTranscript InconsistencyCode = "malformed-transcript"
)
type Inconsistency struct { Position int; EventID uint64; Code InconsistencyCode; Message string; Left, Right *Record }

func FindFirstInconsistency(left, right *Transcript) *Inconsistency
func FindAllInconsistencies(left, right *Transcript) []Inconsistency
func RecomputeContext(t *Transcript) (*Context, error)
func VerifyTranscriptPair(left, right *Transcript) *PairReport // 对账 + 双侧复算 + 摘要比对
func FirstContextDifference(a, b *Context) *ContextDifference  // 字段级首个差异（稳定路径）
```

`RecomputeContext` 的回放规则：`KindEpoch` 定世代（重复标记必须一致）；
`KindNonce` 按角色填随机量（同角色冲突报错）；`KindChoice` 收集后由
`NewContext` 规范排序/去重；`KindFragment` 经 `AssembleFragments` 重组；
`KindAck` 记录每角色认可，**同一扩展收到双方 ack 后才按“第二方 ack 到达顺序”
进入绑定上下文**；ack 引用不存在的扩展、ack 发送方与 AckRole 不符均报错。

错误哨兵（`errors.go`，可用 `errors.Is` 判定）：
`ErrCodecTruncated`、`ErrInvalidRole`、`ErrInvalidContext`、`ErrEmptyNonce`、
`ErrDuplicateChoice`、`ErrConflictingExtension`、`ErrFragmentInvalid`、
`ErrFragmentConflict`、`ErrFragmentIncomplete`、`ErrPendingExists`、
`ErrNoPendingProposal`、`ErrGenerationNotAdvancing`、`ErrUnknownGeneration`、
`ErrTranscript`、`ErrInvalidChannel`。

### 2.6 最小端到端示例

```go
initN := []byte("0123456789abcdef0123456789abcdef") // 合成 32B
respN := []byte("fedcba9876543210fedcba9876543210")
sel := cb.Selection{Choices: []cb.Choice{
    {Key: "version", Value: "local-channel-1"},
    {Key: "cipher", Value: "SYNTH-AEAD-256"},
}}
exts := []cb.Extension{{ID: "ext.flow-control", Version: 1, Data: []byte("synthetic-payload")}}

// 两端各自从自己的角色视角构造，得到同一个绑定值。
left, _ := cb.NewEndpointContext(1, cb.RoleInitiator, initN, respN, sel, exts)
right, _ := cb.NewEndpointContext(1, cb.RoleResponder, respN, initN, sel, exts)
dl, _ := cb.Bind(left)
dr, _ := cb.Bind(right)
_ = dl.Hex() == dr.Hex() // true

ch, _ := cb.NewChannel(cb.RoleInitiator, left)
login, _ := ch.StartLogin("login-0001")

cand, _ := cb.NewContext(2,
    []cb.Party{{Role: cb.RoleInitiator, Nonce: initN}, {Role: cb.RoleResponder, Nonce: respN}},
    sel, exts)
p, _ := ch.ProposeRenegotiation(cand, cb.RoleInitiator)
_, _ = ch.ConfirmRenegotiation(p.ID, cb.RoleInitiator)
committed, _ := ch.ConfirmRenegotiation(p.ID, cb.RoleResponder) // committed == true

res, _ := login.Complete() // 登录固定在世代 1，现世代 2 已退役 → res.Rebound == true
_ = committed
```

---

## 3. 运行方法

```bash
# 规定命令：运行全部测试（本仓库无外部依赖，离线即可）
go test ./...

# 详细用例输出
go test ./... -count=1 -v

# 并发安全复核（竞态检测器，本机 darwin/arm64 自带 clang 工具链）
go test -race ./... -count=1

# 仅跑某一组
go test ./... -run TestTranscript -v
go test -race ./... -run 'Concurrent|Stress|Mixed' -v

# 格式检查（无输出即干净）
gofmt -l .
```

`go.mod` 仅声明 `module channelbinding` 与 `go 1.20`，没有 `require`，
不会访问网络或拉取依赖。

---

## 4. 验证范围与实测证据

所有输入均为**本地合成的确定性字节模式与合成事件序列**（见
`helpers_test.go` 的 `patternBytes` 与 `transcript_test.go` 的
`syntheticSession`），不接触真实账户、设备、凭据或外部系统；不包含任何
攻击、利用、绕过载荷，仅实现题面规定的防御性绑定判断。

### 4.1 本会话实际执行结果（工作区本机，2026-12-07）

| 命令 | 结果 |
| --- | --- |
| `go test ./...` | `ok channelbinding 0.186s`，退出码 0（重构整理后最终一次） |
| `go test ./... -count=1 -v` | 退出码 0；**30 个顶层测试函数全部 PASS**，含子测试共 **52 条 `--- PASS`、0 条 `--- FAIL`、无 panic**；完整输出留存于 `test-verbose.log`（末尾 `ok channelbinding 0.395s`） |
| `go test -race ./... -count=1` | `ok channelbinding 0.400s`（无数据竞争报告；重构后复跑） |
| `go test -race ./... -run 'Concurrent\|Stress\|Mixed' -count=1 -v` | `TestChannel_MixedLoginPinningInterleaving`、`TestChannel_ConcurrentStressWithRenegotiationAndLogins`（16 读 goroutine × 25 次登录 + 11 次提交 + 5 次丢弃）、`TestLogin_ConcurrentCompletionsAllRebind`（64 并发）均 PASS |
| `gofmt -l .` | 无输出（全部文件格式干净） |

如实记录的受限项：本会话的命令授权策略拦截了独立的 `go vet ./...` 与
`go build ./...`（工具返回 “This command requires approval”），因此没有它们的
直接输出。包编译由 `go test` 成功构建测试二进制所覆盖；`go test` 默认内置的
vet 子集（含 `printf` 检查）在早期运行中实际生效——曾报出
`transcript.go` 一处 `fmt.Sprintf` 参数数量错误并已修复；最终全量测试通过。

### 4.2 覆盖的正常场景

1. TLV 帧结构逐帧解析校验：顶层 tag 序列
   `[domain, generation, party, party, selection, extensions]`、长度前缀与
   payload 边界、域分隔串内容；
2. 相同上下文规范字节与摘要确定性；SHA-256 十六进制长度/格式；
3. 两端分别以 initiator/responder 视角构造，复算同一摘要；party 输入顺序
   不影响编码；
4. 绑定对世代、任一 nonce、选择值、扩展 payload/版本/顺序的敏感性；
   选择项顺序规范化后摘要不变（明确的规范集合语义）；
5. `Verify`/`VerifyHex` 正确值通过、篡改摘要拒绝、非法 hex/长度报错；
6. 分片：40B 扩展按 7B 切 6 片、25B 扩展按 5B 切 5 片，**交错乱序到达 +
   重复重传片**重组后与原扩展逐字节一致；重组结果按认可顺序构造的上下文与
   整扩展上下文摘要相同；同一逻辑扩展重复传入只计一次；扩展认可顺序反转改变摘要；
7. 分片切分/重组往返（chunk = 1/2/3/7/16/100/1000、空 payload、非法 chunkSize）；
8. 重协商主流程：提议后旧绑定不变 → 单方确认不变 → 同角色重复确认幂等 →
   另一方确认后提交、世代推进、旧世代 retired、pending 清空、旧世代仍可从历史
   复算；反序确认同样提交；
9. 中止：返回被丢弃候选、当前绑定不变、可再次提议同世代并成功提交；
10. 登录：开始固定世代；世代 1 登录在世代 2 提交后完成 → `Rebound` 且绑定
    等于当前世代摘要、`PinnedBinding` 等于旧世代摘要；提交两次（1→2→3）后
    旧登录直接重绑到最新世代；中止重协商后登录仍绑定原世代；
11. 双向笔录：合成会话包含 epoch、双方 nonce、3 条 choice、11 个交错分片
    事件 + 1 个重传片、4 条 ack（extA 先完成双方认可、extB 片段先上线但后完成）；
    两份方向相反的笔录方向标注互为镜像，`FindFirstInconsistency` 为 nil，
    `VerifyTranscriptPair` 双侧复算摘要一致且等于直接构造的期望上下文，
    复算扩展顺序为认可顺序 `[ext.flow-control, ext.ack-window]`；
12. 字段级首差定位：generation / `parties[responder].nonce` /
    `selection.choices[1].value` / `extensions[0].id`（顺序交换）/
    `extensions[0].data` / 扩展数量，路径断言逐一匹配。

### 4.3 覆盖的边界与交错/异常场景

- 上下文校验：世代 0、party 数量不对、非法角色、空 nonce、重复角色、
  重复 choice key、空 choice key、空扩展 ID、同 ID 冲突版本/载荷；
- 分片错误分类：缺索引（`ErrFragmentIncomplete` 含缺失列表）、重传数据冲突、
  Total 变化、Version 变化、索引越界、Total=0、空扩展 ID；
- 信道守卫：候选世代不前进（等于/小于当前）、世代 0 候选被拒、非法提议者角色、
  同时存在第二个 pending（`ErrPendingExists`）、对未知提案确认/中止
  （`ErrNoPendingProposal`）、确认已消费提案；
- 别名安全：提议后修改调用方原始候选，channel 内候选为深拷贝不受影响；
- 笔录对账 9 个不一致子场景：右日志缺事件（定位到末位 EventID/Position）、
  右日志多事件、nonce 载荷篡改（事件 3，双侧摘要不同）、choice 载荷篡改
  （事件 5）、方向标注翻转（事件 2，记录级定位但回放摘要仍一致）、
  记录重排（`IncOrderMismatch`）、两份笔录记录角色相同、nil 笔录、
  正反两个比较方向都能发现分歧；
- 笔录回放错误：缺 epoch、缺一方 nonce、同角色 nonce 冲突、epoch 世代冲突、
  ack 引用无分片的扩展、ack 发送方与 AckRole 不符、nil transcript；
- 语义边界：只收到单方 ack 的扩展不进入绑定（`TestTranscript_UnackedExtensionExcludedFromBinding`）；
  登录固定未知世代的防御路径返回 `ErrUnknownGeneration`；空登录 ID 被拒；
- 并发交错：5 个世代 1 登录 → 提交世代 2 → 5 个世代 2 登录 → 10 个完成并发执行，
  断言前 5 个全部重绑、后 5 个不重绑；64 个同固定世代登录并发完成；
  压力测试中读端持续 `StartLogin/Complete/VerifyAgainst`，写端顺序提交
  世代 2..12 并穿插 5 次提议+中止，`-race` 下无竞争、无失败，最终世代与
  retired 标志正确。

### 4.4 工作区文件

```
go.mod                  # module channelbinding, go 1.20, 无依赖
codec.go                # 类型+长度 TLV 规范编码/解码辅助与 tag 常量
errors.go               # 哨兵错误
binding.go              # 角色/上下文/规范编码/SHA-256 绑定与校验
extension.go            # 扩展分片、重组去重、切分
channel.go              # 信道状态机、重协商候选、世代退役
login.go                # 登录世代固定与完成时重绑
transcript.go           # 双向笔录、对账、复算、首个不一致/字段差定位
helpers_test.go         # 合成数据与测试辅助
binding_test.go         # 编码/摘要/校验/上下文校验测试
extension_test.go       # 分片重组去重与错误分类测试
channel_test.go         # 状态机/重协商/世代/并发交错与压力测试
login_test.go           # 登录固定/重绑/并发测试
transcript_test.go      # 双向笔录合成会话与不一致定位测试
test-verbose.log        # 最近一次 go test -count=1 -v 完整实测输出
README.md               # 本文件
```
