# filterflow — 可嵌入的分区消息分发器（订阅过滤条件迁移）

`filterflow` 是一个纯 Go、无第三方依赖的可嵌入库，演示在**单调分区位置**之上做**订阅过滤条件（filter）的在线迁移**。模块使用 Go 1.20.2（`go.mod` 声明 `go 1.20`）。

## 核心模型

- **分区（PartitionID）**：每个分区有独立、单调递增的位置空间 `Position`（0 起）。`NoPosition = -1` 表示“首消息之前”。
- **过滤版本（Version）**：一个谓词 `Predicate func(string) bool`。版本按位置生效，而不是全局切换。
- **切点（cutover）**：`InstallCutover(id, at, version, pred)` 声明“位置 `>= at` 使用新版本，`< at` 保持原版本”。因为版本按位置选择：
  - 已读未确认的消息在切点前会被**按原过滤重新投递**；
  - 切点之后的消息使用新过滤。
  - 切点落在**已持久结算边界之下**会被拒绝（`ErrCutoverConflict`），避免改写已确认决策。
- **跳过（skip）**：分发器对不匹配消息求值后跳过它们，跳过**同样推进确认边界**——边界 = “每个更早位置要么已确认、要么被当时生效的过滤跳过”的最高位置，且不超过实际投递位置。
- **世代与纪元（generation / epoch）**：每个分区带当前 `generation` 与 `epoch`。会话绑定时记录二者；二者任一前进，旧会话即被隔离（fenced），无法再投递或确认。

## 关键语义

1. **确认边界合并（reconcile）**：`ContiguousBoundary` 合并 `ReceiptStore` 中所有收据。只信任与分区**当前世代+纪元**一致的收据。所有权交接时，`Migrate`/`CompleteMigration` 会把交接瞬间的边界结转（carry-over）为新世代身份下的一条确认收据，因此真实发生的进度不会因换主而丢失，而旧主在交接后伪造的收据会被忽略。
2. **陈旧确认被拒**：
   - 迁移后旧会话 `Deliver`/`Ack` 返回 `ErrStaleGeneration` / `ErrStaleEpoch`；
   - `Reconnect(id, gen)` 仅接受**当前世代**，且总是从持久边界恢复，不能自报偏移；
   - 落盘时旧世代/未来世代的收据在合并时被忽略（`TestReceiptGenerationGuards`、`TestStaleGenerationAckRejected`）。
3. **版本退役取决于所有分区的持久确认**：`Releasability(version)` 返回每个安装该版本的分区“还差到哪个位置”，`Release(version)` 仅当所有相关分区的边界越过该版本覆盖区间 **且该区间已全部追加** 时成功；活跃（最新）版本永不可释放。`Release` 后 `FilterAt` 仍报告历史版本（时间线条目保留），但谓词被释放。
4. **分区暂时迁移**：`Migrate` 后 `Migrating=true`，新订阅被拒（`ErrMigrating`），旧会话被隔离，但追加与切点安装仍可进行；`CompleteMigration` 后以新身份恢复。

## 公开 API

```go
// 构造
New(Config{DefaultBatchSize int}) *Dispatcher
CreatePartition(id PartitionID, store ReceiptStore, v0 Version, pred Predicate) error
Partitions() []PartitionID
HighWater(id) (Position, error)

// 消息
Append(id, payload string) (Position, error)
AppendBatch(id, payloads ...string) ([]Position, error)

// 过滤版本
InstallCutover(id, at Position, version Version, pred Predicate) error
FilterAt(id, pos) (Version, error)
Versions(id) ([]Version, error)
Releasability(version) (VersionStatus, error)
Release(version) error
ReleasedVersions() []Version

// 订阅
Subscribe(id) (*Session, error)                 // 从持久边界开始
SubscribeFrom(id, from Position) (*Session, error)
Reconnect(id, generation uint64) (*Session, error)
(*Session) Deliver(max int) (Batch, error)      // max<=0 用 DefaultBatchSize
(*Session) Ack(through Position) error
(*Session) Cursor() Position
(*Session) ReadHigh() Position
(*Session) Fenced() bool
(*Session) Generation() / Epoch() / ID()
(*Session) Close() error

// 迁移
Migrate(id, newGeneration uint64) error
CompleteMigration(id, newGeneration uint64) error
Migrating(id) (bool, error)
Generation(id) / Epoch(id) (uint64, error)

// 边界
ContiguousBoundary(id) (Position, error)

// 收据存储
NewMemoryStore() *MemoryStore
ReceiptStore interface { Append(Receipt) error; Receipts(PartitionID) []Receipt }
```

`Batch` 含 `Deliveries []Delivery`（每条带 `Message` 与 `Version`，一批可跨切点携带不同版本）、`Skipped []Position`、`ReadThrough`、`AtTail`。

## 运行

```sh
go test ./...          # 全部测试
go test -race ./...    # 竞态检测
go vet ./...           # 静态检查
```

无外部依赖，无需联网。

## 验证范围（本地合成数据）

测试全部使用内存中合成的分区与消息，覆盖：

- **正常场景**：顺序投递、跳过、部分/全部确认、边界推进。
- **批次跨切点**：一批中不同位置携带不同版本（`TestBatchSpanningCutover`）。
- **读到批尾只确认前半批**：切点后旧过滤重放未确认区（`TestReadTailAckFrontHalfThenCutover`、`TestUnackedPrefixKeepsOldFilter`）。
- **偏移冲突**：切点落在已结算边界（含“仅因跳过而结算”的位置）被拒（`TestOffsetConflict`）。
- **分区暂时迁移 + 世代/纪元隔离**：旧会话确认被拒、陈旧收据被忽略、交接结转进度、重连只接受当前世代（`TestGenerationMigrationRefusesReconnect`、`TestEpochFenceKeepsOwnerInPlace`、`TestStaleGenerationAckRejected`、`TestCompleteMigrationAdvancesGeneration`）。
- **从共享收据重启重建**：新分发器仅凭持久存储（模拟进程重启）重建交接后的边界；结转同时写 read+ack 检查点，否则 ack 会被钳制丢失（`TestRebuildFromStoreAfterMigration`、`TestCarryOverWritesReadAndAck`）。
- **合并回执后哪些版本可释放**：单分区多版本链、跨分区门槛、活跃版本不可释放、覆盖区间未全部追加时不可释放、空区间不 pin（`TestAcrossPartitionsRelease`、`TestVersionChainRelease`、`TestReleaseBlockedByUnappendedTail`、`TestReleaseWithEmptyRangeNoPin`、`TestReleaseAfterFullDrain`、`TestCombinedCutoverAndMigration`）。
- **并发**：多会话并发投递/确认、只读查询并发（`TestConcurrentDeliverAck`、`TestConcurrentCutoverBeforeDelivery`），并在 `-race` 下运行。

> 说明：本仓库为独立库实现，接入宿主时需自行提供线程安全、可持久化的 `ReceiptStore`。
