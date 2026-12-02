# flightrecorder — 小容量飞行记录器

用 Go 1.20 实现的常开式飞行记录器（黑匣子）：持续接收按序编号、各带字节
大小的原始事件，在人工或自动触发时保留触发点前后各若干条事件；容量受限时
按确定性规则逐出或整窗撤销，并支持状态封存/恢复，恢复后的观察结果与连续
运行完全一致。

## 运行方法

```bash
go test ./...            # 全部测试（含确定性单测与随机差分测试）
go test -race ./...      # 竞态检测
go test -cover ./...     # 覆盖率（当前 95.2%）
go test -v ./...         # 查看每个用例
```

仅依赖 Go 标准库（`encoding/gob`、`bytes`、`errors`、`fmt`、`math/rand`
仅测试使用），无需联网、无需安装第三方依赖。

## 公开 API

包名 `flightrecorder`，模块名 `flightrecorder`。

| 符号 | 说明 |
| --- | --- |
| `New(capacity int64) *Recorder` | 构造指定字节容量的记录器；负容量 panic |
| `(*Recorder).Ingest(data []byte) int64` | 写入一条事件，返回其序号（从 1 起单调递增）；数据会被复制。单条超过容量则不占缓冲，留下 `oversize` 缺口 |
| `(*Recorder).AddTrigger(id string, anchorSeq, before, after int64, priority int) error` | 在已到达的 `anchorSeq` 上登记触发窗口 `[anchor-before, anchor+after]`（下界截断到 1）；`priority` 数值越小优先级越低 |
| `(*Recorder).TriggerViews() []TriggerView` | 按创建顺序返回所有触发（含已撤销）的完整视图 |
| `(*Recorder).Snapshot() ([]byte, error)` | 封存完整状态（gob 字节，确定性顺序） |
| `Restore(data []byte) (*Recorder, error)` | 从快照恢复，可继续输入；损坏字节返回错误 |
| `(*Recorder).Capacity() / UsedBytes() / Head()` | 容量、当前缓冲占用字节、下一条事件序号 |

视图类型：

- `TriggerView`：`ID/Anchor/Before/After/Low/High/Priority/Status/RevokeReason/ReadableBytes/Events`。
- `EventView`：`Seq/Size/Readable/Open/Data/GapReason`。`Readable` 时 `Data`
  是内部字节的副本；缺口时 `GapReason` 非空；未到达序号 `Open=true`。
- 状态常量：`StatusOpen`（尾部事件尚未到齐）、`StatusComplete`、`StatusRevoked`。
- 缺口原因常量：`ReasonOversize`（单条超限，从未入缓冲）、
  `ReasonEvicted`（曾入缓冲后被环形覆盖逐出）。

## 容量与撤销规则（题面语义的实现约定）

1. **环形逐出**：写入新事件会使 `UsedBytes + size > capacity` 时，先反复
   逐出缓冲中**序号最小且不受任何存活窗口保护**的事件，被逐事件转为
   `evicted` 缺口（声明的字节大小保留，原始字节丢弃）。
2. **整窗撤销**：若没有可逐出的无保护事件，则按
   **优先级数值小者先撤销、同优先级按创建时间先者先撤销**选出一个存活窗口
   整窗撤销，记录带序号的撤销理由；撤销后回到第 1 步重新计算保护集合，
   每撤销一个窗口都重算，直到新事件装得下。已撤销窗口仍保留在
   `TriggerViews` 中，范围不变并携带撤销理由。
3. **单条超限**：`size > capacity` 的事件不参与逐出/撤销，直接分配序号并
   记为 `oversize` 缺口，不占用任何缓冲空间，不影响后续编号。
4. **重叠共享**：触发窗口只保存序号区间，底层事件在缓冲中只占一份；任一
   存活窗口覆盖即受保护。
5. **开放尾部**：窗口上界超过当前 `Head` 的序号在视图中标记为 open，
   不计入可读字节；事件后续到达时自动转为可读或缺口。
6. **封存一致性**：快照包含全部事件字节、缺口原因、窗口（含撤销理由）与
   计数器，gob 编码前各切片按序号排序保证字节确定；恢复后的记录器在相同
   输入流下与连续运行记录器的 `TriggerViews` 逐字段一致。

边界处理：零字节事件可读且不占空间；零容量记录器中只有零字节事件可读；
重复 ID、空 ID、越界 anchor、负 before/after 均返回错误。

## 验证范围

全部使用本地合成数据，无网络与外部依赖。

- `TestBasicWindow`：前后窗口、可读字节求和、open 尾部、返回数据与入参
  切片的复制隔离。
- `TestOverlappingWindows`：重叠触发共享一份底层存储（登记触发不增加
  占用），联合保护下无保护事件才被逐出。
- `TestEvictionAndGap`：环形覆盖产生 `evicted` 缺口（保留声明大小）、
  晚到触发如实列出缺口、open 与缺口并存、全保护时撤销自身窗口后继续逐出。
- `TestRevokePriority`：低优先级窗口先被整窗撤销，高优先级保护事件存活。
- `TestRevokeSamePriorityFIFO`：同级触发按创建先后撤销。
- `TestOversizeEvent`：超限事件为 `oversize` 缺口、不占空间、编号连续。
- `TestInterleaved`：触发、超限、撤销、晚到窗口与 open 尾部在同一事件流
  中交错；已撤销窗口范围不变且带理由。
- `TestEdgeCases`：零字节事件、零容量、全部非法入参。
- `TestNewNegativeCapacityPanics` / `TestRestoreCorrupt`：构造与损坏快照。
- `TestSnapshotParity`：在含超限与撤销的操作流中途封存恢复，逐步比对视图，
  并断言两条路径最终快照字节完全相同。
- `TestRandomizedSnapshotParity`：4 个固定种子、每流 400 步随机操作
  （约 60% 写入含超限事件、25% 随机窗口/优先级），多次中途封存恢复，
  每一步都与连续运行参照做全字段差分，并校验容量不变量与快照确定性。

## 已知边界（如实记录）

- 实现为单 goroutine 使用，未加锁；`-race` 下的单 goroutine 测试通过，
  但不承诺并发安全。
- `go vet` 在本环境需额外授权未能执行；已通过 `go build`（测试编译）、
  `gofmt`、`go test -race` 与 95.2% 语句覆盖率的实测验证。
- 撤销理由字符串含撤销计数与触发 ID，属于可读诊断信息；跨版本恢复的字节
  兼容性以当前版本 gob 结构为准。
