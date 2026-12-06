# tapearchive —— 本地虚拟归档带：成组追加与重新挂载

用 Go 1.20.2 实现的本地虚拟归档带库。磁带包含**两个互相独立、只追加的分区**
（`data` 数据分区与 `catalog` 目录分区），支持：

- **成组追加（归档单）**：按严格三阶段写入——
  1. 向数据分区写**含长度字段与 SHA-256 内容摘要的数据记录**（记录体内嵌对象内容）；
  2. 向目录分区追加**引用数据帧物理带位**（偏移 + 整帧长度 + 摘要）的目录条目；
  3. 向目录分区写入**组尾标**，尾标携带上一个“已提交尾标整帧哈希”，形成哈希链
     （首代链接值为全零），并覆盖本组全部目录帧的拼接哈希。
- **掉电前缀恢复**：一次掉电可能只在任一分区留下末笔写入的前缀。挂载扫描器
  以魔数 + 帧长 + CRC32 严格成帧，遇到残缺区间时**逐字节重同步**到下一条完整帧；
  残缺前缀即使在多次重试后被后续记录夹在中间，也能被跳过并精确记账。
- **只展示完整连续提交**：挂载时对每个尾标核验其目录窗口的帧哈希、目录→数据
  物理引用与长度/摘要/订单/键一致性、代次位置与前链链接；任一不满足则该尾标
  及其后链条不予承认（`RecoveryReport.ChainBroken` / `RejectedTails` 可观测）。
- **孤立记录即实际占用**：已落带的完整孤立帧与残缺前缀都计入分区物理长度与
  `RecoveryReport`；任何写入都追加在分区真实末端，库内没有任何截断/覆盖 API。
- **重试不丢旧带位**：同一 `Order.ID` 若已提交且内容一致，幂等返回既有代次、
  零写入；若上次尝试只留下孤立记录（未形成连续提交），重试会在当前物理末端
  之后追加全新一组，旧字节原样保留（测试以“历史镜像前缀不变”断言）。
- **按已提交代次读取 + 继续追加**：`ReadObject(gen, key)` /
  `ReadGenerationObjects(gen)` 从物理带位读回并复验摘要；`AppendOrder` 可在
  任意一次 `Open`/`Remount` 后继续。
- **逻辑末端 vs 物理写入点**：`Endpoints()` 同时给出最近连续提交代次/尾标末端/
  已提交数据末端，以及两个分区的真实物理长度（含全部孤儿与残缺前缀），
  跨多次挂载可区分“逻辑可读末端”和“下次物理写入点”。

仅使用 Go 标准库，无第三方依赖、无网络访问；全部验证使用本地合成数据与
内存/临时目录文件，不接触任何真实账户、设备或外部系统。

## 目录结构

```
go.mod                  模块 tapearchive，go 1.20，零依赖
frame.go                物理帧格式、确定性编解码、带重同步的分区扫描与区间记账
partition.go            Partition 接口、Tape、内存分区 MemPartition、文件分区 FilePartition
fault.go                合成掉电/末笔前缀故障注入层（CrashPartition 与决策器）
archive.go              Open 挂载恢复、AppendOrder 三阶段成组提交、代次读取、Endpoints/Report
archive_test.go         正常场景、幂等、非法订单、Remount、文件后端三次挂载
recovery_test.go        掉电窗口矩阵、跨多次挂载交错/重试不变量、文件后端崩溃重试
frame_internal_test.go  包内编解码往返、扫描记账/重同步、篡改检测、帧封装回归
README.md               本文件
```

## 公开 API（概要）

```go
// 介质与挂载
tape := tapearchive.NewMemTape()                    // 内存虚拟带（测试/默认）
tape, err := tapearchive.OpenFileTape(dir)          // 或：dir/data.tape、dir/catalog.tape 落盘
a, err := tapearchive.Open(tape)                    // 挂载 + 崩溃恢复
a2, err := a.Remount()                              // 同带重新挂载（等价 Open(a.Tape())）

// 成组追加（Order.ID 为重试幂等键）
g, err := a.AppendOrder(tapearchive.Order{
    ID: "ORDER-0001",
    Objects: []tapearchive.Object{
        {Key: "report.pdf", Content: []byte("...合成内容...")},
        {Key: "meta.json",  Content: []byte(`{}`)},
    },
})
// g.Number 为 1-based 已提交代次；g.TailHash / g.PrevTailHash 为哈希链链接值。

// 按已提交代次读取
content, err := a.ReadObject(g.Number, "report.pdf")          // 读回并复验 SHA-256
objs, err := a.ReadGenerationObjects(g.Number)                // 按目录顺序取整代对象
gs := a.Generations()                                         // 全部已提交代次快照
g1, err := a.Generation(1)                                    // 单个代次元数据/引用

// 端点与恢复报告
ep := a.Endpoints()
// ep.LogicalGeneration / LogicalTailEnd / LogicalDataEnd  —— 逻辑可读末端
// ep.PhysicalDataEnd / PhysicalCatalogEnd                —— 下次物理写入点（含孤儿）
rep := a.Report()
// rep.CommittedGenerations / OrphanDataRecords / OrphanCatalogEntries
// rep.StrandedRegions / StrandedBytes / ChainBroken / Regions / RejectedTails

tape.Close() // 文件后端关闭句柄（内存后端为空操作）
```

哨兵错误可用 `errors.Is` 判定：

```go
tapearchive.ErrInvalidOrder        // 空 ID / 无对象 / 空键 / 重复键 / ID 超长
tapearchive.ErrGenerationNotFound  // 代次不存在
tapearchive.ErrObjectNotFound      // 代次中无此键
tapearchive.ErrOrderIDConflict     // 同一 Order.ID 已以不同内容提交
tapearchive.ErrChecksumMismatch    // 读回内容摘要不符（防御性校验）
tapearchive.ErrPowerLoss           // 仅故障注入层返回：模拟掉电
```

### 合成掉电注入（离线测试/恢复演练）

`fault.go` 提供的是**功能级前缀截断**工具，不包含任何攻击载荷：

```go
base := tapearchive.NewMemTape()
faulty := &tapearchive.Tape{
    Data: tapearchive.NewCrashPartition(base.Data,
        tapearchive.CrashOnWrite(tapearchive.DataPartitionName, 2,
            tapearchive.KindData, 13)), // 数据分区第 2 次写入只落前 13 字节后“掉电”
    Catalog: tapearchive.NewCrashPartition(base.Catalog,
        tapearchive.CrashOnFrame(tapearchive.CatalogPartitionName,
            tapearchive.KindTail, -1)), // 尾标整帧落带后才报告掉电（歧义窗口）
}
a, _ := tapearchive.Open(faulty)
_, err := a.AppendOrder(order)
errors.Is(err, tapearchive.ErrPowerLoss)          // true
a2, _ := tapearchive.Open(base)                   // 以真实介质重新挂载
```

也可自定义 `FaultDecider`，按分区名、写入序号、帧类型与完整帧字节决定
`Fault{Persist: 前缀字节数(-1=整帧), Crash: 是否返回掉电}`。

## 帧与恢复格式（实现约定）

每条物理记录为一帧：

```
+------------------+--------------------------+----------+
| header 16B       | body（BodyLen 字节）     | CRC32 4B |
| magic(4) ver(1)  | 类型化确定性二进制编码   | IEEE，   |
| kind(1) flags(2) | （字符串 u16 长度前缀、  | 覆盖     |
| totalLen(4)      |  u64/u32 小端、SHA-256） | 头+体    |
| bodyLen(4)       |                          |          |
+------------------+--------------------------+----------+
```

- 魔数：数据 `TDAT`、目录 `TCAT`、尾标 `TCOM`；`TotalLen = 16 + BodyLen + 4`。
- 数据体：`OrderID, Key, ContentLen(u64), SHA256(Content)[32], Content`。
- 目录体：`OrderID, Key, DataOffset(u64), DataFrameLen(u32), ContentLen(u64), Digest[32]`。
- 尾标体：`OrderID, Generation(u64), PrevTailHash[32], CatalogCount(u32), CatalogHash[32]`；
  `CatalogHash = SHA256(拼接本组各目录帧的完整帧字节)`，
  `TailHash = SHA256(尾标完整帧字节)`，供下一尾标链接。
- 扫描对每个分区产出首尾相接的 `Region` 列表：完整帧区间（带类型）或
  `KindUnknown` 的残缺/孤立区间；所有区间长度之和恒等于分区物理长度。

## 运行方法

要求 Go 1.20.x（开发与实测环境为 `go version go1.20.2 darwin/arm64`）。
模块仅依赖标准库，无需 `go mod download`、无需网络。

```bash
go test ./...                 # 题面要求的全量测试
go test ./... -count=1 -v     # 详细用例输出
go test -race ./... -count=1  # 竞态检测
go test -cover ./...          # 语句覆盖率
gofmt -l .                    # 应为空
```

运行单个交错场景：

```bash
go test -run 'TestCrashRetryInterleavingAcrossMounts' -v ./...
```

## 验证范围与实测证据（2026-12-07，本机实际执行）

所有测试输入均为程序内确定性合成数据（含零长内容、中文键、200KB/60KB/12KB
等大小对象）与 `t.TempDir()` 下的临时文件；测试只调用本库公开 API 与
故障注入工具，不访问网络、凭据或任何外部系统。

实际执行结果：

| 命令 | 结果 |
| --- | --- |
| `gofmt -l .` | 无输出（全部文件格式合规） |
| `go test ./... -count=1` | `ok tapearchive 0.299s` |
| `go test ./... -count=1 -v` | 14 个顶层测试全部 `PASS`，另有 10 个子用例全部 `PASS`，无 FAIL/SKIP |
| `go test -race ./... -count=1` | `ok tapearchive 0.766s`（竞态检测通过） |
| `go test -cover ./... -count=1` | `ok tapearchive 0.438s coverage: 80.1% of statements` |

测试与题面要求的对应关系（均含实际断言，非仅编译通过）：

- **正常场景**：`TestNormalGroupAppendReadAndEndpoints` —— 4 个对象（含空内容、
  中文键、200KB 合成内容）成组提交；逐对象按代次读取且内容/摘要一致；
  代次/键缺失返回对应哨兵；两代尾标哈希链接；无孤儿时逻辑末端等于物理末端。
- **重新挂载/继续追加**：`TestArchiveRemountMethod`、
  `TestFileTapeRemountAcrossMounts`（文件后端三次 `OpenFileTape`/`Open`，
  关闭并重开句柄后两代可读、跨挂载追加接链）。
- **幂等重试**：`TestIdempotentOrderRetry` —— 同单重复提交返回同一代次且
  分区长度不变；同 ID 不同内容/不同对象集返回 `ErrOrderIDConflict` 且零写入；
  重挂载后幂等索引从目录链重建仍然命中。
- **边界输入**：`TestInvalidOrdersRejectedWithoutWrites` 四个子用例
  （空 ID、无对象、空键、重复键）均返回 `ErrInvalidOrder` 且两个分区零字节。
- **掉电前缀矩阵**：`TestCrashPrefixMatrix` 六个子用例分别覆盖
  数据首帧 3 字节前缀、数据第二帧 13 字节（不足 16B 帧头）前缀、
  目录首条 `len-3` 尾截断、组尾标 `len-5` 尾截断、零前缀、
  尾标整帧落带但报告掉电的“歧义提交”（重挂载后承认并幂等重试）；
  每个崩溃用例都断言 `errors.Is(err, ErrPowerLoss)`、挂载后提交数/孤儿数/
  残缺区间长度，并验证重试从物理末端偏移写入且内容正确。
- **跨多次挂载的交错**：`TestCrashRetryInterleavingAcrossMounts` 完整演练
  “A 代次提交 → B 第 1 次数据阶段掉电 → 重挂载 → B 第 2 次目录阶段掉电
  → 重挂载 → B 第 3 次尾标阶段掉电 → 重挂载 → B 干净重试成代次 2 →
  再挂载 → 追加 C 成代次 3 → 第四次挂载”。关键断言包括：
  - 每次重挂载后只展示 A（最终 A、B、C 三代），链始终连续；
  - 精确记账：最终 9 条完整数据帧中 5 条为孤立、6 条完整目录条目中 2 条孤立、
    3 个残缺区间（1 个数据缺口 + 2 个目录缺口），所有 `Region` 首尾相接覆盖整分区；
  - 每个历史时刻的完整分区镜像前缀在最终带上逐字节相等（旧带位未被覆盖/消失），
    B#1 的 13 字节短前缀仍位于原偏移且内容不变；
  - B#4 首条数据/目录偏移恰好等于重试前的物理写入点；
  - `Endpoints()` 在中间挂载点明确出现 `PhysicalDataEnd > LogicalDataEnd`、
    `PhysicalCatalogEnd > LogicalTailEnd`，最终干净提交时逻辑尾端等于物理末端；
  - 最终对 ORD-B 的再次重试幂等返回代次 2 且字节数不变。
- **文件后端崩溃**：`TestFileTapeCrashPrefixAndRetry` —— 真实文件上注入
  20 字节数据前缀（经 `fsync` 落盘），用全新文件句柄重挂载识别缺口，
  重试偏移等于文件真实长度，第三次打开目录后代次仍可读。
- **格式与防御性**（包内测试）：编解码往返（空内容/中文/大内容）、
  帧封装→解析→体解码回归（曾据此发现并修复“帧封装漏拷贝 body”的缺陷）、
  扫描区间覆盖与断帧重同步、篡改数据帧（CRC 失败）后该提交被隐藏且
  `ChainBroken=true`、`RejectedTails` 指向原尾标偏移、超大 body 被拒绝。

如实说明的未覆盖/限制：

- 当前执行沙箱对独立的 `go vet ./...` 命令返回“需要批准”，故未取得其独立输出；
  `go test` 默认内置的高置信 vet 检查随全部测试通过，且 `gofmt -l` 无差异。
- 故障模拟是在 `Partition.Append` 接口层注入“前缀落带 + 返回掉电”，
  未模拟操作系统/硬件级断电；恢复逻辑只依赖帧格式与 append-only 语义，
  因而对真实同类前缀截断同样适用。
- 库采用单写者模型（`Archive` 内互斥，分区实现各自加锁），
  不包含多进程同时写同一虚拟带的分布式协调；这与题面“两侧只能分别写入”的
  本地虚拟带模型一致。
