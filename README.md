# cabinet — 可随机读取的段加密档案柜容器库（Go 1.20）

本仓库实现题面要求的加密容器库：长录音按固定明文块分段，每段使用
**AES-256-GCM** 加密；AAD 绑定**档案标识、版本、段序、明文长度**；另有一把
独立密钥做 **HMAC-SHA256 认证的目录**，目录承诺**总长与完整段布局**，空档案
也写入并可核验目录。每次生成新版本都分配独立的加密上下文（按版本派生独立
AES 密钥 + 独立 nonce 去重集合）。读取请求先核验目录与所有涉及段，全部通过后
才一次性返回裁切结果；并提供物理读取范围记录接口，可证明调阅一小段不会读取
无关密文。

- 语言/工具链：Go `go1.20.2 darwin/arm64`，`go.mod` 声明 `go 1.20`
- 依赖：**仅 Go 标准库**（`crypto/aes`、`crypto/cipher`、`crypto/hmac`、
  `crypto/sha256`、`encoding/binary`、`io`、`os`、`sync` 等），无第三方
  依赖，无需 `go.sum`，`go test ./...` 全程离线可跑
- 数据：测试全部使用进程内合成字节与 `t.TempDir()` 本地文件，不接触真实账户、
  设备、凭据或外部系统；代码只实现题面规定的认证与完整性防御判断，不含任何
  利用/攻击/绕过载荷

## 运行方法

```bash
go version            # 期望 go1.20.x（实测 go1.20.2）
go test ./...         # 运行全部测试与 Example
go test -v ./...      # 列出每个用例
go test -race ./...   # 竞态检测（实测通过）
go test -cover ./...  # 覆盖率（实测 82.8% statements）
```

仅运行物理读取核算用例：

```bash
go test -run 'TestPhysicalReadAccountingSmallRange|TestPhysicalAccountingCrossingRange' -v .
```

## 公开 API

模块路径即 `cabinet`（`go.mod` 中 `module cabinet`），包名 `cabinet`。

### 密钥

```go
type ArchiveID string                 // 稳定的档案标识，进入每段 AAD 与目录

type KeySet struct {
    ManifestKey  []byte               // HMAC-SHA256 目录认证密钥（建议 32B，至少 16B）
    MasterKey    []byte               // 根数据密钥（建议 32B，至少 16B），按版本 HKDF 派生段密钥
}

func NewKeySet(manifestKey, masterKey []byte) (*KeySet, error) // 校验并拷贝
func GenerateKeySet(r io.Reader) (*KeySet, error)               // r==nil 用 crypto/rand
```

两个密钥职责分离；库内不做任何网络/凭据访问。

### 存储

```go
type Store interface {
    io.ReaderAt
    io.WriterAt
    Size() (int64, error)
}

func NewMemoryStore() *MemoryStore          // 并发安全的内存 Store（测试/嵌入用）
func (m *MemoryStore) Bytes() []byte         // 完整容器快照（测试检查明文不落盘）

func CreateFileStore(path string) (*FileStore, error) // O_RDWR|O_CREATE, 0600
func OpenFileStore(path string) (*FileStore, error)   // 打开已有本地文件
func (s *FileStore) Sync() error
func (s *FileStore) Close() error
func (s *FileStore) Path() string
```

`*os.File` 本身实现 `ReadAt/WriteAt`，但 `FileStore` 额外提供 `Size()`。

### 容器与选项

```go
type Option func(*cabinetConfig)
func WithReadTracker(t ReadTracker) Option  // 安装物理读取记录器
func WithSegmentSize(n int64) Option        // 每段明文字节数，必须 >0；默认 1<<20

func Create(id ArchiveID, keys *KeySet, store Store, opts ...Option) (*Cabinet, error)
// 要求 store 为空；写容器头 + 版本 1 的空档案目录（0 段、总长 0）+ 尾部 trailer

func Open(id ArchiveID, keys *KeySet, store Store, opts ...Option) (*Cabinet, error)
// 校验头部档案标识，并立即核验最新目录（HMAC + 布局一致性）
```

### 写入版本与随机读取

```go
func (c *Cabinet) SealVersion(plaintext []byte) (VersionInfo, error)
// 追加一个新版本：派生独立上下文 -> 分段 AES-GCM -> 写段帧 -> 写 HMAC 目录 -> 更新 trailer
// Create 已写入空档案 v1，因此首次 SealVersion 得到 v2，依此类推

func (c *Cabinet) ReadRange(start, end int64) ([]byte, error)
// 读取最新版本的明文 [start,end)，一次性返回；任何核验失败返回 nil + error

func (c *Cabinet) ReadVersionRange(version uint64, start, end int64) ([]byte, error)
// 读取指定版本；version=0 表示最新；旧版本沿目录内 HMAC 绑定的前驱链查找

func (c *Cabinet) LatestInfo() (VersionInfo, error)
func (c *Cabinet) Versions() ([]VersionInfo, error) // 最旧→最新，逐目录验签

func (c *Cabinet) NewRangeReader(version uint64) (*RangeReader, error)
// 返回实现 io.ReaderAt 的明文随机读器；Len() int64；ReadAt 每次同样走完整核验协议
```

```go
type VersionInfo struct {
    Version      uint64
    ArchiveID    ArchiveID
    TotalLength  int64
    SegmentCount int
    SegmentSize  int64               // 已提交布局中最大段明文长度（空档案为 0）
    DirectoryOff int64
    DirectoryLen int64
    PrevVersion  uint64
    Segments     []SegmentLayout
}

type SegmentLayout struct {
    Seq      uint64  // 从 0 开始的段序，绑定 AAD
    PlainLen int64   // 该段明文长度
    Offset   int64   // 段帧在 Store 中的绝对偏移
    FrameLen int64   // = 12(nonce) + PlainLen + 16(tag)
}
```

哨兵错误可用 `errors.Is` 分类：

```go
ErrInvalidArgument   // 参数非法
ErrInvalidKey        // 密钥长度/材料非法
ErrInvalidContainer  // 结构损坏、魔数/长度/布局不一致、档案标识不符
ErrDirectoryAuth     // 目录 HMAC 校验失败（篡改或密钥错误）
ErrSegmentAuth       // 段 AES-GCM/AAD 认证失败（篡改或密钥错误）
ErrRangeOutOfBounds  // 字节范围非法或越界
ErrVersionNotFound   // 版本链中不存在该版本
ErrStore             // 底层存储读写失败
```

### 物理读取范围记录

```go
type ReadKind string
const (
    ReadKindHeader    ReadKind = "header"
    ReadKindTrailer   ReadKind = "trailer"
    ReadKindDirectory ReadKind = "directory"
    ReadKindSegment   ReadKind = "segment"
    ReadKindRaw       ReadKind = "raw"
)

type ReadEvent struct {
    Kind       ReadKind
    Offset     int64    // Store 绝对字节偏移
    Size       int64    // 本次 ReadAt 实际字节数
    Version    uint64   // 段/目录所属版本（段事件必填）
    SegmentSeq uint64   // 段序（段事件必填）
    OK         bool
}

type ReadTracker interface { Observe(ReadEvent) }

type ReadLog struct{ ... } // 并发安全的内置记录器
func NewReadLog() *ReadLog
func (l *ReadLog) Events() []ReadEvent
func (l *ReadLog) Reset()
func (l *ReadLog) SegmentEvents() []ReadEvent
func (l *ReadLog) SegmentBytesRead() int64
func (l *ReadLog) Ranges() []Range        // []Range{{Offset,End}}
func (l *ReadLog) BytesRead() int64

// 不想用 Cabinet 结构化事件时，可包装任意 io.ReaderAt / Store 记录原始 ReadAt：
type TrackedReaderAt struct { Inner io.ReaderAt; Tracker ReadTracker }
type TrackedStore struct { Store; Tracker ReadTracker }
```

## 快速示例

`example_test.go` 中的 `Example` 是可执行、输出被 `go test` 校验的完整示例；
核心流程：

```go
keys, _ := cabinet.NewKeySet(
    []byte("0123456789abcdef0123456789abcdef"), // 32B 目录 HMAC 密钥
    []byte("abcdef0123456789abcdef0123456789"), // 32B 根数据密钥
)
store := cabinet.NewMemoryStore()
log := cabinet.NewReadLog()

c, _ := cabinet.Create("demo-archive", keys, store,
    cabinet.WithSegmentSize(16), cabinet.WithReadTracker(log))

info, _ := c.SealVersion([]byte("the quick brown fox jumps over the lazy dog"))

got, err := c.ReadRange(10, 20) // 只给明文字节范围；跨段也由库裁切
_ = got                          // => "brown fox "
_ = info                         // v2, 3 段, total 43

seg := log.SegmentEvents()       // 恰好 2 个段帧读取（范围跨过 0/1 两段边界）
```

实测 Example 输出（`go test -run Example -v` 通过）：

```text
range="brown fox "
sealed-version=2 segment-count=3 total=43
segment-read-events=2 segment-frame-bytes=88
```

## 容器格式与密码学设计

所有整数大端；文件即 `Store` 上的字节序列：

```text
[容器头]  magic "CABCAB01"(8) | formatVer=1 u16 | headerLen u16 | idLen u16 | ArchiveID
[版本区，按 SealVersion 追加]
  段帧 × N:  nonce(12B 随机) || AES-256-GCM-Seal(明文, AAD)   // 密文+16B tag
  目录记录:  body || HMAC-SHA256(ManifestKey, body)(32B)
    body = magic "CABDIR01" | ver u16 | version u64 | recordLength u64
           | prevDirOffset u64 | prevDirLength u64           // 版本链
           | idLen u16 | ArchiveID
           | totalPlainLen u64 | segmentCount u32
           | 每段: seq u64 | plainLen u64 | offset u64 | frameLen u64
  [尾部 trailer，固定 40B，位于 EOF-40]
    magic "CABTRL01"(8) | latestVersion u64 | dirOffset u64 | dirLength u64
    | flags u32 | reserved u32
```

- **AAD 规范编码**（无歧义、长度前缀）：
  `"cabinet/aad/v1" || u16(len(id)) || id || u64(version) || u64(seq) || u64(plainLen)`，
  四项绑定缺一不可；测试逐字段证明改动任一编码都会使认证失败。
- **目录认证**：HMAC-SHA256 覆盖整个规范目录体（含总长、每段偏移/长度/段序、
  版本与前驱指针），校验使用 `hmac.Equal` 常量时间比较；任何篡改在解析字段前
  即被拒绝。目录解析后还做布局校验：段序连续、`frameLen = 12 + plainLen + 16`、
  段帧物理连续且不越界、明文长度求和等于总长、目录紧跟最后一个段帧、trailer
  指针落在文件内且版本号一致。
- **独立加密上下文**：每个版本用
  `HKDF-SHA256(MasterKey, salt="cabinet/hkdf-sha256/salt/v1",
  info="cabinet/aes-gcm-data-key/v1"+len-prefixed(id)+u64(version), 32B)`
  派生独立 AES-256 密钥；每次 `SealVersion` 新建 `encryptionContext`。
  段 nonce 为 `crypto/rand` 产生的 96 位随机数，上下文内维护已用 nonce 集合，
  碰撞即重取——同一版本密钥下 nonce 不重用；不同版本密钥本身不同，nonce 空间
  相互隔离。nonce 存于段帧前缀，读取时按布局长度精确切分。
- **空档案**：`Create` 立即写入 `version=1、segmentCount=0、totalLength=0` 的
  HMAC 目录与 trailer；测试从原始字节独立验签并校验布局。

## 读取协议（失败不提前输出）

`ReadRange` / `ReadVersionRange` / `RangeReader.ReadAt` 均执行：

1. 读 EOF 固定 trailer → 定位最新目录（带物理读取事件）；
2. 读目录记录 → HMAC 验签 → 解析与布局校验；指定旧版本时沿认证前驱链逐目录核验；
3. 按 `[start,end)` 与各段明文区间求交，得到“所涉及的所有段”；
4. **阶段一（核验）**：按序读取每个完整段帧，用版本上下文做 AES-GCM Open
   （AAD 用目录承诺的 id/version/seq/plainLen），解密结果只保存在局部变量；
   任一读错误或认证失败立即返回 `nil, error`；
5. **阶段二（裁切）**：全部涉及段成功后，才把各段所需子切片拼进唯一结果切片返回。

因此最后一段（或更早段）失败时，调用方拿不到任何明文前缀；测试用故障存储和
密文篡改分别证明了这一点，并通过记录器观察到前面的段确实已被读取核验。

## 验证范围与实测证据

以下均为本工作区实际执行的结果（合成输入、本地离线）：

- `go test ./... -count=1` → `ok cabinet`；共 **26 个顶层测试/Example**
  与 **15 个子测试**全部 PASS（`go test -v` 逐行核对）。
- `go test -race ./... -count=1` → `ok cabinet`（32 goroutine × 40 次随机
  范围并发读 + MemoryStore 并发语义下无数据竞争）。
- `go test -cover ./...` → `coverage: 82.8% of statements`；未覆盖部分主要是
  解析器/存储中难以触发的防御性错误分支。
- `gofmt -l .` 无输出；`go test` 默认携带的 vet 检查通过。

需求点 → 用例映射：

| 题面要求 | 对应用例（`*_test.go`） | 实测断言要点 |
| --- | --- | --- |
| 空档案也有可核验目录 | `TestEmptyArchiveHasVerifiableDirectory` | 原始字节独立 HMAC 验签；total=0/0 段；`[0,0)` 成功；越界报错；事件顺序 trailer→directory |
| 正常加解密与随机范围 | `TestSingleSegmentRoundTrip`、`Example` | 全文与多个子区间逐字节相等；Example 输出被校验 |
| 边界（0/1/段长倍数±1/对齐切点） | `TestRangeBoundariesAcrossSegmentSizes`（12 种长度 × 数百区间 + 12 子测试） | 段长 7，覆盖 0,1,6,7,8,13,14,15,16,100,257；对齐切点及邻域、300 个确定性随机区间 |
| 跨段/交错访问 | `TestPhysicalAccountingCrossingRange`、`TestScatteredInterleavedRanges`、`TestConcurrentRandomReads` | `[10,200)` 恰好读段 0–6；8 个散落区间的物理段集合与覆盖数学一致，重复读取计数正确；并发正确且 `-race` 通过 |
| 只读一小段不读全部密文 | `TestPhysicalReadAccountingSmallRange` | 64B/段、4096B 档案中读 `[200,220)`：仅 1 个段事件 seq=3，物理区间恰为帧 `[446,538)`，读段字节 **92 / 总帧字节 5888（1.56%）**；`TrackedStore` 原始 ReadAt 复核一致；事件顺序 trailer→directory→segment |
| 跨 7 段范围的物理核算 | `TestPhysicalAccountingCrossingRange` | 7 个完整帧各 60B，共 **420B**，与连续跨度 `[seg0.Offset, seg6.End)` 完全相等，无多余段读 |
| 先核实目录与所有段、末段失败不提前输出 | `TestLastSegmentIOFailureReturnsNil`、`TestLastSegmentAuthenticationFailureReturnsNil`、`TestEarlierSegmentAuthenticationFailureReturnsNil` | 故障存储只让末段偏移读失败：返回包装 `ErrStore` 的错误且结果为 nil，记录到前 12 段成功读取；翻转末段密文：13 段全部读取后末段 `ErrSegmentAuth`、结果 nil；翻转第 2 段同样 nil |
| 目录带密钥认证、绑定总长/布局 | `TestDirectoryTamperAndWrongKeys`、`TestTrailerTamperDetected`、`TestMalformedDirectoryRejected`/`TestMalformedTrailerRejected`/`TestMalformedHeaderRejected` | 目录体翻转/MAC 翻转 → `ErrDirectoryAuth` 且 Open 拒绝；错误 ManifestKey → HMAC 失败；正确 ManifestKey+错误 MasterKey → 目录通过、段 `ErrSegmentAuth`；错误 ArchiveID → `ErrInvalidContainer`；截断/坏魔数/虚高段数均被拒 |
| AAD 绑定四要素 | `TestAADBindsArchiveVersionSeqAndLength` | 任一 AAD 字段变化编码不同；seq 不匹配的同长帧被 GCM 拒绝（`ErrSegmentAuth`）；长度不符被布局检查拒绝 |
| 新版本独立上下文、nonce 不复用 | `TestVersionChainAndIndependentContexts`、`TestIdenticalPlaintextAcrossVersionsProducesDifferentFrames` | v1 空/v2/v3 链与前驱指针、按版本读回正确；两版本 HKDF 密钥不同；单上下文 128 个 nonce 无重复；落盘帧 nonce 集合无重复；相同明文在两版本帧字节不同且均可读回 |
| 本地文件持久化、明文不落盘 | `TestFileStoreEndToEndAndNoPlaintextOnDisk` | `t.TempDir()` 文件创建/封印/关闭/重开；多区间与追加新版本后旧版本仍可读；原始文件不含合成明文标记、含容器魔数、大小与布局吻合 |
| `io.ReaderAt` 随机读 | `TestRangeReaderReaderAt` | `io.NewSectionReader`+`ReadFull`、直接 `ReadAt`、越界 `ErrRangeOutOfBounds`、EOF 语义 |
| 记录接口与 API 校验 | `TestCustomTrackerReceivesEvents`、`TestTrackedReaderAtWrapper`、`TestAPIValidation`、`TestMemoryStoreSemantics`、`TestReadLogHelpers` | 自定义 tracker 收到分类事件；裸包装器记录 `{8,12}` 区间；空 id/nil 密钥/nil store/段长 0 或负/非空 Store Create/垃圾 Open/短密钥均报错；固定 reader 生成 32+32B 密钥 |

## 文件清单

```text
go.mod            module cabinet，go 1.20，无 require
keys.go           KeySet、HKDF-SHA256、AAD 编码、按版本加密上下文与 nonce 去重
format.go         容器头/目录/trailer 编码、HMAC 验签、布局校验、VersionInfo
store.go          Store 接口、MemoryStore、FileStore
tracker.go        ReadEvent/ReadTracker/ReadLog/TrackedReaderAt/TrackedStore
cabinet.go        Cabinet、Create/Open、SealVersion、两级核验读取协议、RangeReader、Option
cabinet_test.go   共享合成助手、空档案、单段、边界矩阵
spec_test.go      物理读取核算、交错、失败原子性、篡改/密钥、版本链、文件端到端、并发
malformed_test.go 畸形结构防御解析、Store/Log 语义
example_test.go   可执行并校验输出的公开 API 示例
README.md         本文件
```

## 边界与非目标

- 本库是**容器与认证读写层**：密钥由调用方通过 `KeySet` 提供/保管；不实现密钥
  托管、KMS、网络同步、多写者冲突合并（`SealVersion` 用进程内互斥串行化同一
  Cabinet 句柄的版本追加；多进程并发写同一文件不在支持范围）。
- 目录是“整记录读取 + 验签”的元数据承诺，随段数线性增长；物理读取记录中
  `ReadKindDirectory/Header/Trailer` 属于元数据读取，题面要求控制的是无关
  **密文段帧**读取，测试分别按 `ReadKindSegment`/原始区间核算。
- 所有篡改/故障用例均为针对自身合成容器的标准负面功能测试，用于验证防御性
  校验确实生效；仓库不包含、也不允许生成任何攻击或规避载荷。
