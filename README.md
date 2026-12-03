# stripejournal — 写回条带缓存的日志预留层

用 Go 1.20.2 实现的一个**纯标准库**包：为写回（write-back）XOR 条带缓存提供
“日志槽预留 + 封批合并 + 崩溃恢复”层。所有数据均为本地合成数据，测试不访问网络、
不安装依赖、不读取任何凭据。

## 1. 题面要求与实现对应

| 题面要求 | 实现位置 | 验证测试 |
| --- | --- | --- |
| 每个条带有若干数据块和一个异或校验块 | `Layout{BlockSize, DataBlocks}`、`Layout.Parity` / `XORBlocks`（`layout.go`） | `TestPublicAPISurface`、全部场景 |
| 多笔小写入按到达序生效 | `Admit` 分配单调到达序号；`buildPlanLocked` 按 `requests` 到达序逐补丁合并（`engine.go`） | `TestSmallWritesApplyInArrivalOrder`、`TestTwoRequestsShareDataBlock_RevokeEither` |
| 封批时同一数据块只为最终镜像占一个日志槽 | 预留键 `data:<stripe>:<block>` 去重；计划中每个不同数据块只有一个 `SlotData` 槽，镜像为合并后的最终块 | 上述共享块测试断言 `SlotCount()==2`（1 数据 + 1 校验）与槽内最终字节 |
| 受影响条带各有一个校验槽 | 每个被触及条带生成且仅生成一个 `SlotParity` 槽，镜像由该条带**最终**数据块整体 XOR 得到 | 跨条带测试断言 `DataSlots/ParitySlots/SlotCount` 与 `AffectedStripes` |
| 跨条带写入整体被接收或整体等候 | `Admit` 先计算请求引入的全部新键，容量不足返回 `ErrLogFull` 且不写入任何预留；调用方可在撤销/封批后重试 | `TestCrossStripeRequestAtomicAcceptOrWait`（含“拒绝后无键泄漏”、释放空间后整体接纳） |
| 封批前可撤销某请求，随后重算可用日志数与最终镜像 | `Revoke` 删除请求后 `rebuildReservationsLocked` 从存活请求重建预留集；`Plan` 纯函数重算镜像/校验 | `TestTwoRequestsShareDataBlock_RevokeEither`（撤销先到/后到两个子用例）、`TestRevokeReleasesSlotKeysAndRecomputesAvailability` |
| 崩溃在“日志逐槽落盘”与“批次提交标记”之间：只能恢复上一已提交状态或整个新批 | `Seal` 先逐槽 `AppendSlot`（每条 durable），再 `AppendCommit` 标记，最后才应用；`Recover` 只重放带 marker 且槽数匹配的批，无 marker 的批整体丢弃并裁剪尾部记录 | `TestCrashWindowRecoveryAllOrNothing`：真实文件日志 + 故障注入 + 新引擎重开，覆盖槽 1/2/3/4 后崩溃与 marker 后崩溃共 5 个边界 |
| 两个请求共享数据块，分别撤销先到/后到，核对剩余镜像、校验值、占用槽数 | 表头场景，期望值由测试内独立 XOR 助手计算 | `TestTwoRequestsShareDataBlock_RevokeEither/revoke-earlier-request-A`、`.../revoke-later-request-B` |

## 2. 核心模型

- 块大小固定为 `Layout.BlockSize`（字节）。每个条带含 `Layout.DataBlocks` 个数据块
  `D0..D(k-1)` 和一个校验块 `P = D0 ⊕ D1 ⊕ … ⊕ D(k-1)`。
- 一次 `Request` 是原子到达单元，可含多个 `Write{Stripe, Block, Offset, Data}`
  小范围补丁，可跨条带。请求在 `Admit` 时被深拷贝保存，并获得到达序号。
- 开放批次（open batch）维护两类**槽键**：
  - 数据槽键 `(SlotData, stripe, block)`：同一数据块被任意多请求/补丁触及，
    封批时只对应一个槽，槽内是该块在已提交基线上按到达序打完所有补丁后的**最终镜像**；
  - 校验槽键 `(SlotParity, stripe, -1)`：每个受影响条带一个，槽内是用最终数据块
    （未触及块沿用已提交镜像）重算的 XOR。
- 预留窗口容量为 `Config.LogSlots`（一个开放批次最多预留的不同槽键数）。
  `ReservedSlots()` / `AvailableSlots()` 始终等于当前存活请求键集的去重大小。
- 撤销只移除该请求；随后从全部存活请求重建键集——共享键因仍被其他请求使用而保留，
  仅被撤销请求使用的键被释放，可用槽数与 `Plan()` 的最终镜像/校验随之重算。

### 表头合成数据（块长 8，每条纹 2 个数据块）

已提交基线：`D0="baseD0!!"`、`D1="baseD1!!"`（`P_base = 0000000000010000`）。

- 先到请求 A：对条纹 0 的 D0 在偏移 0 写 `"AAAA"`；
- 后到请求 B：对同一块 D0 在偏移 4 写 `"BBBB"`。

两请求共享 D0 与条纹 0 校验键，因此两笔都接纳后 `ReservedSlots=2`（容量 8 时
`AvailableSlots=6`），封批计划始终是 2 个槽。

| 撤销对象 | 存活写入 | 剩余 D0 最终镜像 | 条纹 0 校验 `P = D0 ⊕ D1`（hex） | 占用槽数 |
| --- | --- | --- | --- | --- |
| 撤销先到的 A | 仅 B（偏移 4） | `"baseBBBB"` = `6261736542424242` | `0000000006736363` | 1 数据 + 1 校验 = 2 |
| 撤销后到的 B | 仅 A（偏移 0） | `"AAAAD0!!"` = `4141414144302121` | `2320322400010000` | 1 数据 + 1 校验 = 2 |
| 都不撤销（对照） | A 然后 B | `"AAAABBBB"` = `4141414242424242` | `2320322406736363` | 2 |

上表数值由测试中的独立 XOR 实现逐字节断言；可运行
`go test -run ExampleEngine_revokeEarlierRequest -v` 查看撤销 A 的真实输出。

## 3. 崩溃协议与恢复语义

封批 `Seal` 的顺序严格为：

1. `Plan()`：纯计算确定性槽序列（数据槽按 `(stripe, block)` 排序，随后校验槽按
   stripe 排序），并分配批次号 `BatchID`；
2. **逐槽落盘**：对每个槽调用 `LogStore.AppendSlot`；`FileLog` 每次写一帧
   （4 字节大端长度 + JSON 载荷）并 `Sync`，返回 nil 即落盘；
3. **提交标记**：全部槽落盘后调用 `AppendCommit(CommitMarker{BatchID, SlotCount})`；
4. 标记成功后才把各槽镜像应用到内存已提交数组、清空开放批次并释放预留。

恢复 `Recover` 扫描日志并按批次分组：

- 有 marker 且 `SlotCount` 与槽记录数一致 → 按日志顺序重放该批**全部**槽镜像
  （槽内即最终块镜像，无需重新合并），计入 `ReplayedBatches`；
- 无 marker（崩溃发生在槽落盘途中或槽全部落盘但 marker 前）→ 整批丢弃，
  其中任何已落盘槽都不应用，计入 `DiscardedBatches`；若存储实现了
  `LogTailTruncator`（`MemoryLog`、`FileLog` 均实现），尾部这些未提交记录被物理裁剪，
  `PrunedRecords` 报告条数；
- 恢复后 `nextBatchID = 最高已提交批次号 + 1`，开放请求状态清空，预留窗口恢复满额；
  对同一存储再次 `Recover` 可重复得到一致状态。

故障模型在测试中以 `faultFileLog` 包装真实 `FileLog` 实现：可在某批次第 k 个槽
落盘后、或在 marker 落盘后返回模拟崩溃错误；随后关闭文件句柄（模拟进程死亡），
用**全新 `Engine` 重开同一文件**执行 `Recover` 并断言数组快照。因此崩溃结论来自
真实文件 I/O 与真实恢复代码路径，而非内存模拟。

## 4. 公开 API

包名 `stripejournal`（模块 `stripejournal`，Go 1.20，仅标准库）。

```go
type Layout struct { BlockSize, DataBlocks int }
func (l Layout) Validate() error
func (l Layout) StripeBlocks() int
func (l Layout) Parity(data [][]byte) ([]byte, error)
func XORBlocks(blocks ...[]byte) ([]byte, error)

type Config struct {
    Layout   Layout // 块几何
    Stripes  int    // 条带总数（>=1）
    LogSlots int    // 开放批次可预留的槽键上限（>=1）
}

type Write struct { Stripe, Block, Offset int; Data []byte }
type Request struct { ID string; Writes []Write }

type Engine struct{ ... }
func NewEngine(cfg Config, store LogStore) (*Engine, error)
func (e *Engine) Layout() Layout
func (e *Engine) CapacitySlots() int
func (e *Engine) ReservedSlots() int
func (e *Engine) AvailableSlots() int
func (e *Engine) Pending() []Request
func (e *Engine) SeedStripe(stripe int, data [][]byte, parity []byte) error // 注入合成/既有基线
func (e *Engine) Snapshot() ArraySnapshot
func (e *Engine) Stripe(stripe int) (StripeImage, error)
func (e *Engine) Admit(req Request) (seq uint64, err error)   // 原子接纳；满则 ErrLogFull
func (e *Engine) Revoke(requestID string) error                // 封批前撤销并重算
func (e *Engine) Plan() (*BatchPlan, error)                    // 不落盘的合并计划
func (e *Engine) Seal() (*BatchResult, error)                   // 落槽→marker→应用
func (e *Engine) Recover() (RecoveryReport, error)             // 重启后恢复

type BatchPlan struct {
    Slots []PlannedSlot; DataSlots, ParitySlots int; AffectedStripes []int
}
type PlannedSlot struct { Kind SlotKind; Stripe, Block int; Image []byte }
type SlotKind uint8
const ( SlotData SlotKind = 1; SlotParity SlotKind = 2 )
func (k SlotKind) String() string

type Slot struct { BatchID uint64; Kind SlotKind; Stripe, Block int; Image []byte }
type CommitMarker struct { BatchID uint64; SlotCount int }
type LogRecord struct { Slot *Slot; Commit *CommitMarker }

type LogStore interface {
    AppendSlot(slot Slot) error
    AppendCommit(marker CommitMarker) error
    Load() ([]LogRecord, error)
}
type LogTailTruncator interface { TruncateRecords(keep int) error }

func NewMemoryLog() *MemoryLog          // 合成/测试用内存日志
func OpenFileLog(path string) (*FileLog, error) // 帧式 fsync 文件日志
func (l *FileLog) Close() error
```

哨兵错误（可用 `errors.Is` 匹配）：`ErrInvalidConfig`、`ErrLogFull`（请求需等候，
调用方在 `Revoke`/`Seal` 释放空间后重试 `Admit`）、`ErrUnknownRequest`、
`ErrDuplicateRequest`、`ErrEmptyBatch`、`ErrEngineFailed`（持久化中途失败后需
`Recover` 或重启）；日志损坏另有 `ErrCorruptLog`。

`Engine` 方法带互斥锁，可并发调用；典型单线程使用流程为：

```go
eng, _ := stripejournal.NewEngine(cfg, stripejournal.NewMemoryLog()) // 或 OpenFileLog
_ = eng.SeedStripe(0, baseDataBlocks, nil) // 可选：合成/既有已提交基线
seq, err := eng.Admit(req1)
_, err = eng.Admit(req2)
_ = eng.Revoke("req1")        // 封批前撤销；ReservedSlots/AvailableSlots/Plan 即刻重算
plan, _ := eng.Plan()         // 查看最终镜像、校验与槽数
res, err := eng.Seal()        // 逐槽落盘 + 提交标记 + 应用
// 进程重启后：
eng2, _ := stripejournal.NewEngine(cfg, fileLog)
report, _ := eng2.Recover()  // 要么上一已提交状态，要么整个新批
```

完整可运行示例见 `example_test.go`（`ExampleEngine_revokeEarlierRequest`，含
`// Output:` 精确断言）。

## 5. 运行方法

环境：macOS（darwin/arm64），已安装 `go version go1.20.2`。模块 `go 1.20`，
**无任何第三方依赖**（`go.mod` 无 `require`，无 `go.sum`），不需要联网或安装依赖。

```bash
# 在本工作区根目录执行：
go test ./...                 # 运行全部测试与示例（题面要求的复核命令）
go test -v -count=1 ./...     # 列出每个测试/子测试的通过情况
go test -race -count=1 ./...  # 竞态检测
go test -vet=all -count=1 ./... # 启用全部 vet 分析器
gofmt -l .                    # 无输出表示格式全部合规
go test -run ExampleEngine_revokeEarlierRequest -v .  # 运行表头示例
```

## 6. 验证范围与实测证据

以下结果均来自本工作区实际执行（2026-12-04，Go 1.20.2 darwin/arm64）：

- `gofmt -l .`：无输出（所有 `.go` 文件格式合规）。
- `go test ./... -count=1`：`ok stripejournal 0.670s`（复跑 `ok stripejournal 0.660s`）。
- `go test -race -count=1 ./...`：`ok stripejournal 0.690s`，无数据竞争报告。
- `go test -vet=all -count=1 ./...`：`ok stripejournal 0.508s`，全部 vet 分析器通过
  （注：独立 `go vet ./...` 在本沙箱被执行权限策略拦截，故以 `go test -vet=all`
  覆盖完整 vet 分析集；`go test` 默认 vet 子集同样在每次测试中执行并通过）。
- `go test -v -count=1 ./...` 实际通过的顶层测试与子测试：
  - `TestTwoRequestsShareDataBlock_RevokeEither`
    - `revoke-earlier-request-A`（撤销先到 A：剩余 `"baseBBBB"`、校验
      `0000000006736363`、槽数 2，逐字节断言）
    - `revoke-later-request-B`（撤销后到 B：剩余 `"AAAAD0!!"`、校验
      `2320322400010000`、槽数 2，逐字节断言）
    - 另含撤销前合并镜像 `"AAAABBBB"`/校验对照、日志记录条数与 marker 内容断言、
      封批后预留清零断言。
  - `TestSmallWritesApplyInArrivalOrder`：三段重叠小写入
    `ABCD`@0、`XY`@1、`Z`@0 → `ZXYD\x00\x00\x00\x00`；并覆盖 `DataBlocks=1`
    时校验块即唯一数据块的边界。
  - `TestRevokeReleasesSlotKeysAndRecomputesAvailability`：容量 3，两请求占满
    3 槽；第三请求跨块等待；撤销中间请求只释放 1 个数据键（共享校验键保留）；
    撤销首个请求后键集清零，等待请求整体接纳，序号与槽计划正确。
  - `TestCrossStripeRequestAtomicAcceptOrWait`：
    - `accept_fit_and_coalesce_across_stripes`：跨 2 条纹请求与已有请求合并为
      3 数据槽 + 2 校验槽；超容量跨条纹请求被拒且预留不变；撤销后重试整体接纳，
      最终覆盖 3 条纹共 6 槽。
    - `rejected_cross_request_leaks_no_keys`：容量 4 下需要 4 个新键的跨条纹
      请求被拒后，`ReservedSlots/AvailableSlots` 仍为 2/2；随后使用其“未分配键”
      的小请求可正常预留，证明无部分预留泄漏。
  - `TestRequestValidationAndLifecycleErrors`：8 个非法请求子用例（空 ID、
    无写入、条纹/块越界、负偏移、空载荷、范围溢出）+ 重复 ID、未知/双重撤销、
    空批 Seal/Plan、非法 Config、nil store。
  - `TestRecoverReplaysCommittedBatchesAndContinuesIDs`：内存日志上两批共
    6 槽重放，快照与原引擎一致；重开后第三批 ID 接续为 3；再次重开重放
    `[1 2 3]` 并校验跨批最终校验值。
  - `TestFileLogAppendLoadTruncate`：真实文件帧写入/重开读取/截断。
  - `TestCrashWindowRecoveryAllOrNothing`（真实文件日志，每子用例独立临时目录、
    独立新引擎重开）：
    - `crash-after-slot-1-of-4`、`crash-after-slot-2-of-4`、
      `crash-after-slot-3-of-4`、`crash-after-slot-4-of-4-before-marker`：
      落盘 B1 槽数分别为 1/2/3/4 且 B1 marker 数为 0；恢复后快照**逐字节等于
      B0 已提交状态**，`ReplayedBatches=[1]`、`DiscardedBatches=[2]`、裁剪条数
      等于崩溃时已落盘槽数，日志仅剩 B0 的 4 条记录；恢复后可封批且批次 ID 复用
      为 2，再次重启后写入仍在。
    - `crash-after-commit-marker`：磁盘上 B1 为 4 槽 + 1 marker；恢复后快照
      **逐字节等于整个 B1 新批**（共享块最终 `"AAAABBBB"`、跨条纹
      `"CCCCCCCC"` 及两条重算校验），`ReplayedBatches=[1,2]`，无丢弃/裁剪。
  - `TestPublicAPISurface`：接口实现断言、布局/奇偶/String 冒烟。
  - `ExampleEngine_revokeEarlierRequest`：可运行示例，Output 精确匹配
    （撤销先到请求后的预留数、计划槽、镜像 hex、封批结果）。

验证方式说明：校验值期望值由测试文件内独立的 `xorBytes` 助手直接对合成字节计算，
未复用实现中的 `XORBlocks`，构成交叉核对；崩溃用例的“期望新状态”在测试中独立
构造，“期望旧状态”取自崩溃前已成功封批的引擎快照，恢复后用 `reflect.DeepEqual`
与逐字节断言比对。

## 7. 文件清单

```
go.mod            模块定义（module stripejournal，go 1.20，无依赖）
layout.go         Layout、块校验、XOR 奇偶计算
request.go        Write/Request、边界校验、深拷贝
log.go            LogStore/LogTailTruncator 接口、MemoryLog、帧式 FileLog
engine.go         预留记账、到达序合并、Plan、Seal 协议、Recover
engine_test.go    全部场景与崩溃矩阵测试（包 stripejournal_test，走公开 API）
example_test.go   表头撤销场景的可运行示例（含 Output 断言）
README.md         本文件
```

## 8. 边界与限制

- 本实现是题面规定的**防御性/一致性逻辑**的可执行模型：日志容量以“开放批次的不同
  槽键数”计；故障注入是测试内的确定性边界模拟（在真实文件日志的每次 durable 追加
  后注入），不包含、也不生成任何攻击或规避载荷。
- `Engine` 单实例的开放批次在封批/撤销前保存在内存；真实进程崩溃会丢失未封批的
  请求集合（需客户端重发），但已落盘日志的提交/未提交语义由 `Recover` 保证。
- `FileLog` 使用长度帧 + JSON 载荷与每帧 `Sync`；本次崩溃模型不制造半帧撕裂写入
  （注入点都在一次完整追加成功之后）。`Load` 对截断/非法帧返回 `ErrCorruptLog`，
  对 marker 槽数不符等不一致返回错误而非静默应用。
- 未实现日志检查点/归档与跨进程多写者锁；`LogStore` 接口允许替换为其他持久化后端。
- 所有验证使用本地合成数据（8 字节块、ASCII 模式字节）与 `t.TempDir()` 临时文件，
  未联网、未访问真实目标、未上传材料、未安装依赖。
