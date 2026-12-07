# idxscan — 可重入的索引跳跃扫描算子

纯 Go（go 1.20，无外部依赖）实现的三列复合索引扫描算子。索引按
`(C1, C2, C3, RowID)` 物理有序，查询只约束后两列 `C2/C3`，算子通过
**索引跳跃扫描（skip scan）** 利用不同首列前缀的定位边界，跳过不可能命中的
长区段，并支持可序列化游标分页重入。

## 数据模型与排序

- `Value`：可空整数列值，另含仅用于边界键的 `NegInf/PlusInf` 合成值。
  约定负无穷小于一切（含 NULL），正无穷大于一切（含 NULL）。
- `Key{C1, C2, C3, RowID}`：复合键。`SortSpecs` 为前三列各自独立指定
  升降序（`Asc/Desc`）与 NULL 位置（`NullsFirst/NullsLast`）；
  `RowID` 固定为最终的升序决胜键，因此物理序是严格全序。
- `Entry{Key}`：一个索引项。
- `Boundary{Key, Inclusive}`：定位边界，语义为物理序下的
  `key >= Boundary.Key`（闭）或 `key > Boundary.Key`（开）。

## 底层原语（三个数据移动操作 + 一个位置句柄）

`Store` 接口只暴露算子允许使用的操作，没有随机读、计数或回退：

| 原语 | 语义 |
| --- | --- |
| `Seek(Boundary)` | 定位到满足边界的第一个物理项 |
| `Read() (Entry, error)` | 读当前项，越尾返回 `ErrEOF` |
| `Next()` | 顺序前进一项 |
| `Position() Position` | 返回不透明、单调递增的物理位置句柄，只读不可移动 |

`Position` 不暴露任何数据、也不能移动游标，仅用于让算子断言某次 `Seek`
确实把游标向前推进了。`advanceTo` 据此提供与排序方向无关的终止性保证：
若按区间算出的边界未能前进（方向/NULL 的边角情形），就回退为对当前键的
闭区间 `Seek` 再 `Next`，精确前进一个物理项或到 EOF。

`MemStorage` 是内存实现：构造时按 `SortSpecs` 排序并拒绝完全重复键；
每次 `Seek/Read/Next` 都写入 `AccessLog`，并提供 `ReadCount()`，
使"跳过空档"的行为可在测试中逐项核查。

## 查询与范围归并

- `Range{Start, StartInclusive, End?, EndInclusive}`：一列上的逻辑范围，
  `End=nil` 表示无上界；开边界在归并时规整为闭整数区间。
- `Query{C2Ranges, C3Ranges}`：只约束 C2/C3。C2 至少一个非空范围；
  C3 可空。两列均允许提交多个**互相重叠**的范围，算子先做排序+合并
  （含相邻整数合并），因此重叠谓词不会产生重复行。
- NULL 不满足任何范围；NULL 的物理位置完全由该列的 `NullsFirst` 决定。

## 扫描算法（skip scan）

1. 全局 `Seek` 到索引物理起点，读取第一项确定首个 C1 前缀。
2. 对每个不同的 C1 前缀：
   1. 用 C2（及 C3，若约束）的物理下界构造边界，`Seek` 到该前缀内
      第一个可能命中的位置；
   2. 顺序读取并按合并后的区间判定；落在区间之间的项用区间边界再次
      `Seek` 跳过，而不是逐项 `Next`；
   3. 一旦越过该前缀的谓词窗口，构造 **C1 相等、其余列取物理极值的
      开区间边界**，直接 `Seek` 到下一个前缀——前缀尾部的长空档
      （含大量不可能命中的项）整体跳过。
3. 输出按物理索引序排列的 `RowID`。

## 分页与可重入游标

- `Scanner.NextPage(limit)` 返回至多 `limit` 个有序行号及 `Cursor`。
- `Cursor` 是普通 JSON 可序列化结构（`MarshalCursor/UnmarshalCursor`），
  记录排序规格、查询、当前前缀、已发射数以及**包含 RowID 的完整末键**。
- `Resume(store, cursor)` 在新的算子实例（甚至新进程，只要索引数据相同）
  上以末键做**全键开区间 Seek** 续扫：页边界停在并列键（C1/C2/C3 相同、
  RowID 不同）中间时，既不会重复也不会跳行。
- 已完成的游标可继续 `Resume`，后续页稳定返回空结果与 finished 状态。

## 公开 API 速览

```go
type Direction int                       // Asc, Desc
type SortSpec struct{ Dir Direction; NullsFirst bool }
type SortSpecs struct{ C1, C2, C3 SortSpec }
type Value struct{ Int int64; IsNull, IsNegInf, IsPlusInf bool }
func NullValue()/IntValue(int64)/NegInfValue()/PlusInfValue() Value
type Key struct{ C1, C2, C3 Value; RowID int64 }
type Entry struct{ Key Key }
type Boundary struct{ Key Key; Inclusive bool }

type Store interface {
    Seek(Boundary) error
    Read() (Entry, error)
    Next()
    Position() Position
}
type Position int64
var ErrEOF error
type MemStorage struct{ /* NewMemStorage(specs, entries) */ }
func (m *MemStorage) AccessLog() []AccessEvent
func (m *MemStorage) ReadCount() int
func (m *MemStorage) ResetAccess()
func (m *MemStorage) SnapshotEntries() []Entry
func (m *MemStorage) Position() Position

type Range struct { Start int64; StartInclusive bool; End *int64; EndInclusive bool }
type Query struct{ C2Ranges, C3Ranges []Range }

type Scanner struct{ /* NewScanner(store, specs, query) */ }
func (s *Scanner) NextPage(limit int) ([]int64, Cursor, error)
func (s *Scanner) Cursor() Cursor
func (s *Scanner) MarshalJSON() ([]byte, error)
func (s *Scanner) Emitted() int64
func (s *Scanner) Finished() bool
func Resume(store Store, c Cursor) (*Scanner, error)
func MarshalCursor(Cursor) ([]byte, error)
func UnmarshalCursor([]byte) (Cursor, error)
```

## 运行方法

```sh
go test ./...            # 全量测试
go test -v ./...         # 查看全部子测试（64 种排序组合等）
go test -run TestLongGap -v ./...
gofmt -l .               # 格式检查（应无输出）
```

## 验证范围（全部基于本地合成数据，离线运行）

测试文件：`storage_test.go`、`scan_test.go`、`gap_test.go`、
`boundary_test.go`、`helpers_test.go`。全量 `go test ./...` 共 594 个
测试/子测试通过，并通过 `go test -race` 与 `gofmt` 检查。

1. **物理序与三原语**（`storage_test.go`）：升序/降序、NULLS FIRST/LAST
   下的排序结果；闭/开区间 Seek、Next、ErrEOF；访问日志与读取计数；
   重复全键被拒绝。
2. **全排序组合正确性**（`scan_test.go`）：对前三列 2^6=64 种排序/NULL
   组合，扫描结果与独立的暴力基线（全量过滤后按同规格排序）逐行一致。
3. **重叠范围去重与开边界**（`boundary_test.go`）：相互重叠、相邻、
   开边界、无界上界、归一化后为空的范围，验证合并后无重复行、开边界
   按整数位移一位。
4. **并列键与分页重入**（`scan_test.go`）：同 C1/C2/C3 下多行仅 RowID
   不同，页大小 1/2/3/5/7/13/1000 且每页之间游标经过 JSON 序列化-
   反序列化-`Resume`，验证停在并列键中间续扫不重复、不跳行；
   `TestResumeAcrossFreshStorage` 进一步在每页用全新 Store 实例续扫，
   证明重入不依赖任何内存游标位置。
5. **长空档可核查**（`gap_test.go`）：合成 2020 项索引，其中一个 C1
   前缀含 2000 个不可能命中的连续空档项；断言：
   - 2000 个空档项中至多 1 个被 `Read`（用于判定越窗的首项），
     其余由边界 Seek 整体跳过（三原语模型下跳过决策本身需要先读到
     越窗首项，这是可核查到的最小读取量）；
   - 总物理读取数远小于索引规模（断言上限 200；在 go1.20.2/darwin-arm64
     实测 2020 项索引、15 命中时仅 21 次 Read、7 次 Seek）；
   - 访问日志中存在离开该前缀的开区间 Seek，且落点已属于下一个前缀；
   - 降序 + NULLS FIRST 规格下重复同样断言。
6. **物理极值与方向边角**（`boundary_test.go`）：在 64 种组合下扫描
   含 -100/5/100 与 NULL 的数据，钉死降序窗口尾部、NULLS FIRST/LAST
   极值、仅含 NULL C2 的前缀等曾经出错的路径（开发中据此修复了降序
   切点不前进、极值方向取反、RowID 决胜键导致前缀尾 Seek 自旋等缺陷）。
7. **边界与交错**：空索引、空结果查询、全部前缀均无命中时仍能正常
   结束、无上界范围、非法方向、缺少 C2 约束、非正页大小、finished
   游标续扫等场景的错误处理与稳定行为。

## 设计约束与说明

- 算子只通过 `Seek/Read/Next` 访问存储；跳过行为全部体现为访问日志中的
  Seek 事件，可审计。
- 游标只保存逻辑续扫信息，不保存存储内部位置；`Resume` 必须重新提供
  排序规格一致、数据相同的 `Store`。
- 范围合并采用整数域闭区间规整；谓词列值类型为 int64，NULL 永不命中。
- 本包仅为本地合成数据上的功能测试，不包含、也不生成任何攻击或绕过
  载荷。
