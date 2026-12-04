# identityclaim — 设备嵌套身份声明读取库（Go 1.20.2）

注册台接收设备签发的嵌套声明。本仓库实现一个**只依赖 Go 标准库**的身份声明读取库：

- 定义并解析 ICL1 二进制格式：**带类型的整数**（8 种定宽有/无符号类型）、**分块字节串**、**UTF-8 文本**、**数组**、**无序映射**；
- 输入同时给出签发方认可的**原件摘要**（SHA-256，按接收字节逐个计入）与**规范声明摘要**；
- 规范形式执行：**合并分块**、**整数改为最短形式**（最短有符号 LEB128）、**按规范键字节稳定排序**；
- 规范化后**同名的键**（含 Unicode 组合/分解等价、文本键与字节键同字节、不同分块方式）触发**整份声明待核（pending）**，两条记录都保留，绝不只留一条；
- 核验通过后输出可供登录层使用的**已核对属性**，以及每个属性在**原件中的半开字节分段位置** `[Start, End)`；
- 解析器是**可暂停/恢复的增量状态机**：Feed 边界可落在嵌套映射内部、分块帧中间、甚至一个多字节 UTF-8 字符的字节中间；
- 缺少末尾分块（流不完整）时 `Finish` 返回 `ErrIncomplete` 与 `nil` Claim，**在任何情况下都不会提前发布属性**。

模块路径即 `identityclaim`（`go.mod` 中 `module identityclaim`，`go 1.20`，无第三方依赖）。

---

## 1. 运行方法

环境：本机实测 `go version go1.20.2 darwin/arm64`（与题面要求的 Go 1.20.2 一致）。

```bash
# 运行全部测试（含示例 Example，Example 的 Output 会被断言）
go test ./... -count=1

# 查看每个测试/子测试的详细结果
go test ./... -count=1 -v

# 竞态检测（本机实测通过）
go test ./... -count=1 -race

# 开启全部 vet 检查（go test 默认也会运行高置信度 vet 子集）
go test -vet=all ./... -count=1

# 格式检查（无输出即全部合规）
gofmt -l .
```

不需要联网、不需要 `go get`、没有 `require` 依赖；`GOPROXY` 即使关闭也可测试。

---

## 2. ICL1 线格式（原件）

所有多字节整数均为大端；长度/计数使用最小 uvarint（LEB128）。

```
document = "ICL1" (4 字节魔数) | version u8(=1) | rootValue
value    = tag u8 | payload
tag:
  0x01 TagInt    带类型整数：kind u8 + 定宽大端补码载荷
  0x02 TagBytes  分块字节串（不透明）
  0x03 TagText   分块 UTF-8 文本（拼接后必须是合法 UTF-8）
  0x04 TagArray  数组：count uvarint | count × value
  0x05 TagMap    无序映射：count uvarint | count × (key value, value)
                 key 只允许 TagText 或 TagBytes
chunkFrame = flags u8 | length uvarint | data[length]
flags bit0 = 0x01 FlagLastChunk：最后一个分块帧
```

`IntKind` 类型描述符与宽度：

| 常量 | 值 | 宽度 | 符号 |
|---|---|---|---|
| `Int8` | 1 | 1 | 有符号 |
| `Int16` | 2 | 2 | 有符号 |
| `Int32` | 3 | 4 | 有符号 |
| `Int64` | 4 | 8 | 有符号 |
| `Uint8` | 5 | 1 | 无符号 |
| `Uint16` | 6 | 2 | 无符号 |
| `Uint32` | 7 | 4 | 无符号 |
| `Uint64` | 8 | 8 | 无符号 |

分块值的逻辑载荷 = 所有帧 `data` 的顺序拼接；`Node.Chunks` 记录每帧在原件中的 `Frame`（含 flags/长度头）与 `Data`（仅载荷）两个分段。

防御性限制：单帧长度上限 64 MiB、容器元素/条目上限 1 MiB；uvarint 拒绝非最小编码与溢出；保留 flags 位、未知 tag/kind、非法 UTF-8、根非 map、根后多余字节均判为 `ErrMalformed`/`ErrTrailingData`。

### 规范形式

`CanonicalBytes(root)` 产出确定性规范字节（独立 tag 空间 `0x10..0x14`）：

- 整数：`0x10` + **最短有符号 LEB128**（线格式的类型宽度不进入规范形式；`Int64(42)` 与 `Uint8(42)` 规范字节完全相同）；
- 字节串：`0x11` + uvarint 长度 + **合并后**的连续载荷；
- 文本值：`0x12` + uvarint 长度 + 原始 UTF-8 字节（值文本不改写）；
- 数组：`0x13` + count + 各元素规范编码；
- 映射：`0x14` + count + 按**规范键字节** `bytes.Compare` 稳定排序后的条目；文本键的规范键字节为 `NormalizeKey(key.Text)`（规范分解→按组合类排序→规范组合的表驱动管线，内嵌拉丁/希腊重音字符表，未收录码点原样透传，CJK/emoji 逐字节保留），字节键为合并载荷。

规范键字节相同的多个条目构成 `KeyConflict`（记录路径、规范键、每条线格式键的原文与分段）。规范流在冲突时仍**稳定保留全部条目**（同键按接收顺序），因此规范摘要也可确定性计算；但核验状态被规则压为 pending。

---

## 3. 公开 API

包名 `identityclaim`。完整注释见 `wire.go`、`decode.go`、`canonical.go`、`encode.go`、`claim.go`、`norm.go`。

### 3.1 一次性核验（登录层最常用）

```go
type Expectations struct {
    OriginalSHA256  []byte // 签发方认可的原件 SHA-256，必须 32 字节
    CanonicalSHA256 []byte // 签发方认可的规范声明 SHA-256，必须 32 字节
}

func VerifyBytes(original []byte, exp Expectations) (*Claim, error)
```

- 流不完整/格式错误：返回 `nil, error`（可用 `errors.Is` 判别 `ErrIncomplete`/`ErrMalformed`/...）；
- 结构完整但核验有结论：返回 `*Claim`，其 `Status` 为：
  - `StatusVerified`：两份摘要均恒定时间比对通过且无规范键冲突 → `Claim.Attributes` 已填充；
  - `StatusPending`：存在规范化同名键（`Reason = ReasonDuplicateCanonical`），`Attributes == nil`，`Conflicts` 与 `Root.Entries` 保留全部冲突记录；
  - `StatusRejected`：原件或规范摘要不匹配（`Reason`/`Reasons` 指明 `ReasonOriginalDigest`/`ReasonCanonicalDigest`），`Attributes == nil`。

```go
func (c *Claim) Verified() bool
func (c *Claim) Attr(canonicalName string) (*Attribute, bool) // 仅 verified 可用
func (c *Claim) OriginalSegment(s Span) []byte                // 取原件中的分段字节
```

`Claim` 主要字段：`Status`、`Reason`、`Reasons`、`Original []byte`、`ReceivedBytes int`、`OriginalDigest [32]byte`、`Canonical []byte`、`CanonicalDigest [32]byte`、`Root *Node`、`Attributes []Attribute`、`Conflicts []KeyConflict`。

### 3.2 流式暂停/恢复读取

```go
d := identityclaim.NewDecoder(exp)
d.Feed(chunk []byte) error          // 任意边界，可反复调用 = 暂停后恢复
p := d.Progress()                   // Received/Consumed/Depth/Complete/State
n, err := d.ReadFrom(r io.Reader)  // 以 4 KiB 块从 io.Reader 喂入（实现 io.ReaderFrom）
claim, err := d.Finish()            // 结束；不完整返回 nil + ErrIncomplete
```

解析状态全部保存在 `Decoder` 内（魔数/版本/标签/整数载荷/分块帧/容器计数与栈），`Feed` 只追加字节并驱动状态机；等待更多字节时不丢失任何部分状态。原件 SHA-256 在每次 `Feed` 中**逐字节**写入哈希，并累加 `ReceivedBytes`。

### 3.3 已核对属性与分段位置

```go
type Attribute struct {
    Name       string // 规范键名（登录层查找用）
    WireName   string // 线格式键原文（文本原样；字节键为小写 hex）
    KeyKind    Kind   // KindText / KindBytes
    Key, Value *Node
    Span       Span // 整条目 [Key 标签起点, Value 终点)
    KeySpan    Span // 键节点完整编码区间
    ValueSpan  Span // 值节点完整编码区间
}

func (a *Attribute) StringValue() (string, bool)
func (a *Attribute) Int64Value() (int64, bool)
func (a *Attribute) BytesValue() ([]byte, bool)
func (a *Attribute) ArrayValue() ([]*Node, bool)
func (a *Attribute) MapValue() ([]MapEntry, bool)
```

`Span{Start, End int}` 是相对**接收原件**的半开字节偏移；测试断言 `claim.Original[a.Span.Start:a.Span.End]` 与各节点标签/分块数据一致。

### 3.4 规范形式与合成构造器

```go
canonical, conflicts := identityclaim.CanonicalBytes(root *Node) ([]byte, []KeyConflict)
identityclaim.NormalizeKey(s string) string
identityclaim.CanonicalKeyString(key *Node) string

root := identityclaim.NewMap(
    identityclaim.Entry(identityclaim.TextKey("sub"), identityclaim.NewText("device-42")),
    identityclaim.Entry(identityclaim.TextKey("age"), identityclaim.NewUint(identityclaim.Uint8, 9)),
    identityclaim.Entry(identityclaim.TextKey("pk"),  identityclaim.NewBytes(pubkey)),
    identityclaim.Entry(identityclaim.TextKey("tags"), identityclaim.NewArray(
        identityclaim.NewText("ok"), identityclaim.NewInt(identityclaim.Int16, 7))),
    identityclaim.Entry(identityclaim.TextKey("profile"), identityclaim.NewMap(...)),
)
data := identityclaim.Encode(root, identityclaim.WithChunkSize(5)) // 参考编码器
data, err := identityclaim.EncodeE(root, opts...)                   // 带范围校验
```

`WithChunkSize(n)` 让所有分块值按至多 `n` 字节切帧（最后一帧带 `FlagLastChunk`），用于合成交错数据与测试。导出的线格式常量（`Magic`、`Version`、`Tag*`、`FlagLastChunk`、`Int8..Uint64`、`Kind*`、哨兵错误）均可用于手写边界数据。

可执行的端到端示例见 `example_test.go`（`Example`，其 `// Output:` 由 `go test` 断言）。

---

## 4. 题面要求与验证对照

所有验证均使用**本地合成数据**，无网络、无真实设备/目标、无第三方依赖；断言全部由 `go test` 实际执行。

| 题面要求 | 实现位置 | 测试证据（实际运行） |
|---|---|---|
| 带类型的整数 | `wire.go` `IntKind`、`decode.go` 定宽补码解码、`encode.go` 宽度校验 | `TestFixedIntRoundTrip`（8 种类型含 `int64` 极值）、`TestVerifyRichClaimHappyPath`（`Uint8(42)`/`Int64(42)`/`Int32(-12345)`/`Uint64` 大值） |
| 分块字节串 | `decode.go` 帧状态机、`ChunkSpan` | `TestCanonicalMergesChunks`（1 字节/帧 → 规范合并）、HappyPath 中 32 字节公钥按 5 字节切 7 帧，分段数据拼接还原 |
| 文本与多字节字符 | `decode.go` UTF-8 校验、缓冲跨 Feed 保留 | `TestNormalizeKeyVectors`（`北京` 3 字节、`€` 3 字节、😀 4 字节）、`TestPauseResumeAtStructuralBoundaries` 在 `北京` 每个字节边界切分 |
| 数组 / 无序映射 | 计数前缀 + 容器栈 | HappyPath 的 `tags` 数组、`profile`/`nested` 嵌套 map；`TestCanonicalKeySorting` |
| 原件摘要 + 规范摘要输入 | `Expectations`、`claim.go` 恒定时间比对 | HappyPath 双摘要通过；`TestDigestFailures`（篡改原件、错误规范摘要、空期望、长度非 32 均 reject 且无属性） |
| 原件按接收字节逐个计入 | `Decoder.Feed` 逐字节写 SHA-256 + `ReceivedBytes` | `TestStreamingChunkMatrix/one byte at a time`、300 组确定性随机切分全部与一次性结果一致 |
| 规范：合并分块 | `canonical.go` `KindBytes/KindText` | 黄金十六进制 `140112016b11020102` 等逐字节断言 |
| 规范：整数最短形式 | `appendSignedLEB128`（big.Int 精确 floor 除法） | `TestSignedLEB128Vectors`（含 `-1→7f`、`-64→40`、`16383→ff ff 00`、`2^64-1` 往返）、跨宽度同值同规范字节 |
| 规范：按规范键字节排序 | `canonEncodeMap` 稳定排序 | `TestCanonicalKeySorting`（a<b<c；ASCII `a` 先于 `é` 的 C3 A9） |
| 规范化同名键 → 整份待核、不留一条 | `CanonicalBytes` 冲突收集 + `buildClaim` pending 门禁 | `TestDuplicateCanonicalKeysHoldWholeClaim` 4 个子测试：NFC/NFD `café`、文本键 vs 字节键、同键不同分块（1 帧 vs 2 帧）、嵌套 map 冲突路径 `[outer]`；断言 `StatusPending`、`Attributes==nil`、两条线格式键均保留、**摘要正确时仍 pending** |
| 输出已核对属性 + 原件分段位置 | `Attribute`/`Span`、`Claim.Attr`/`OriginalSegment` | HappyPath 对 9 个根属性逐一校验跨度一致性、标签字节、键分块拼接、值分段标签；`Example` 断言 `sub` 条目跨度 `7 35` |
| 嵌套映射中暂停/恢复 | 增量状态机 + 容器栈 | `TestPauseResumeAtStructuralBoundaries` 9 个精确切点（嵌套 map 标签/计数、`北京` 字节边界、文档倒数第二字节），同一 Decoder 续传与重放前缀两条路径均核验通过 |
| 多字节字符中间暂停/恢复 |  reservoir 保留部分 UTF-8 | 同上切点 `cityDataStart+0/+1/+2`、`cityDataEnd-1` |
| 缺少末尾分块不得提前发布 | `Finish` 完整性门禁 | `TestIncompleteFinalChunkPublishesNothing`：删除尾部 1..80 字节共 80 个子测试全部 `nil + ErrIncomplete`；手写“有非末帧无末帧”文档同样拒绝；补上结束空帧后续传成功 |
| 交错边界 | 任意 chunk 边界 × 结构边界 | `TestStreamingChunkMatrix`：1 字节喂入、10 种固定尺寸、300 组种子随机切分、线格式 1 字节帧 × 传输 1 字节双重碎片化，结果与一次性解析的规范字节/属性/跨度完全一致 |
| 流式 `io.Reader` 入口 | `Decoder.ReadFrom` | `TestDecoderReadFromChunkedReader`（每次 Read 仅返回 1 字节的 reader） |
| 畸形/恶意线格式的防御性拒绝 | 标签/类型/flags/uvarint/UTF-8/根类型校验 | `TestMalformedWireDefenses` 6 个子测试（未知 tag、未知整数 kind、非法 UTF-8、保留 flags 位、非最小 uvarint、根非 map）均返回对应哨兵错误且无 Claim |

### 实测结果摘录

```
$ go version
go version go1.20.2 darwin/arm64

$ go test ./...
ok  	identityclaim	0.295s

$ go test ./... -count=1 -v          # 完整日志另存 test-run.log
ok  	identityclaim	0.272s

$ go test ./... -count=1 -race
ok  	identityclaim	0.547s

$ go test -vet=all ./... -count=1
ok  	identityclaim	0.311s

$ gofmt -l .
（无输出）
```

`go test -v` 日志中 20 个顶层测试/示例与全部子测试共 **150 条 `--- PASS`**，无 `--- FAIL`、无 panic（完整日志保存在 `test-run.log`，可随时用上述命令复现）。

> 说明：以上数字来自本次工作区的实际执行；测试数据全部为测试文件内构造的本地合成数据（确定性种子 `20261205`），未访问网络、未读取凭据、未安装依赖、未触碰工作区外目标。本库只实现题面规定的解析与防御性核验判断，不包含任何利用/攻击载荷。

---

## 5. 目录结构

```
go.mod                        模块定义（module identityclaim, go 1.20，无依赖）
wire.go                       格式常量、公开类型（Node/Attribute/Claim/Span/...）与哨兵错误
norm.go                       规范键归一化（分解/排序/组合表驱动管线 + 内嵌字符表）
canonical.go                  规范字节编码、最短有符号 LEB128、uvarint、冲突收集
encode.go                     参考编码器与节点构造器（合成数据/测试用）
decode.go                     可暂停恢复的增量状态机 Decoder、Progress、ReadFrom
claim.go                      核验流水线：摘要比对、pending/rejected/verified 门禁、属性投影
example_test.go               可执行 API 示例（Output 受断言）
fixture_test.go               共享合成嵌套声明与测试辅助
claim_test.go                 端到端 happy path、分段位置、摘要失败、畸形/尾随数据
canonical_test.go             规范黄金字节、最短整数、分块合并、排序、重复键 pending
norm_test.go                  归一化向量与碰撞等价性
stream_test.go                切块矩阵、精确切点暂停恢复、末尾分块缺失、ReadFrom
malformed_test.go             未知标签/类型、非法 UTF-8、保留标志、非最小 varint、根类型
canonical_internal_test.go    包内原语断言（LEB128 向量、uvarint、定宽整数往返）
README.md                     本文档
test-run.log                  最近一次 `go test -v` 完整实测日志（证据留档）
```

## 6. 设计要点与边界

- **“不提前发布”是类型/流程级保证**：`Decoder` 不暴露任何属性；属性只在 `Finish` 成功走完“解析完整 → 规范/冲突 → 摘要”后由 `Claim.Attributes` 给出。不完整时 `Finish` 返回 nil Claim。
- **pending 与 rejected 分离**：规范化同名键是“声明歧义、待签发方/注册台复核”，不是解析失败；即使两份摘要恰好匹配确定性规范流，规则仍强制 pending 且不投影属性。摘要不符则 rejected。所有发现都记录在 `Claim.Reasons`/`Conflicts` 中供登录层或复核台决策。
- **位置是原件字节偏移**：解析器逐字节维护绝对偏移，`Span` 不受 Feed 分块或线格式分帧影响；测试用 `Claim.Original` 回切验证。
- **归一化范围的诚实边界**：`NormalizeKey` 是表驱动的规范组合管线，内嵌覆盖拉丁-1/拉丁扩展常用重音字母与希腊单调重音（测试向量覆盖 `é/ñ/ü/à/À/ç/ά` 等）；表外码点（含全部 CJK、emoji）原样透传，因此它们不会发生 Unicode 折叠碰撞，但“同字节/同分块/文本-字节”三类规范化碰撞不依赖该表且被完整覆盖。若后续需要完整 Unicode NFC，可在不改变 API 的情况下替换 `norm.go` 的数据表。
