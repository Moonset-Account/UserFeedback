# skiplist —— 内存数据库的有序跳跃表索引（Go 1.20.2）

一个零第三方依赖的泛型有序跳跃表：键可重复，`(Key, RowID)` 构成全序（同键按行号升序打破并列）；每个节点的塔高由随行提供的**固定等级** `Row.Level` 决定，索引不做随机高度。除按键范围查询外，支持按全局秩拆分、边界相容时重新拼接、按秩取行、按行号回查秩、只读快照，以及指定塔层的行号序列与每条边的底层跨度。

- 语言/工具链：Go 1.20.2（`go version go1.20.2 darwin/arm64` 实测），仅使用标准库，`go.mod` 中 `go 1.20`。
- 模块名：`skiplist`（工作区即模块根目录，`import "skiplist"`）。
- 非并发安全；按题面要求未实现删除。

## 目录

| 文件 | 内容 |
| --- | --- |
| `go.mod` | 模块定义，无外部依赖 |
| `skiplist.go` | 泛型跳跃表：插入与跨度维护、按键/按秩查询、`SplitAt`、`Merge`、塔层遍历、错误定义 |
| `snapshot.go` | 不可变只读快照 `Snapshot`（实现同一个 `Reader` 接口） |
| `skiplist_test.go` | 外部包功能/边界/交错/失败/快照/泛型/随机差分测试 |
| `sharing_internal_test.go` | 白盒十万行 24 轮中部拆接与塔段指针共享核验 |
| `test-output.log` | 最终 `go test ./... -count=1 -v` 实测日志 |
| `test-output-dense-levels.log` | 另一轮“高密度固定塔层（等级 1..9 均匀）”十万行实测日志 |
| `race-output.log` | `go test -race ./...` 实测日志 |

## 语义约定

- **全序**：先比较 `Key`（由调用方传入 `Compare[K]`），键相等再比较 `RowID`（升序）。行号在列表内唯一。
- **固定塔高**：`Row.Level ∈ [1, MaxLevel]`，表示该节点占据第 `1..Level` 层塔（内部下标 `0..Level-1`）。默认 `MaxLevel=32`，可用 `WithMaxLevel` 调整。
- **底层跨度（Span）**：第 `L` 层一条边 `src -> dst` 的 `Span` 等于它在第 1 层（底层，包含全部行）上跨过的边数，即两端在底层序中的秩差。头哨兵秩为 0，第一行秩为 1；因此第 1 层每条边 `Span == 1`，头到首个第 `L` 层节点的跨度等于该节点的全局秩。
- **秩**：1-based。`GetByRank(1)` 取 `(Key, RowID)` 序的第一行；`RankOfRow` 返回当前列表中的秩（拆分后右半重新从 1 编号，由维护的跨度实时推导）。
- **拆分明细**：`SplitAt(r)` 中 `r` 是左半行数（左取秩 `1..r`，右取 `r+1..Len`），允许 `r=0` 或 `r=Len`（产生一个空侧）。切点可以落在一串等键中间，完全由 `(Key, RowID)` 序决定。
- **拼接相容**：`a.Merge(b)` 要求 `a` 的最后一个复合对 `<= b` 的第一个复合对，且两边没有重复 `RowID`、不是同一个列表。失败时在任何指针/映射修改之前完成校验，两边保持原样、可照常读取。成功后节点全部转入 `a`，`b` 被重置为空但仍可使用。

## 公开 API

```go
type Compare[K any] func(a, b K) int   // 负数/0/正数，strings.Compare 可直接用于 string

type Row[K any] struct {
    Key   K
    RowID int64     // 唯一行号，同键时的 tie-breaker
    Level int       // 固定塔高 1..MaxLevel
}

type TowerEdge struct {
    FromRowID int64 // 源行号；0 表示头哨兵
    ToRowID   int64 // 目标行号
    Span      int   // 该边覆盖的底层边数
}

type Reader[K any] interface {
    Len() int
    GetByRank(rank int) (Row[K], bool)
    RankOfRow(rowID int64) (int, bool)
    RowsByKey(key K) []Row[K]
    RangeKeys(lo, hi K) []Row[K]                 // 闭区间按键
    TowerEdges(level int) ([]TowerEdge, error)  // 指定塔层全部边及跨度
    TowerRowIDs(level int) ([]int64, error)     // 指定塔层经过的行号序列
    LevelRows(level int) ([]Row[K], error)      // 指定塔层经过的行
}

func New[K any](cmp Compare[K], opts ...Option[K]) *List[K]
func WithMaxLevel[K any](n int) Option[K]      // n >= 1，否则 New  panic

func (l *List[K]) Insert(r Row[K]) error        // ErrInvalidLevel / ErrDuplicateRow，失败不改表
func (l *List[K]) Len() int
func (l *List[K]) MaxLevel() int

// 以下读方法均满足 Reader[K]
func (l *List[K]) GetByRank(rank int) (Row[K], bool)
func (l *List[K]) RankOfRow(rowID int64) (int, bool)
func (l *List[K]) RowsByKey(key K) []Row[K]
func (l *List[K]) RangeKeys(lo, hi K) []Row[K]
func (l *List[K]) TowerEdges(level int) ([]TowerEdge, error)
func (l *List[K]) TowerRowIDs(level int) ([]int64, error)
func (l *List[K]) LevelRows(level int) ([]Row[K], error)

func (l *List[K]) SplitAt(rank int) (left, right *List[K], err error)
// 成功后接收者 l 被重置为空列表（仍可继续 Insert）；节点归左右两份所有。
func (l *List[K]) Merge(b *List[K]) error
// 错误：ErrSameList / ErrBoundary / ErrDuplicateRow（均可用 errors.Is 判定）

func (l *List[K]) Snapshot() *Snapshot[K]       // 不可变点-in-time 只读快照
// *Snapshot[K] 实现 Reader[K]，另有 func (s *Snapshot[K]) Rows() []Row[K]（防御性拷贝）
```

哨兵错误：`ErrInvalidLevel`、`ErrInvalidRank`、`ErrDuplicateRow`、`ErrBoundary`、`ErrSameList`。

## 用法示例

```go
package main

import (
    "errors"
    "fmt"
    "strings"

    "skiplist"
)

func main() {
    idx := skiplist.New[string](strings.Compare, skiplist.WithMaxLevel[string](20))

    // 键重复；行号打破并列；等级随行固定。
    _ = idx.Insert(skiplist.Row[string]{Key: "k00499", RowID: 50000, Level: 6})
    _ = idx.Insert(skiplist.Row[string]{Key: "k00499", RowID: 49999, Level: 5})

    row, ok := idx.GetByRank(1) // 秩 1 是 (k00499,49999)
    fmt.Println(row, ok)
    rank, _ := idx.RankOfRow(50000) // 2
    fmt.Println("rank of row 50000:", rank)

    for _, r := range idx.RowsByKey("k00499") { /* 按 RowID 升序 */ _ = r }
    for _, r := range idx.RangeKeys("k00000", "k00500") { _ = r }

    edges, _ := idx.TowerEdges(2) // 第 2 层经过的行号 + 每条边底层跨度
    for _, e := range edges {
        fmt.Printf("%d -> %d span=%d\n", e.FromRowID, e.ToRowID, e.Span)
    }

    snap := idx.Snapshot() // 之后的拆接不影响 snap

    left, right, err := idx.SplitAt(1) // 切点落在等键串中间也可以
    if err != nil { panic(err) }
    if err := left.Merge(right); err != nil {
        // 边界不相容（ErrBoundary）或行号冲突（ErrDuplicateRow）：
        // left、right 均未被修改，查询照常。
        if errors.Is(err, skiplist.ErrBoundary) {
            _ = left.Len(); _ = right.Len()
        }
    }
    _, _ = snap.GetByRank(1)
}
```

## 运行方法

```bash
# 必需的复核命令（本工作区实测通过，约 2.6s）
go test ./...

# 查看每个测试与十万行核验的日志证据
go test ./... -count=1 -v

# 只跑十万行中部反复拆接 + 塔段共享核验（实测约 2.2s）
go test -run TestHundredKRepeatedSplitMergeSharedSegments -count=1 -v

# 补充：竞态检测器（实测 ok，约 10.7s，无 DATA RACE）
go test -race ./... -count=1
# 格式检查（实测无输出即全部合规）
gofmt -l .
```

无需联网、无需 `go get` 任何依赖；若默认缓存目录不可写，可 `GOCACHE=$PWD/.gocache go test ./...`（`.gocache/` 已在 `.gitignore`）。

## 验证范围与实测结果

所有验证均使用本地确定性合成数据（固定随机种子的洗牌/随机序列），断言来自实际执行；日志见仓库根目录 `*.log`。

1. **手算塔层跨度（`TestHandExampleTowerSpans`）**：4 行、重复键 `a`、固定高度 1/3/1/2、逆序插入；逐层出精确断言：第 1 层四条边跨度全为 1；第 2 层 `0→2 span=2`、`2→4 span=2`；第 3 层 `0→2 span=2`；第 4 层为空。覆盖按键范围（含闭区间、逆区间）、非法层/等级、重复行号插入失败且表不变。
2. **拆分秩表与等键交错（`TestSplitAtTableBoundariesAndEqualRuns`）**：20 行（每 4 行一个等键组）、逆序插入；对 `r ∈ {0,1,3,4,5,7,8,10,19,20}` 共 10 个切点（含空侧、组边界、等键串内部 `r=3/7`）分别核验左右两半的底层顺序、全部 8 层边/行序列与参考模型 `reflect.DeepEqual`，并逐秩核对 `GetByRank`/`RankOfRow`；拆分后接收者重置为空且可继续插入；非法秩 `-1/21/100` 返回 `ErrInvalidRank` 且原表完整可读。
3. **长等键串中切分（`TestSplitLandsInsideLongEqualKeyRun`）**：8 行同键 `same` 被 `a-before`/`z-after` 夹在中间，`r=4` 落在等键串内；断言左半含同键行 2/3/4、右半含 5..9，结构与秩全对；随后 `left.Merge(right)` 完整恢复。
4. **拼接相容/失败与失败后可读性（`TestMergeCompatibleFailureAndReadability`）**：独立但边界相容的两表拼接成功并恢复全序；`zebra` 表与 `alpha` 表边界反转时返回 `ErrBoundary`，两侧长度、秩查询、行号回查、塔边快照均不变，且失败后仍可 `SplitAt`/`Insert`；跨表重复行号返回 `ErrDuplicateRow` 且双方不变；自合并返回 `ErrSameList`；空接收者 `Merge(非空)` 整体收养成功。
5. **只读快照隔离（`TestSnapshotUnaffectedBySplitMergeAndMutations`）**：12 行数据集先取快照；随后在等键组内部拆分、向两半分别插入新行制造内容分叉、刻意造成不相容合并失败；断言快照仍为原 12 行、全部秩/按键查询与第 3 层边序列不变、查不到后插入的行；`Snapshot.Rows()` 的返回切片被改写不影响快照；拆分后新快照能看到新状态；空快照行为正确。
6. **泛型与随机差分（`TestIntKeysGenericSplitMerge`、`TestRandomizedSplitMergeDifferential`）**：`int` 键（含重复）走通拆分/拼接；300 行小键字母表（大量等键）+ 随机固定等级 + 种子洗牌插入，构建后全量结构/秩核对，再做 12 轮随机内点拆接，每轮两半与合并结果都与排序参考逐塔层比对，末尾快照再核对。
7. **十万行中部反复拆接与塔段共享（`TestHundredKRepeatedSplitMergeSharedSegments`，白盒）**：
   - 100,000 行；键 `k%05d = i/100` 形成 100 行的等键组，程序化定位包含全局秩 50000 的组 `k00499`（秩 49901..50000）；8 个切点（49901/49925/49950/49960/49975/49980/49999/50000，均在该等键串内或其边界）循环 **24 轮**拆→接。
   - 初始与终态对 10 万行逐秩 `GetByRank` 与 `RankOfRow` 全量断言；每轮做底层稠密顺序 + 共享第 2 层精确边核验，周期轮次与终态对全部 20 个配置层做完整参考比对。
   - 拆接前用白盒记录第 2 层每条边的**确切节点指针与跨度**及节点→秩映射；24 轮后重新采集并只选取远离切带的段：前缀（目的秩 ≤ 48900）**24,449** 条边、后缀（源秩 ≥ 51000）**24,500** 条边，逐条断言 `src/dst` 指针同一、跨度相同；秩 12345 的锚点节点指针不变。这直接证明未涉及的塔段在反复拆接中被共享复用而非重建。
   - 拆接前取得的 10 万行快照在全部循环后行数、`Rows()`、第 2 层边序列、指定秩/行号回查均与原始模型一致。
   - 最终实测（最终源码、`test-output.log`）：`--- PASS: TestHundredKRepeatedSplitMergeSharedSegments (2.23s)`，8 个顶层测试全部 PASS，全包 `ok skiplist 2.606s`；`go test -race ./... -count=1` 全包 `ok skiplist 10.694s`（见 `race-output.log`，无 DATA RACE 报告）。
   - 另保留一轮改用均匀密塔等级 `1+(i%9)`（最高仅 9 层、顶层链每 9 行一个节点）的实测日志 `test-output-dense-levels.log`：该轮同样全部断言通过（大测试 37.78s；第 4 层前缀 32,597 / 后缀 32,667 条边指针一致）。耗时主要来自测试自身对 40 万次秩查询的全量逐行核验在密塔分布下的顶层遍历成本，而非拆接/拼接本身；两种等级分布下正确性与共享结论均有断言证据。

## 实现要点

- 插入用标准的逐层下降 + `update/prePos` 记账，按旧边跨度推导新边与被截边的新跨度；高于新节点高度的层仅把穿越边跨度加一。
- `SplitAt` 先在每层记录切点两侧的 `P_i -> Q_i` 穿越边及其位置，再一次性接线：左新头复用左侧首边、切断左尾穿越边；右新头的边跨度为 `rank(Q_i)-r`；最后沿两条底层链重建 `RowID -> node` 索引并重置接收者。
- `Merge` 先做全部非变异校验（边界、跨表行号、自合并），再为每层计算接合边跨度 `a.Len()+posB-posA` 并统一接线、合并映射、重置 `b`；因此失败路径严格原子。
- 拆接只改动每层 O(1) 条边界边与两个新头，其余节点与边原物复用——这正是第 7 项指针同一性测试所核对的“塔段共享”。
- 快照在创建时沿底层链复制 `Row` 值并建立行号→秩映射，塔层边直接由捕获的有序行按固定等级重算，与可变结构完全解耦。
