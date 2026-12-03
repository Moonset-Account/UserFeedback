# 分段日志封存模块（segmentlog）

按时段（segment）轮换认证密钥的只增日志封存库。每条记录绑定**时段号、段内序号、
上条记录摘要、原始载荷**；封段时用**封段回执**固定记录条数与末尾摘要，下一时段
的起始凭证引用该回执。密钥沿单向函数演进，已封时段的旧密钥在写端内存与状态文件
中都不再保留。验证员离线持有从创世密钥派生的各时段材料，即可独立区分：

- **完整记录**（`StatusComplete`）
- **被截去尾部**（`StatusTruncated`）
- **前后卷接/篡改错误**（`StatusSpliced`，链接断裂时 `Reason` 为 `ErrLinkBroken`）

仅依赖 Go 标准库（`crypto/hmac`、`crypto/sha256`、`encoding/json`、`os` 等），
无外部依赖，`go.mod` 声明 `go 1.20`，在 go1.20.2 下开发。

## 设计与安全模型

### 1. 单向密钥演进

```
seed(n+1) = HMAC-SHA256(seed(n), "segmentlog/v1/evolve")
```

- HMAC 在密钥未知时抗原像，持有 `seed(n+1)` 无法反推 `seed(n)`；
- 不同用途使用域分离标签派生子密钥，杜绝密钥混用：
  - record 子密钥 `HMAC(seed, "segmentlog/v1/record-key")`
  - receipt 子密钥 `HMAC(seed, "segmentlog/v1/receipt-key")`
  - 密钥承诺 `HMAC(seed, "segmentlog/v1/key-commitment")`
- 封段后写端把旧 seed 内存清零，状态文件只写入新 seed（测试会扫描状态文件字节，
  断言旧密钥无任何残留）。

### 2. 记录绑定与摘要链

记录的规范编码采用确定性 TLV（`tag || len16 || value`），字段固定为
时段号、段内序号、上条摘要、原始载荷：

```
Digest = SHA256(canonical(record))
Mac    = HMAC-SHA256(recordKey(n), Digest)
```

段内首条记录的 `PrevDigest` 为全零；之后每条的 `PrevDigest` 等于上一条的 `Digest`，
序号从 1 连续递增。磁盘帧为 `魔数 || 体长 || TLV体 || Digest || Mac`。

### 3. 封段回执与跨段链接

回执固定五要素并做规范编码：时段号、**记录条数**、**末尾摘要**、上一段回执摘要、
下一时段密钥承诺；回执自身的摘要用 receipt 子密钥认证：

```
ReceiptDigest = SHA256(canonical(receipt))
ReceiptMac    = HMAC-SHA256(receiptKey(n), ReceiptDigest)
Commit(n+1)   = HMAC-SHA256(seed(n+1), "segmentlog/v1/key-commitment")
```

- 第 0 段的 `PrevReceiptHash` 为全零；之后每段引用上一段回执摘要；
- 下一时段的起始凭证 `StartCredential{PrevReceiptHash, ExpectedCommitment}`
  即引用该封段回执；
- 把另一条密钥链上的时段卷接进来时，后继密钥无法匹配回执中的承诺，伪造者在缺少
  旧密钥的情况下也无法重算回执 MAC。

### 4. 断电窗口与恢复顺序

封段严格按以下顺序持久化：

1. 封段回执以 `临时文件 → fsync → rename → 目录fsync` **原子落盘**；
2. 关闭旧时段日志句柄（该文件之后永不重新打开追加）；
3. 演进密钥，下一段状态再以同样的原子写安装。

断电可能落在步骤 1 与 3 之间。重新 `Open` 时：

- 重放当前时段全部完整帧（校验序号、摘要链、MAC），撕裂的半帧截除；
- 若发现**回执已存在而状态仍旧**，用当前密钥认证回执，并与磁盘真实记录、状态、
  密钥承诺三方互校，通过后幂等前进到下一时段——复用的是同一份回执；
- 已封时段文件保持原样，新写入只进入下一时段文件，因此不可能接着向已封段追加；
- 残留的 `*.tmp` 文件在打开时清理。

故障点通过 `Writer.SetFaultHooks(FaultHooks{...})` 注入，仅用于测试。

## 磁盘布局（工作目录）

| 文件 | 内容 |
| --- | --- |
| `writer-state.json` | 当前时段号、下一个序号、末尾摘要、**当前** seed、起始凭证 |
| `segment-N.log` | 时段 N 的只增记录帧序列 |
| `receipt-N.dat` | 时段 N 的原子封段回执（单帧） |
| `*.tmp` | 原子写临时文件，异常退出后下次打开清理 |

## 公开 API

### 写端

- `Create(dir string, genesisSeed []byte) (*Writer, error)`：空目录初始化，seed 须为 32 字节非全零。
- `Open(dir string) (*Writer, error)`：重放重建并执行断电恢复。
- `(*Writer) Append(payload []byte) (*Record, error)`：向当前时段追加绑定记录。
- `(*Writer) SealSegment() (*SealReceipt, error)`：封段、演进密钥、安装下一段状态。
- `(*Writer) Close() error`
- `(*Writer) SegmentIndex() uint64` / `RecordCount() uint64` / `CurrentStartCredential() StartCredential`
- `(*Writer) SetFaultHooks(FaultHooks)`：测试用断电注入。

### 只读访问

- `ReadSegment(dir string, index uint64) (*SegmentData, error)`
- `ReadReceipt(dir string, index uint64) (*SealReceipt, error)`
- `SegmentFileExists(dir string, index uint64) bool`

### 离线验证员

- `BundleFromGenesis(genesisSeed []byte, segmentCount uint64) (*MaterialBundle, error)`：离线派生各时段材料。
- `NewVerifier(bundle *MaterialBundle) *Verifier`
- `(*Verifier) VerifySegment(seg *SegmentData, prev, next *SealReceipt) (*VerificationReport, error)`：
  - 数据问题通过报告的 `Status`（完整/截尾/卷接）与 `Reason`（哨兵错误）区分；
  - 仅用法错误（nil 入参、缺少时段材料）返回非 nil error。
- 状态常量：`StatusComplete`、`StatusTruncated`、`StatusSpliced`。

### 哨兵错误（`errors.Is` 分类）

`ErrInvalidSeed`、`ErrAlreadyInitialized`、`ErrNotInitialized`、`ErrCorruptState`、
`ErrCorruptLog`、`ErrClosed`、`ErrAlreadySealed`、`ErrUnsealed`、
`ErrMaterialMissing`、`ErrSpliced`、`ErrTruncated`、`ErrLinkBroken`、
`ErrPayloadTooLarge`、`ErrSimulatedCrash`、`ErrNotExist`。

## 运行方法

```sh
go test ./... -count=1 -v
go vet ./...
gofmt -l .
```

本实现不联网、不安装依赖；如环境的 Go 缓存目录不可写，可把缓存指到工作区：

```sh
GOCACHE=/path/to/workspace/.gocache GOPATH=/path/to/workspace/.gopath go test ./... -count=1
```

## 验证范围（本地合成数据）

测试全部使用 `t.TempDir()` 与 `crypto/rand` 生成的本地合成数据，覆盖：

**写端正常与边界（writer_test.go）**
- 非法 seed（长度不足、全零）拒绝；非空目录重复初始化拒绝；
- 记录四要素绑定、序号连续、摘要链与 HMAC 正确性；
- 封段后密钥单向演进、内存与状态文件中旧密钥零残留、起始凭证引用回执；
- 已封段不可重复封、不可追加，新写入落到下一时段文件；
- 正常关闭重开、未封段中途重开后的链接续；空段（0 条记录）封存；
- 载荷上限边界；8 协程 ×25 条并发追加后序号无缺口且可完整重放。

**断电与撕裂（crash_test.go）**
- 回执已写/状态未装断电：重开复用同一回执幂等恢复，旧段不变；
- 状态原子写 rename 前断电：tmp 残留被清理，恢复结果一致；
- 回执写入前断电：保持未封段，可在原时段继续；
- 末尾记录半帧撕裂：截除后链接到最后完整记录，重新封段可验证通过；
- 恢复点回执被篡改：`Open` 以 `ErrSpliced` 拒绝。

**离线验证（verifier_test.go）**
- 三段链首段/中段/尾段（不同邻接形态）全部判完整；
- 截去 1 条或多条尾部记录判 `StatusTruncated`，保留期望/实际条数；
- 撕裂尾帧判截尾；
- 载荷篡改、中间删记录制造断链、MAC 伪造、回执伪造、异链前回执、
  后继回执前向指针断裂、缺少可信前回执、已封段超量重放、异链材料包，
  均判 `StatusSpliced`（链接类为 `ErrLinkBroken`）；
- 未封段返回 `ErrUnsealed`；缺少材料返回 `ErrMaterialMissing`；
- 跨段回执摘要链与密钥承诺逐环咬合。

## 范围限制（如实记录）

- 本模块是单写端库，不处理多写端并发写同一目录的分布式协商；
- 旧密钥清零是尽力而为的内存擦除，Go 运行时不提供强制保证；
- 验证员材料由创世密钥离线派生，创世密钥本身的带外分发不在本模块范围内。
