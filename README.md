# badsector — 块设备仿真器的坏扇区管理层

纯 Go（仅标准库，`go 1.20`）实现的坏扇区管理层：磁盘按磁道划分，每道由
`DataPerTrack` 个数据位和紧随其后的 `SparePerTrack` 个**连续备用位**组成，
每个物理位存放一个 `SectorSize` 字节扇区。包名 `badsector`，模块名
`badsector`，无任何第三方依赖、无网络访问。

## 语义模型

- **建盘（出厂缺陷处理）**：`Create` 对每一条磁道按物理次序（数据位
  `0..DataPerTrack-1`，然后连续备用位
  `DataPerTrack..DataPerTrack+SparePerTrack-1`）遍历全部物理位，跳过出厂坏位，
  依次为该道的 `DataPerTrack` 个逻辑扇区分配当前好位。因此数据区的出厂坏位会
  自动由**同道备用区**补足；LBA 按磁道固定编号：第 `t` 道拥有
  `[t*DataPerTrack, (t+1)*DataPerTrack)`。若某道出现在建盘时的坏位数超过
  备用位数（好位总数不足 `DataPerTrack`），返回 `ErrFactoryTooMany` 并删除
  半成品映像。
- **运行期缺陷注入**：`InjectFault(phys, recovered)` 上报一个物理位损坏：
  - 该位已是已知坏位 → 判定为**重复通知**，幂等无副作用（`Duplicate=true`），
    不重复消耗备用位；
  - 该位当前不承载任何逻辑扇区（空闲备用位）→ 仅登记坏位；
  - 该位承载可读 LBA → **只**把这一个受影响扇区按物理次序迁移到同道第一个
    可用备用位；其他映射与全部 LBA 编号保持不变；
  - 备用位本身可能是之前的重映射目标，再次损坏时同一规则级联迁移；
  - 备用池耗尽且仍有扇区需要安置时，或上层未提供救回数据时，该 LBA 被标记为
    **不可读**（`Read` 返回包装 `ErrUnreadable`），结果中
    `SpareExhausted=true`。耗尽是建模结果而非 Go 错误；参数/持久化故障才返回
    `error`。
- **救回数据**：`recovered` 为非空且长度等于 `SectorSize` 时，视为上层（ECC/
  重试/缓存等）救回的扇区内容，直接写入新备用位；传 `nil`/空切片表示救不回。
  仿真器不会从已标记损坏的物理位静默拷贝旧字节（`ReadPhysical` 对坏位返回
  `ErrBadPosition`；`ReadPhysicalRaw` 仅供映像检查）。
- **不可读扇区的恢复写入**：对不可读 LBA 调用 `Write` 会分配新的同道备用位、
  写入数据并恢复可读；若备用池已耗尽则返回 `ErrSpareExhausted`，状态不变。
- **双向定位**：`LocateLBA(lba) (Phys, readable)` 与
  `LocatePhysical(phys) (lba, mapped)`；另有 `Info`、`MapSnapshot`、
  `BadPositions`、`FactoryBad`、`FreeSpares`、`ParsePhys`/`Phys.Index`
  全局物理序号互转。
- **持久化**：单个映像文件 = 128 字节定长头（魔数 `BADSECT1`、版本、几何、
  数据区大小、元数据偏移）+ 原始物理扇区区（偏移 128 起，按
  `Phys.Index(g)*SectorSize` 寻址）+ JSON 元数据帧（几何、出厂/运行坏位表、
  每个 LBA 的状态与当前 backing）+ 4 字节大端长度与 8 字节魔数
  `BSMETA01` 尾帧。每次写数据、注入、重映射、状态变更都立即 `WriteAt` 并
  `Sync` 元数据；`Close` 再 `Sync` 并关闭。`Open` 会完整校验头/尾/JSON/映射
  一致性，篡改或截断返回包装 `ErrInvalidImage`。重新打开后映射、坏位集合与
  已写扇区内容均可读回原值。
- 所有公开方法经同一把互斥锁串行化，可并发调用（已用 `-race` 与并发测试验证）。

## 公开 API 速览

```go
import "badsector"

g := badsector.Geometry{
    Tracks: 4,            // 磁道数
    DataPerTrack: 16,     // 每道数据位数 = 每道逻辑扇区数
    SparePerTrack: 4,     // 每道连续备用位数
    SectorSize: 512,      // 每扇区字节数
}

// 建盘：factoryBad 可重复/乱序，内部去重、排序、校验。
d, err := badsector.Create("/tmp/disk.img", g, []badsector.Phys{
    {Track: 0, Slot: 3}, // 出厂坏位（可为数据位或备用位）
})
defer d.Close()

// 逻辑读写（data 长度必须恰为 SectorSize；Read 返回全新切片）。
_ = d.Write(0, make([]byte, g.SectorSize))
buf, err := d.Read(0) // 不可读时 errors.Is(err, badsector.ErrUnreadable)

// 注入运行期缺陷；recovered 为上层救回的 SectorSize 字节，或 nil。
res, err := d.InjectFault(badsector.Phys{Track: 0, Slot: 3}, recovered)
// res.AffectedLBA / res.RemappedTo(*Phys) / res.Recovered /
// res.Unreadable / res.SpareExhausted / res.Duplicate

// 双向定位与状态查询。
p, ok := d.LocateLBA(0)          // 逻辑 -> 物理（ok=当前可读）
lba, ok := d.LocatePhysical(p)   // 物理 -> 逻辑（ok=当前承载可读 LBA）
_ = d.Info(0)                    // Entry{LBA, Readable, Backing}
_ = d.MapSnapshot()              // 全部 LBA 状态
_ = d.BadPositions()             // 出厂 ∪ 运行坏位（有序）
_ = d.FactoryBad()
free, _ := d.FreeSpares(0)       // 某道当前可分配备用位
idx := p.Index(g)                // Phys -> 全局物理序号
pp, _ := badsector.ParsePhys(g, idx)

// 重新打开映像。
d2, err := badsector.Open("/tmp/disk.img")
```

错误哨兵（均可用 `errors.Is` 判定）：`ErrInvalidGeometry`、`ErrInvalidPhys`、
`ErrInvalidLBA`、`ErrBadDataLength`、`ErrFactoryTooMany`、`ErrUnreadable`、
`ErrBadPosition`、`ErrSpareExhausted`、`ErrInvalidImage`、`ErrImageExists`、
`ErrClosed`。

可运行文档示例见 `example_test.go` 的 `ExampleDisk`（`go test` 会校验其
输出）。

## 运行方法

环境：Go 1.20.2（`go version go1.20.2 darwin/arm64` 实测），无需下载依赖。

```sh
# 运行全部测试（题面要求的命令）
go test ./...

# 详细输出
go test -count=1 -v ./...

# 竞态检测
go test -race -count=1 ./...

# 覆盖率
go test -count=1 -cover ./...

# 仅运行示例
go test -run ExampleDisk -v ./...

# 格式检查（无输出即合格）
gofmt -l .
```

## 验证范围（本地合成数据，全部为临时目录中的合成映像）

测试文件：`helpers_test.go`、`disk_test.go`、`fault_test.go`、
`robustness_test.go`、`example_test.go`。共 20 个测试函数（含 9 个损坏映像
子用例）与 1 个可执行 Example，覆盖题面要求的正常场景与全部边界/交错：

| 题面要点 | 对应测试 | 实测断言 |
| --- | --- | --- |
| 正常建盘、数据位/备用位布局、初始零值 | `TestInitialMappingIsIdentityAndZeroed` | 初始恒等映射、反向定位、各道空闲备用列表、初始全零 |
| 按物理次序跳过出厂坏位、同道备用补足 | `TestFactoryBadSkippedInPhysicalOrderFromSameTrackSpare` | 精确断言 8 个 LBA 的落点（含坏数据位由首个备用位补足、坏备用位跳过）、坏位去重排序、写入字节落在新落点 |
| 出厂坏位超过备用容量的边界 | `TestCreateRejectsFactoryDefectsBeyondSpareCapacity`、`TestZeroSpareTrackBoundary` | 返回 `ErrFactoryTooMany`、半成品文件删除；恰好达上限可建盘；`SparePerTrack=0` 边界 |
| 逻辑读写 | `TestWriteReadAndReopenPersists`、`TestLogicalArgumentValidation` | 全 LBA 模式数据读写；LBA/长度/物理位/救回长度非法均返回哨兵且拒绝时状态不变 |
| 运行期坏位只迁移受影响扇区、后继编号不变 | `TestFaultRemapWithSalvagedDataAndDuplicateReplay`、`TestInterleavedFaultsWritesAndCrossTrackIsolation` | 仅目标 LBA 改道；其余映射逐一对账；LBA 编号恒定；新备用位内容等于救回数据（含模拟 ECC 纠错改一字节） |
| 救不回标不可读、可再写复活 | `TestFaultWithoutRecoveryMarksUnreadableAndWriteRevives` | `Read` 返回 `ErrUnreadable`、状态持久；随后 `Write` 分配备用并恢复，二次重开仍正确 |
| 备用位再次损坏（级联） | `TestConsecutiveBadPositionsCascadeAndTrackExhaustion`、`TestFaultScriptDeterministicReplay` | 坏位命中已重映射备用 → 再迁移；脚本中每一步落点精确断言 |
| 连续坏位、整道备用耗尽 | `TestConsecutiveBadPositionsCascadeAndTrackExhaustion`、`TestExhaustionWithRecoveredDataAndSingleSpare` | 5 个连续物理位全部损坏后坏位集合精确、`FreeSpares` 为空、带救回数据也只能标不可读、写入返回 `ErrSpareExhausted` |
| 重复通知可回放 | `TestFaultRemapWithSalvagedDataAndDuplicateReplay`、`TestFaultOnFreeSpareOnlyRecordsDefect`、`TestConsecutive...`、`TestFaultScriptDeterministicReplay` | 同一坏位重复通知（带/不带数据、重开后重放）均 `Duplicate=true` 且不消耗备用、不改映射 |
| 故障脚本可回放/确定性 | `TestFaultScriptDeterministicReplay` | 同一脚本在两个独立映像上的 `MapSnapshot`、坏位集合、各 LBA 读出完全一致；脚本终态重开后保持 |
| 交错场景与跨道隔离 | `TestInterleavedFaultsWritesAndCrossTrackIsolation` | 3 道 ×（故障/重映射/自由备用损坏/多次写入/级联耗尽）交错；各道备用池独立核算；重开后全量对账 |
| 未涉及的已写扇区重开读原值 | `TestUntouchedWrittenSectorsSurviveFaultRemapAndReopen`、`TestWriteReadAndReopenPersists` | 全部 12 个 LBA 先写确定性模式，注入两类故障并关闭重开，逐字节相等；重映射扇区新位置 raw 字节亦相等 |
| 双向定位 | 上述各测试 + `TestPhysIndexRoundTrip` | `LocateLBA`/`LocatePhysical` 往返、`ParsePhys`/`Phys.Index` 全序号往返、坏位/空闲位反向查不到映射 |
| 映像损坏/截断防御 | `TestOpenRejectsCorruptImages`（9 子用例）、`TestOpenErrorsAndUseAfterClose` | 短头、坏魔数、版本、几何、元数据偏移、尾魔数、长度超限、JSON 损坏、元数据截断、不存在文件、非映像文件均返回 `ErrInvalidImage`/ENOENT；Close 后方法返回 `ErrClosed` |
| 并发安全 | `TestConcurrentLogicalAccess` | 16 goroutine 并发写读不同 LBA，`-race` 无告警，重开后值正确 |
| 可运行文档 | `ExampleDisk` | 示例输出由 `go test` 自动比对通过 |

## 实测结果记录

在本工作区（macOS / darwin-arm64，Go 1.20.2）实际执行：

- `go test -count=1 ./...` → `ok badsector`，全部测试与 Example PASS；
- `go test -race -count=1 ./...` → `ok badsector`（无数据竞争报告）；
- `go test -vet=all -count=1 ./...` → `ok badsector`（全部 vet 分析器通过；
  注：本环境直接执行 `go vet`/`go build` 需额外授权，故以 `go test`
  内置 vet 与 `-vet=all` 作为静态检查证据，包本身由 `go test` 成功编译）；
- `go test -count=1 -cover ./...` → 覆盖率 `86.8%` 语句；未覆盖部分主要是
  无法在合成测试中自然触发的 `WriteAt`/`Sync` 操作系统错误分支与少量防御性
  校验分支；
- `gofmt -l .` → 无输出。

所有数据均由测试用 `patternFor` 等本地确定性合成生成，映像位于
`t.TempDir()` 临时目录，不读取任何凭据、不访问网络、不安装依赖、不上传
材料。本包只实现题面规定的存储管理与防御性校验，不包含任何利用或攻击载荷。

## 限制与设计说明

- 映像为单文件、固定布局；元数据采用 JSON（便于审查与回放），每次变更全量
  重写元数据帧并截断旧尾；测试规模下开销可忽略，若用于大容量设备可改为
  日志式/CRC 元数据。
- 坏位状态是永久的：通知一个已知坏位永远是幂等重复；本仿真不实现“坏位
  恢复”。
- `ReadPhysicalRaw` 会绕过坏位检查直接读原始字节，仅用于测试与映像检查；
  重映射决策从不使用它，以保证“救不回即不可读”的语义不被绕过。
