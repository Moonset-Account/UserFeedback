# rangesketch — 整数区间列的小域精确统计

数据库准备支持「由整数区间组成的列」。合并多个数据片时，需要估计查询范围与已存行区间的
**相交 / 包含它 / 被它包含** 三种选择率，并且把 *未知*（NULL）与 *确定* 的计数分开。
本包是一个精确、可合并、可撤销的内存统计构件。

## 语义

- **逻辑域** 是整数 `[0, domain]`，`domain` 已知且有上限（`MaxDomain = 1024`）。
- 每个非 NULL 输入行先 **规范化** 为半开整数区间 `[lo, hi)`：
  - 低端闭 `[v` → `lo = v`；低端开 `(v` → `lo = v+1`；无界下界 → `lo = 0`。
  - 高端闭 `v]` → `hi = v+1`；高端开 `v)` → `hi = v`；无界上界 → `hi = domain`。
  - 两端都裁剪到 `[0, domain]`。若 `lo >= hi`，该行是 **已知空区间**。
  - `[v, v]` 单点规范化为 `[v, v+1)`；`(v, v)` 已知为空。
- **NULL 行** 单独计数：对任意查询，三种关系都记入 *未知*。
- **空区间行** 单独计数：对任意查询，三种关系都 **不** 计入（确定不相交、不包含、
  也不被包含）。
- 相同左右端边际分布但端点配对不同的两份数据 **不会被合并成一个边际直方图**：实现保存
  精确的 `(lo, hi)` 联合直方图，因此相关性被保留（见 `TestMarginalPairing`）。

## 公开 API

```go
func NewSketch(domain int) (*Sketch, error)   // domain ∈ [1, MaxDomain]
func (s *Sketch) Domain() int
func (s *Sketch) Normalize(row Row) Normalized

func (s *Sketch) Add(row Row)                              // 按规范化语义计数
func (s *Sketch) AddNull()                                 // 一条未知行
func (s *Sketch) AddEmpty()                                // 一条已知空区间
func (s *Sketch) AddInterval(lo, hi int) error             // 已规范化 [lo,hi)
func (s *Sketch) Counts() Counts                           // Null / Empty / Intervals
func (s *Sketch) PairCount(lo, hi int) (int64, error)      // 精确 (lo,hi) 桶

func (s *Sketch) Merge(other *Sketch) error                // 汇总分片
func (s *Sketch) Retract(other *Sketch) error              // 撤回先前加入的分片

func (s *Sketch) Query(row Row) (QueryResult, error)
func (s *Sketch) QueryInterval(lo, hi int) (QueryResult, error)
```

输入行的构造辅助：

```go
NullRow(), EmptyRow(), PointRow(v), ClosedInterval(lo, hi), OpenInterval(lo, hi),
ClosedOpenInterval(lo, hi), OpenClosedInterval(lo, hi), AtLeast(lo), AtMost(hi)
```

`QueryResult` 有三个 `RelationCount{Known, Unknown}`：

| 字段 | 含义 |
| --- | --- |
| `Intersects` | 与查询范围相交的行 |
| `Containing` | 包含查询范围的行 |
| `Contained`  | 被查询范围包含的行 |

查询范围与输入行用同一套规范化规则；NULL 或空查询返回 `ErrNullQuery` /
`ErrEmptyQuery`。

### 错误

- `ErrDomainSize`：`domain` 越界。
- `ErrDomainMismatch`：`Merge`/`Retract` 两侧 domain 不同。
- `ErrNilSketch`：传入 `nil`。
- `ErrOutOfDomain`：区间为空或超出 `[0, domain]`。
- `ErrNullQuery` / `ErrEmptyQuery`：查询本身无意义。
- `ErrUnderflow`：撤回会使任一计数为负。**先检查后变更**，失败时目标 sketch
  保持原状（逐桶检查，而不只是总量相等）。

## 复杂度与存储

- 存储：`8*(domain+1)^2` 字节的稠密联合直方图（`domain=1024` 时约 8 MiB）。
- `Add`：O(1)。`Query`：O(1)，首次查询时构建一次二维前缀和（`(domain+2)^2`）。
- `Merge` / `Retract`：O((domain+1)^2)，并作废前缀和缓存。
- 计数是精确整数，不做任何近似或概率估计。

## 运行

```sh
go test ./...
```

工具链：Go 1.20.2（`go.mod` 声明 `go 1.20`）。无第三方依赖。

## 验证范围（本地合成数据）

`rangesketch_test.go` 覆盖：

- `TestNewSketchDomainBounds`：域大小的合法/非法边界。
- `TestNormalizeTable`：空值、显式空、单点、开闭端、无界、裁剪、逆序/零宽等规范化。
- `TestAddAndQuerySimple`：三类关系与未知/确定计数、空区间不计入。
- `TestMarginalPairing`：相同左右边际、不同配对 → 不同查询答案（相关性保留）。
- `TestQueryErrors` / `TestAddIntervalValidation`：查询与区间参数校验。
- `TestMergeAndRetract`：分片汇总、撤回、重复撤回被拒且状态不变。
- `TestRetractRejectsNegativeEvenWhenTotalsAgree`：总量相等但单桶会变负时仍拒绝。
- `TestMergeDomainMismatch` / `TestRetractEmptyShardNoop`：域不匹配与空分片撤回。
- `TestPrefixCacheInvalidated`：缓存在 `Merge`/`Retract` 后正确重建。
- `TestRandomizedAgainstBruteForce`：200 轮随机行 × 全查询范围对拍朴素实现。
- `TestRandomizedMergeRetract`：100 轮随机多分片，汇总后撤回最后一片并与重算结果对拍。

全部测试只使用本地合成数据与纯离线断言；没有访问账户、设备或外部系统。
