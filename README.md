# printercache — 打印机本地页缓存与擦除回执（Go 1.20.2）

一个仅使用 Go 标准库实现的本地包，模拟保密打印机的**栅格页缓存、条带消费确认、
缓冲区复用闸门、整页清零回执与重启恢复/隔离**。所有数据均为测试生成的合成字节，
不接触真实账户、设备或外部系统；不发起网络请求、不依赖第三方模块。

- 模块名：`printercache`（`go.mod` 中 `go 1.20`，本机工具链 `go1.20.2 darwin/arm64`）
- 包名：`printercache`，根目录即为包目录
- 并发安全：`Cache` 内部用 `sync.RWMutex` 串行化状态迁移，日志单独加锁并逐条 `fsync`

## 1. 题面语义与实现映射

| 题面要求 | 实现位置与行为 |
| --- | --- |
| 同时缓存几份已解密保密文件 | `RegisterDocument(docID, pages)` 可注册多份文档；页面字节复制进缓存，注册事件持久化 |
| 同一栅格页被同文件多个副本引用 | `StartTask(taskID, docID)` 每个任务是文档的一个副本；`FetchPage` 按 `(docID, pageNo)` 去重，多个任务引用同一物理 `Slot`，`MaintenanceSnapshot` 中 `RefCount`/`Refs` 可核对 |
| 任务取消立即阻止继续取页 | `CancelTask` 后 `FetchPage` 立即返回 `ErrTaskCancelled`（锁内先查任务状态）；取消幂等 |
| 已发给打印头的页要等消费回执 | `DispatchStrips` 后引用进入 `dispatched`；未全部结清前 `EraseBuffer/ErasePage` 返回 `ErrStripsOutstanding`（含未结清区间） |
| 只剩待擦除引用才能复用缓冲区 | `ReuseBuffer` 与 `FetchPage` 的分配路径执行复用闸门 `checkReuseGateLocked`：槽上所有引用必须为 `pending_erase`/`erased`，否则 `ErrReferencesActive`；`WithMaxBuffers(n)` 下无可用槽时返回 `ErrBufferPoolExhausted` |
| 分条带读取；一次确认覆盖多个不相邻区间 | `Range{Lo,Hi}` 半开字节区间；`DispatchStrips` 可一次发多个不相邻条带；`AckConsumption(reqID, ranges)` 一次确认可含多个不相邻区间；内部做区间并集/覆盖/差集（`range.go`），支持分批、重叠、乱序确认 |
| 所有已发条带结清才给整页擦除证明 | `wipeSlotLocked` 聚合该物理代次全部请求的未覆盖区间，为空且引用全部待擦除后才真正清零并签发 `ErasureReceipt` |
| 重启后从持久记录恢复 | 目录下 `printer-cache-events.jsonl` 为 append-only JSONL，每次状态迁移 `Append` 后 `Sync`；`NewCache(dir)` 重放全部事件 |
| 无法证明已消费的条带保持隔离 | 重放后凡当前物理代次仍有未被 ack 覆盖的派发区间，槽位置 `quarantined` 并生成 `QuarantineRecord`；隔离槽禁止擦除/复用/被新副本共享；迟到的持久 ack 证明结清后解除隔离 |
| 公开状态仅返回任务自己的页号 | `TaskStatus` 返回 `TaskStatusView.Pages[].PageNo`（任务内 0..N-1），视图不含 `slot_id`/`generation`；测试序列化 JSON 断言无物理字段泄漏 |
| 维护端按物理代次核对确实清零 | 回执以 `(SlotID, Generation)` 为键，含清零后回读摘要 `ZeroDigest = SHA256(Length 个零字节)` 与清空前 `DataDigest`、日志序号；`Cache.VerifyReceipt`/`VerifyGeneration` 对照重放台账，包级 `VerifyReceiptInDir(dir, receipt)` 可脱离运行中的缓存直接核对日志 |

## 2. 状态机

任务状态：`running → cancelled` 或 `running → completed`（终态不可再取页）。

任务×页引用状态（公开 `PageStatusView.State`）：

```
not_fetched ──FetchPage──▶ cached ──DispatchStrips──▶ dispatched
                              │                            │
                              │ Cancel/Complete/Release    │ 全部条带 Ack 结清
                              ▼                            ▼
                        pending_erase ◀───────────── pending_erase
                              │ 物理槽清零并签发回执
                              ▼
                           erased
```

- 从未派发的 `cached` 页在任务取消/完成或显式 `ReleasePage` 时直接进入 `pending_erase`
  （打印头没有可消费的条带）。
- 已派发页即使任务被取消，也必须等消费回执；最后一个条带结清后自动转为
  `pending_erase` 并补记 `page_released`。
- 物理槽 `SlotState`：`in_use → erased`（清零出证）；恢复时存在未证条带则为
  `quarantined`，全部结清后回到 `in_use`。槽复用时代次 `Generation` 单调 +1；
  旧代次回执永久保留，可按旧 `(slot, gen)` 复核。

## 3. 公开 API（摘要）

```go
// 构造与配置
func NewCache(dir string, opts ...Option) (*Cache, error) // 打开/创建并从日志恢复
func WithMaxBuffers(n int) Option                          // 限制物理槽数量（0=不限）
func (c *Cache) Close() error

// 文档与任务（副本）
func (c *Cache) RegisterDocument(docID string, pages [][]byte) error
func (c *Cache) StartTask(taskID, docID string) error

// 任务侧取页 / 条带 / 回执
func (c *Cache) FetchPage(taskID string, pageNo int) (*PageHandle, error)
func (c *Cache) ReadStrip(taskID string, pageNo int, r Range) ([]byte, error)
func (c *Cache) DispatchStrips(taskID string, pageNo int, ranges []Range) (*DispatchResult, error)
func (c *Cache) AckConsumption(requestID string, ranges []Range) error
func (c *Cache) CancelTask(taskID string) error
func (c *Cache) CompleteTask(taskID string) error
func (c *Cache) ReleasePage(taskID string, pageNo int) error

// 擦除证明与缓冲区复用（维护/缓存侧）
func (c *Cache) EraseBuffer(slotID string) (*ErasureReceipt, error)
func (c *Cache) ErasePage(taskID string, pageNo int) (*ErasureReceipt, error)
func (c *Cache) ReuseBuffer(slotID, docID string, pageNo int) (priorReceipt *ErasureReceipt, err error)

// 公开状态（仅任务自己的页号）
func (c *Cache) TaskStatus(taskID string) (*TaskStatusView, error)
func (c *Cache) ListTaskStatuses() []TaskStatusView

// 维护视图与回执核验
func (c *Cache) MaintenanceSnapshot() MaintenanceView
func (c *Cache) Requests() []RequestView
func (c *Cache) Quarantined() []QuarantineRecord
func (c *Cache) Receipts() []*ErasureReceipt
func (c *Cache) FindReceipt(slotID string, generation uint64) (*ErasureReceipt, bool)
func (c *Cache) VerifyReceipt(r *ErasureReceipt) error
func (c *Cache) VerifyGeneration(slotID string, generation uint64) (*ErasureReceipt, error)

// 脱离 Cache 的维护端日志核验
func ReadReceiptsFromDir(dir string) ([]*ErasureReceipt, error)
func VerifyReceiptInDir(dir string, r *ErasureReceipt) error
```

关键类型：`Range{Lo, Hi int}`（半开区间）、`ErasureReceipt`、`PageHandle`
（`Data` 为页字节的独立副本）、`TaskStatusView/PageStatusView`、
`MaintenanceView/SlotView/RefView/QuarantineRecord/RequestView`。

错误均为可 `errors.Is` 的哨兵或带细节的类型错误，例如
`ErrTaskCancelled`、`ErrStripsOutstanding`（`*OutstandingStripsError` 带未结清区间）、
`ErrReferencesActive`（`*ReferencesActiveError` 带阻塞引用）、
`ErrQuarantined`（`*QuarantineError`）、`ErrBufferPoolExhausted`、
`ErrReceiptNotFound`、`ErrReceiptInvalid`。

### 快速示例

```go
c, _ := printercache.NewCache("/tmp/printer-cache-demo")
defer c.Close()

page := make([]byte, 128) // 真实场景为解密栅格；验证中使用合成模式字节
_ = c.RegisterDocument("doc-1", [][]byte{page})
_ = c.StartTask("copy-a", "doc-1") // 同文件的一个副本
_ = c.StartTask("copy-b", "doc-1") // 另一个副本，共享同一物理页

h, _ := c.FetchPage("copy-a", 0)
_ = h
dr, _ := c.DispatchStrips("copy-a", 0, []printercache.Range{{Lo: 0, Hi: 64}, {Lo: 96, Hi: 128}})
// 一次确认覆盖两个不相邻条带
_ = c.AckConsumption(dr.RequestID, []printercache.Range{{Lo: 0, Hi: 64}, {Lo: 96, Hi: 128}})

// copy-b 仍引用同一槽时，整页证明会被拒绝；所有副本结清后才清零出证。
rcpt, err := c.ErasePage("copy-a", 0)
if err != nil { /* ErrStripsOutstanding / ErrReferencesActive ... */ }
_ = c.VerifyReceipt(rcpt)
_ = printercache.VerifyReceiptInDir("/tmp/printer-cache-demo", rcpt)
```

## 4. 持久化与恢复规则

- 日志路径：`<dir>/printer-cache-events.jsonl`，每行一个 `Event{Seq, At, Type, Data}`。
- 事件类型：`doc_registered`（含 base64 页数据，保证重启后可重建缓冲字节）、
  `task_started/task_cancelled/task_completed`、`page_fetched`（绑定 `slot_id+generation`）、
  `strip_dispatched`（请求与区间）、`consumption_ack`（确认区间）、
  `page_released`、`buffer_erased`（载荷即回执）、`slot_reused`（代次推进）。
- 恢复后对账：
  1. 由派发/确认区间并集推导每个请求的结清情况；
  2. 引用状态按“已擦除 → 有未结清条带 → 已释放/全部结清/终态任务 → cached”推导，
     可容忍“ack 已落盘而 release 未及落盘”的崩溃窗口；
  3. 当前物理代次存在未证明消费的区间即置 `quarantined`，直到后续持久 ack 证明。
- 回执按物理代次永久索引；槽复用使代次 +1，旧回执仍可核验，伪造新代次回执会因
  台账无记录而失败。

## 5. 运行方法

环境要求：Go 1.20.2（`go.mod` 声明 `go 1.20`，无第三方依赖，无需联网或 `go mod download`）。

```bash
# 全部测试（题面要求的命令）
go test ./...

# 详细用例清单
go test -count=1 -v ./...

# 并发交错 + 数据竞争检测
go test -race -count=1 ./...
go test -race -count=3 ./...

# 全量 vet（通过 go test 的 -vet=all 入口）
go test -vet=all -count=1 ./...

# 格式检查（应无输出）
gofmt -l .
```

## 6. 验证范围与实测证据

验证全部基于 `t.TempDir()` 下的本地合成数据（确定性模式字节）与离线普通功能/并发测试，
共 **20 个测试函数**，最近一次实测（本机 `go1.20.2 darwin/arm64`）：

| 命令 | 结果 |
| --- | --- |
| `go test ./...` | `ok printercache`（20 用例全部 PASS） |
| `go test -count=1 -v ./...` | `PASS` 20/20，`ok printercache 2.219s` |
| `go test -race -count=3 ./...` | `ok printercache 6.115s`（无 data race） |
| `go test -vet=all -count=1 ./...` | `ok printercache 1.986s` |
| `go test -count=1 -cover ./...` | `ok printercache 83.3% of statements` |
| `gofmt -l .` | 无输出 |

覆盖的题面场景（含边界与交错）：

- 区间代数：排序合并、不相邻条带覆盖/差集、重叠与乱序分批 ack、区间合法性（`range_test.go`）。
- 多文档同时缓存；同文件两副本共享同一物理槽（refcount=2）且字节一致；
  `PageHandle` 返回独立副本；公开 JSON 状态不含 `slot_id`/`generation`，页号为任务自有编号。
- 取消后立即阻止后续取页（`ErrTaskCancelled`）且取消幂等；已派发的两个不相邻条带在
  部分 ack 后仍阻止整页证明，全部结清后才出证；回执摘要/台账/目录日志三重核验；
  白盒断言缓冲字节确实全零；擦后旧代次 `ReadStrip` 返回 `ErrGenerationGone`；擦除幂等。
- 单次 ack 覆盖四个乱序、不相邻区间；重叠分批 ack 的合并覆盖；确认未派发区间被拒。
- `WithMaxBuffers(1)` 下活动引用导致池耗尽与复用闸门拒绝；释放后复用触发旧代次清零回执、
  代次 1→2→3 推进；旧代次回执在复用后仍可按物理代次核验，新代次无回执时
  `VerifyGeneration` 返回 `ErrReceiptNotFound`。
- 两副本各读同一共享页的不同半区：一个结清后另一个未结清时，擦除报
  `ErrStripsOutstanding`、复用报 `ErrReferencesActive`；两者结清后共享页只产生**一张**回执。
- 回执篡改（改代次/改零摘要/改回执 ID）分别被台账或自校验拒绝；维护端
  `VerifyReceiptInDir` 离线核验通过。
- 边界参数：空文档 ID、无页、空页、未知文档/任务、重复任务、页号越界、先派发后取页、
  未知请求/槽、越界条带、完成后取页、取消已完成任务、Close 后操作返回 `ErrClosed`。
- 重启恢复：派发两条不相邻条带只 ack 一条 → 重开后唯一隔离记录为未证明区间，
  擦除/复用/任务擦除均返回 `ErrQuarantined`，新副本获得独立新槽；迟到 ack 后隔离解除、
  出证成功；第三次重开回执恢复且仍可核验、无隔离。
- 无任何 ack 的派发跨两次重启始终隔离且无回执；取消后未派发页随任务状态恢复，
  重启后取页仍被拒且可正常擦除；JSONL 日志重放不产生重复回执。
- 并发交错：16 个任务副本并发对同一共享页取页/派发/分批 ack，最终一次协调擦除成功且仅一张回执；
  12 条独立任务流水线并发运行，另有取消者（取消 worker-00/01）与回执核验 goroutine，
  `-race -count=3` 通过；结束后关闭并重开，日志重放一致、无隔离、所有回执可核验。

未覆盖/刻意不做：真实打印头驱动、真实加密/密钥管理、跨进程文件锁与断电瞬间的
`torn write` 恢复报错策略（当前日志损坏行会返回错误而非静默丢弃）；这些超出题面的
本地防御性建模范围。覆盖率未达 100% 的语句主要是日志写入失败等难以在普通功能测试中
注入的防御性错误分支。

## 7. 安全与合规说明

本仓库只实现题面规定的**防御性状态管理**（缓存引用计数、清零证明、消费凭证核对、
崩溃后隔离），不包含任何利用、入侵、攻击或规避载荷；测试仅使用合成输入与本地离线
功能/并发测试，不读取凭据、不联网、不上传材料、不安装依赖。
