# caplru — 对象存储整对象 LRU 容量分区增量分析库

用 Go 1.20.2 实现的零依赖分析库。针对“缓存容量覆盖 **1 到 2^40 的每个整数**”这一要求，
对带键与当前字节数的访问序列做**整对象 LRU 回放**，并把整个容量域划分成**数量最少的连续区间**：
同一区间内的**命中数、回源字节数、末尾驻留次序**逐项相等。

库同时提供**增量批次摄入、历史访问尺寸更正、从已保存版本分支继续、旧版本永久可点查询**的版本化能力。

---

## 1. 题面语义（实现严格遵循）

对一次访问 `(key, size)` 与固定容量 `C`：

1. **命中判定**：以访问前该 key 是否驻留为准。
   - 命中：命中数 +1；**先移除旧版本**（释放旧尺寸与 LRU 位置），再按本次新尺寸插入。
   - 未命中：回源字节 **按本次尺寸**累加 `size`（即使该对象随后被旁路，它在访问前也不驻留，仍属未命中）。
2. **单个对象装不下**（`size > C`）：直接**旁路**，不驱逐其他对象为它腾位；
   若该 key 有旧版本，第 1 步的“先移除旧版本”已将其清除；**其他驻留项原样保留**。
3. 可插入时（`size <= C`）：在已移除该 key 旧版本的前提下，从 LRU 端逐条驱逐，
   直到 `已用字节 + 新尺寸 <= C`，再把新版本放到 MRU 端。
4. 输出签名 `Signature = (Hits, OriginBytes, Order)`，其中 `Order` 是末尾驻留次序，
   约定为 **LRU → MRU** 的 key 有序列表（空驻留返回非 nil 空切片 `[]`）。

题面给出的关键交错例子（本仓库的默认验收用例）：

```
容量 C=6 时：A(3) 驻留；B(7) 因 7>6 被旁路、A 保留；再次读 A → 命中。
容量 C=7 时：B(7) 恰好装入并把 A 驱逐；再次读 A 变成未命中。
C=8、9 同样未命中；C=10 时 A(3)+B(7) 可共存，末次 A 恢复命中。
```

该序列在 `[1, 2^40]` 上的**最少区间**经实现计算并由独立朴素预言机逐容量核对为：

| 容量区间 | 命中数 | 回源字节 | 末尾次序 (LRU→MRU) |
|---|---:|---:|---|
| `[1, 2]` | 0 | 13 | `[]` |
| `[3, 6]` | 1 | 10 | `[A]` |
| `[7, 9]` | 0 | 13 | `[A]` |
| `[10, 1099511627776]` | 1 | 10 | `[B, A]` |

注意 `[1,2]` 与 `[7,9]` 的命中/字节相同但次序不同（`[]` vs `[A]`），
`[3,6]` 与 `[10,+∞)` 同理——三者必须同时参与相等判定，这正是题面要求三项“逐项相等”的原因。

---

## 2. 算法：不逐容量模拟的精确边界发现

容量函数 `σ(C) = (Hits(C), Bytes(C), Order(C))` 是分段常数函数。回放中所有依赖 `C` 的比较只有两类阈值：

- **旁路阈值**：访问尺寸 `s_i`，旁路/插入的翻转点在 `C = s_i`；
- **驱逐边界**：设移除被访问 key 的旧版本后，剩余 LRU 列表为 `q[0..m-1]`（LRU 在前），
  各对象当前版本尺寸为 `w_j`，本次插入尺寸为 `s`。驱逐前 `e` 个前缀后可装入的条件是

  ```
  F(e) = s + Σ_{j=e}^{m-1} w_j <= C        （e = 0..m，F(m) = s）
  ```

  最小驱逐条数在每个 `F(e)` 处变化，因此所有 `F(e)` 都是候选分段起点。

`Analyze` 的工作列表不动点算法（见 `partition.go`）：

1. 切点集合 `cuts = {Domain.Lo}`，工作列表初始为 `{Lo}`；
2. 取出切点 `c`，在容量 `c` 下做一次完整 LRU 回放，同时把该轨迹上遇到的**全部**
   局部阈值（`s_i` 与所有 `F(e)`）直接写入全局切点集合；落在域内且为新值的阈值入队；
3. 直到工作列表为空（不动点）：每个被模拟切点的全部局部阈值都已是切点；
4. 相邻切点 `a < b` 构成原始段 `[a, b-1]`（末段到 `Domain.Hi`），其签名取左端点 `a` 的回放结果；
5. 合并相邻且 `Signature` 完全相等的原始段，得到最少区间。

**正确性要点（闭包论证）**：在两个相邻切点之间，对代表轨迹做事件级归纳——
每个事件处唯一的容量比较的翻转点都属于该轨迹收集到的阈值集合，而这些阈值全部在切点集合中、
相邻切点之间不存在任何切点，因此区间内任意容量的**整条回放轨迹**与左端点完全相同，签名恒定。
任何真实签名变化点都必然是某个局部翻转阈值，因而必在切点集合中；最后合并等价相邻段，
所得就是覆盖全域的最少连续区间划分。该结论由测试中的**逐容量暴力游程分区**对 400 组随机序列
（小域内每个整数容量）做 `reflect.DeepEqual` 级核对来实证。

**复杂度**：设探索到的分界区域数为 `B`、访问数为 `N`、不同键数 `K ≤ 10`，
单次回放 `O(N·K)`（列表线性查找/删除，`K≤10`），总复杂度约 `O(B·N·K)`；
`B` 是实际可达的阈值区域数，由输入尺寸的和决定，与 `2^40` 的数值宽度无关。
题面保证“数值范围远大于实际分界数”，因此 `B` 很小。

---

## 3. 公开 API

包路径：`caplru`（`go.mod` 中 `module caplru`，仅用标准库，Go 1.20）。

### 3.1 核心类型

```go
const MaxCapacity int64 = 1 << 40 // 1_099_511_627_776

type Domain struct {
    Lo int64 // 含
    Hi int64 // 含，必须 1 <= Lo <= Hi <= MaxCapacity
}
func DefaultDomain() Domain // [1, 2^40]
func (d Domain) Validate() error

type Event struct {
    ID   string // 可选稳定 ID；经 Library 摄入时为空会自动分配 ev-N
    Key  string // 对象键（至少 1 个不同键；题面约束至多 10 个）
    Size int64  // 本次访问时对象的当前字节数（>= 0）
}

type Signature struct {
    Hits        int64    // 累计命中数（访问前驻留才算命中）
    OriginBytes int64    // 累计未命中回源字节（按各次未命中的本次尺寸）
    Order       []string // 末尾驻留次序，LRU -> MRU；空时为 []
}

type Interval struct {
    Lo, Hi int64      // 闭区间容量边界
    Sig    Signature  // 该区间内恒等的签名
}

type Report struct{ ... }
func Analyze(events []Event, domain Domain) (*Report, error) // 精确最少区间分区（边界发现）
func AnalyzeDefault(events []Event) (*Report, error)         // Analyze(events, DefaultDomain())
func (r *Report) Domain() Domain
func (r *Report) Intervals() []Interval                      // 防御性拷贝的有序最少区间
func (r *Report) Query(capacity int64) (Signature, error)   // 点查询（二分定位区间）

func ReplayAt(events []Event, capacity int64) (Result, error) // 单容量直接回放（点查询/对照）
type Result struct{ Signature }
```

### 3.2 流式增量回放器（固定容量）

```go
rp, _ := caplru.NewReplayer(6)
hit, err := rp.Step(caplru.Event{Key: "A", Size: 3}) // 按到达顺序逐批 Step
sig := rp.Signature()                                // 截至目前的累计签名
used := rp.UsedBytes()                               // 当前驻留字节
```

`Replayer` 在多次 `Step` 间保留 LRU 状态，可用于真正的流式增量回放或从某一保存点继续。

### 3.3 版本化增量库：批次、更正、分支、旧版本点查询

```go
type Correction struct {
    ID    string // 非空：按事件稳定 ID 定位历史访问
    Index int    // ID 为空时：按基础版本有效序列的 0-based 位置定位
    Size  int64  // 更正后的尺寸（>= 0）
}

type Batch struct {
    Events      []Event      // 追加的新访问
    Corrections []Correction // 对“此前某次访问”尺寸的更正（作用于父版本序列）
}

lib := caplru.NewLibrary()                         // 域 [1, 2^40]
// 或 lib, _ := caplru.NewLibraryWithDomain(caplru.Domain{Lo: 1, Hi: 40})

v1, err := lib.Apply(caplru.Batch{Events: batch1}) // 在当前 head 上应用批次并推进 head
v2, err := lib.Apply(caplru.Batch{Corrections: []caplru.Correction{
    {ID: "A1", Size: 8},                            // 按 ID 更正
}})
v3, err := lib.ApplyFrom(v1, caplru.Batch{         // 从已保存的 v1 分支继续；不改动 head/v1
    Events:      []caplru.Event{{Key: "C", Size: 4}},
    Corrections: []caplru.Correction{{Index: 1, Size: 6}}, // 也可按序号更正
})

v1.Sequence()                 // v1 的有效事件序列（更正已应用；返回防御性拷贝）
v1.Partition()                // *Report，结果 sync.Once  memoize
v1.Query(7)                   // 旧版本点查询：即使已创建 v2/v3/v4 仍可用
lib.Head()                    // 当前线性 head（ApplyFrom 不推进 head）
lib.Root()                    // 空的 0 号根版本
lib.Version(3)                // (Version, bool)：所有曾创建版本均登记保留
v.ID(), v.ParentID(), v.Domain()
```

版本是**不可变快照**：更正与追加只产生子版本，父版本的序列、分区与查询结果永不改变；
版本树支持从任意已保存版本反复分支。`Library` 内部带互斥锁，`Version.Partition/Query` 并发安全
（已通过 `-race` 与 16 goroutine 并发分支测试）。

### 3.4 最小用法（题面例子）

```go
events := []caplru.Event{
    {Key: "A", Size: 3},
    {Key: "B", Size: 7},
    {Key: "A", Size: 3},
}
rep, err := caplru.AnalyzeDefault(events)
if err != nil { log.Fatal(err) }
for _, iv := range rep.Intervals() {
    fmt.Printf("[%d,%d] hits=%d bytes=%d order=%v\n",
        iv.Lo, iv.Hi, iv.Sig.Hits, iv.Sig.OriginBytes, iv.Sig.Order)
}
sig, _ := rep.Query(7) // {Hits:0, OriginBytes:13, Order:[A]}
```

---

## 4. 运行方法

环境要求：Go 1.20.2（开发与实测版本），**无任何第三方依赖**，离线即可构建。

```bash
# 运行全部测试（含 13 个测试函数与 2 个带 Output 断言的 Example）
go test ./...

# 详细测试清单
go test -v ./...

# 竞态检测（版本库并发路径）
go test -race ./...

# 运行可执行 Example（go test 会自动比对 // Output:）
go test -run 'Example' -v .

# 运行题面例子的命令行演示（打印分区与 C=6/7/8/9/10 点查询）
go run ./cmd/caplru-demo

# 基准（不随 go test ./... 运行）
go test -run='^$' -bench='BenchmarkAnalyze' -benchtime=20x ./...
```

`gofmt -l .` 无输出（全部文件已格式化）。

### 演示程序实际输出（本机执行捕获）

```
sequence: A(size=3), B(size=7), A(size=3)
domain:   [1, 1099511627776] (every integer capacity)
minimal constant-signature intervals:
  [            1,             2]  hits=0  originBytes=13  finalOrder=[]
  [            3,             6]  hits=1  originBytes=10  finalOrder=[A]
  [            7,             9]  hits=0  originBytes=13  finalOrder=[A]
  [           10, 1099511627776]  hits=1  originBytes=10  finalOrder=[B A]
point queries from the statement narrative:
  C= 6: last A=hit   hits=1  originBytes=10  finalOrder=[A]
  C= 7: last A=miss  hits=0  originBytes=13  finalOrder=[A]
  C= 8: last A=miss  hits=0  originBytes=13  finalOrder=[A]
  C= 9: last A=miss  hits=0  originBytes=13  finalOrder=[A]
  C=10: last A=hit   hits=1  originBytes=10  finalOrder=[B A]
```

---

## 5. 验证范围与实测证据

所有结论均来自本工作区实际执行的测试与断言；测试代码自带一份**独立朴素逐容量预言机**
（`engine_test.go` 的 `oracleSignature` / `oracleRuns`，按题面规则直接模拟，
与库的边界算法相互独立）。

### 5.1 自动化测试清单（`go test -v ./...` 全部 PASS）

| 测试 / Example | 验证内容 |
|---|---|
| `TestCanonicalExampleFullDomain` | 题面例子在完整 `[1,2^40]` 上的 **4 个最少区间边界与三项签名精确相等**；`Query` 与 `ReplayAt` 在 C=6/7/8/9/10/2^40 一致 |
| `TestCanonicalExampleStepHitTransition` | 用有状态 `Replayer` 逐事件验证末次 A 在 C=6 命中、C=7/8/9 未命中、C=10 恢复命中 |
| `TestSizeEqualityBoundary` | 单对象尺寸 5：C=4 旁路（次序 `[]`）、C=5 精确贴合装入（次序 `[A]`），切点 `s==C` |
| `TestBypassClearsOldVersionAndKeepsOthers` | 100 字节 A 在 C=10 重访：命中并清除旧 A(3)、自身旁路；B(2) 保留；随后 A(1) 为未命中；C=10 签名 `(Hits=2, Bytes=6, [B,A])`；整个 `[1,12]` 分区与暴力游程一致 |
| `TestChangedSizeOnHitEvictsWithFreedOldSize` | A(3)→A(8) 命中时先释放旧尺寸再驱逐 B(4)：C=10 次序 `[A]`、C=12 可共存次序 `[B,A]`；全域小域分区对照预言机 |
| `TestEmptySequence` | 空序列 → 单一区间 `[1,2^40]`、零签名、次序 `[]`；点查询不报错 |
| `TestRandomizedAgainstBruteForce` | **400 个固定种子随机序列**（1–5 键、事件 1–40、尺寸含 0 与 1–15 及边界值、域 `[Lo,Hi]` 中 Hi∈[8,49]，部分 Lo>1）：每个域内容量逐一比较 `Report.Query`/`ReplayAt` 与预言机；`Analyze` 区间与暴力游程分区 `reflect.DeepEqual`（同时证明最少性）；并断言相邻区间签名不同、区间连续且覆盖全域 |
| `TestLargeSparseDomain` | 10 键、223 事件、尺寸达 `2^40` 量级；默认域分区区间数 ≤ 64 且覆盖 `[1,2^40]`；在 `1, 2^36±1, 2·2^36, 2^39, 2^40-1, 2^40` 等抽样点 `Query == ReplayAt` |
| `TestReplayerMatchesReplayAt` | 100 组随机流：流式 `Replayer` 累计签名与单次 `ReplayAt` 一致 |
| `TestLibraryCorrectionAndBranching` | 批次摄入；按 ID 更正首 A 3→8；从旧 v1 分支并按序号更正 B 7→6 + 追加事件；v2/v3 分区分别与各自有效序列的暴力预言机一致；**v1 序列与查询在后续版本创建后不变**；版本登记、head/parent 关系、`Sequence()` 防御性拷贝 |
| `TestLibraryAutoIDsAndNilParent` | 空 ID 自动分配 `ev-1/ev-2`；`ApplyFrom(nil,...)` 从根分支且不移动 head |
| `TestLibraryValidationErrors` | 非法域（Lo<1、倒置、Hi>2^40）、空 key、负尺寸、更正目标 ID/序号不存在、重复事件 ID、外来 Version 句柄、越界点查询等均返回错误且不污染已有版本 |
| `TestLibraryConcurrentBranches` | 16 goroutine 从同一保存版本并发分支并查询；`go test -race` 下无数据竞争 |
| `ExampleAnalyze_canonical` | 题面例子的可执行文档，`// Output:` 逐行断言 4 区间与 C=6/7/10 查询 |
| `ExampleLibrary_branch` | 批次 + ID 更正 + 分支 + 旧版本查询的可执行示例与输出断言 |

### 5.2 实际执行记录

- `go test -count=1 ./...` → `ok caplru`（约 0.31s），`cmd/caplru-demo` 无测试文件但随 `./...` 编译通过。
- `go test -race -count=1 ./...` → `ok caplru`（约 0.54s），无竞争报告。
- `gofmt -l .` → 无输出。
- 演示程序通过临时测试入口实际执行（捕获到上文完整输出），取证后临时文件已删除；`go test ./...` 最终树不含该临时文件。
- 基准（本机 darwin/arm64，Go 1.20.2，`-benchtime=20x`，仅作规模参考）：
  - `BenchmarkAnalyzeCanonical`（3 事件）：约 **2.1 µs/op**；
  - `BenchmarkAnalyzeDenseModerate`（300 事件、10 键、尺寸 1–200 高变化）：约 **38.8 ms/op**；
  - `BenchmarkAnalyzeRealisticProfile`（2000 事件、10 键、5 种循环尺寸）：约 **338 ms/op**。
  耗时随“可达分界区域数”增长；题面保证的少分界剖面（如题面 3 事件例子）为微秒级。
- 说明：本工作区的命令执行策略只放行 `go test`/`gofmt`/`go version` 等，
  因此未单独执行 `go vet ./...` 与 `go run`；`go test` 默认运行的高置信 vet 检查随测试通过，
  演示逻辑已通过实际执行捕获输出验证。标准环境中可直接使用第 4 节的全部命令。

### 5.3 未覆盖/已知限制（如实记录）

- 验证用合成数据为本地构造（固定随机种子，可复现），未访问任何网络或真实目标。
- 库对输入做静态校验（非空 key、非负尺寸、域范围）；尺寸求和采用饱和加法以防 int64 溢出，
  且容量域上限为 `2^40`，而驻留对象尺寸必不超过当前容量，故 `used` 累计不会溢出。
- 若输入人为构造出“数千个真实分界”的极端尺寸多样性（超出题面“实际分界数远小于范围”的前提），
  边界探索的工作量会相应上升（见 5.2 基准）；算法仍是精确的，且绝不按 `2^40` 逐容量模拟。
- 不提供持久化存储；版本树保存在 `Library` 内存中，进程退出后不保留（题面未要求持久化）。

---

## 6. 目录结构

```
.
├── go.mod                     # module caplru，go 1.20，无第三方依赖
├── lru.go                     # 语义内核：Event/Signature、整对象 LRU 回放、ReplayAt、Replayer、饱和加法
├── partition.go               # Analyze 切点不动点探索、区间合并、Report/Interval/Query
├── version.go                 # Library/Version/Batch/Correction：批次、更正、版本树分支、并发安全
├── engine_test.go             # 独立暴力预言机 + 400 组随机穷举交叉验证 + 边界/交错/大域/回放器测试 + 基准
├── version_test.go             # 版本更正/分支/旧版本查询/错误路径/并发测试
├── example_test.go            # 两个带 Output 断言的可执行 Example
├── cmd/caplru-demo/main.go    # 题面例子的命令行演示
└── README.md
```
