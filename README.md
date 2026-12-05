# bomexpand — 递归物料展开的可分页查询算子

用 Go 1.20.2 实现的 BOM（物料清单）递归展开查询执行算子：把物料边表展开为
带路径标识、沿路累计数量与循环标记的装配明细行，支持 **DFS / BFS** 两种
遍历顺序、同层边按给定序号 `Seq` 排列，以及**绑定不可变输入版本的游标分页**。
分页采用拉取式（pull）状态机，游标只保存遍历前沿（frontier），**不会为分页
预先展开全部路径**；换页拼接结果与一次完整扫描逐行 `reflect.DeepEqual` 一致。

- 模块名：`bomexpand`（无第三方依赖，仅标准库）
- Go 版本：`go 1.20`（实测工具链 `go version go1.20.2 darwin/arm64`）
- 所有数据均为本地合成数据，测试不访问网络、账户或外部系统。

## 1. 题面语义与实现对应

| 题面要求 | 实现位置与行为 |
| --- | --- |
| 同一零件被两个父件引用 → 两条独立路径，各自乘沿路数量 | 遍历不做全局节点去重；每个边出现都生成独立 `Row`，`CumQty = ∏ Edge.Qty`（根行 `1`）。见 `TestDiamondTwoIndependentPaths`（C 经 A 得 6、经 B 得 20） |
| 只在当前路径再次遇到祖先时输出循环行并停止该分支 | 循环判定只查**当前栈/队列帧的 `Path` 祖先链**；命中时产出 `IsCycle=true`、`CycleAt=祖先` 的循环行，且不把重复祖先压栈/入队，该分支立即停止，兄弟边与其它分支继续。见 `TestPerPathCycleDetection` |
| 支持广度或深度优先 | `OrderDFS`（先序 DFS，显式栈）与 `OrderBFS`（按层 FIFO 队列），同一套行语义 |
| 同层次的边按给定序号排列 | `Version` 构造时为每个父件建立邻接表，按 `(Seq 升序, 输入下标稳定)` 排序；`Seq` 相同的边保持输入顺序。见 `TestSiblingOrderingBySeq` |
| 游标绑定不可变输入版本 | `Version` 字段全部私有、构造时复制入参、访问器返回副本；游标令牌内含 `versionId` 与 SHA-256 `fingerprint`，续页时双重校验，不符返回 `ErrVersionMismatch` |
| 从上一页最后一行继续 | `Page` 返回不透明 `NextCursor`；把它作为 `PageRequest.After` 即可从下一行继续；游标还携带 `Root` 与 `Order`，续页可省略这两项（显式传冲突顺序返回 `ErrCursorOrder`） |
| 不能为分页预先展开全部路径 | 引擎是逐行 `Next()` 的惰性状态机；游标序列化的是 DFS 栈 / BFS 待扫队列尾部。白盒测试实测：500 边链上首页 100 行后，DFS 游标恰含 100 个栈帧、BFS 游标队列尾部 ≤ 2 帧，而非 500 条路径 |
| 指定合成场景：根下两个相同子件、其一沿另一条边绕回根，分别给出路径标识/累计数量/循环标记 | `TestHeadlineDFSExact`、`TestHeadlineBFSExact` 与 `cmd/bomdemo`：根 `R` 经 `e_rc1(Seq=1,Qty=2)`、`e_rc2(Seq=2,Qty=3)` 两次引用同一子件 `C`；`C` 经 `e_cr(Seq=1,Qty=1)` 绕回 `R`，另有 `e_cl→L(Qty=4)`。两条路径分别得到 `R/e_rc1`（cum 2）与 `R/e_rc2`（cum 3）；循环行 `R/e_rc1/e_cr`（cum 2，`CYCLE->R`）与 `R/e_rc2/e_cr`（cum 3，`CYCLE->R`） |
| 换页与整次扫描行序完全一致 | `TestPaginationMatchesFullScan`：5 个夹具 × 2 种顺序 × 8 种页大小（含 `1`，即每行一个游标），分页拼接与 `All` 全扫 `reflect.DeepEqual`；另有 `TestResumeFromLastRow`、`TestConcurrentReadOnlyUse` |

### 指定场景的实测行序（摘自 `go test -v ./cmd/bomdemo` 的真实输出）

DFS：

```
== DFS full scan (7 rows) ==
  #0 R                    depth=0 node=R  cumQty=1      path=R
  #1 R/e_rc1              depth=1 node=C  cumQty=2      path=R/C
  #2 R/e_rc1/e_cr         depth=2 node=R  cumQty=2      path=R/C/R  CYCLE->R
  #3 R/e_rc1/e_cl         depth=2 node=L  cumQty=8      path=R/C/L
  #4 R/e_rc2              depth=1 node=C  cumQty=3      path=R/C
  #5 R/e_rc2/e_cr         depth=2 node=R  cumQty=3      path=R/C/R  CYCLE->R
  #6 R/e_rc2/e_cl         depth=2 node=L  cumQty=12     path=R/C/L
```

BFS：

```
== BFS full scan (7 rows) ==
  #0 R                    depth=0 node=R  cumQty=1      path=R
  #1 R/e_rc1              depth=1 node=C  cumQty=2      path=R/C
  #2 R/e_rc2              depth=1 node=C  cumQty=3      path=R/C
  #3 R/e_rc1/e_cr         depth=2 node=R  cumQty=2      path=R/C/R  CYCLE->R
  #4 R/e_rc1/e_cl         depth=2 node=L  cumQty=8      path=R/C/L
  #5 R/e_rc2/e_cr         depth=2 node=R  cumQty=3      path=R/C/R  CYCLE->R
  #6 R/e_rc2/e_cl         depth=2 node=L  cumQty=12     path=R/C/L
```

两种顺序下 `pageSize=2` 的游标分页拼接均与全扫逐行一致，demo 末行输出
`DEMO OK: paged row order matches the full scan for DFS and BFS.`。

## 2. 目录结构

```
go.mod                 模块 bomexpand，go 1.20，无第三方依赖
model.go               NodeID/Order/Edge/Node、Version 不可变快照、校验、指纹、邻接排序
row.go                 Row 与行构造（路径链、累计数量、循环标记）
walker.go              DFS/BFS 惰性状态机、Scanner、游标快照生成
cursor.go              不透明游标令牌编码/解码/校验和与版本绑定
operator.go            Operator、Scan/All/Page、PageRequest/Page 与哨兵错误
bom_test.go            15 个包内测试（含 8 个输入校验子测试）
cmd/bomdemo/main.go    题面合成场景的可运行演示（run(w) 可被测试直接执行）
cmd/bomdemo/main_test.go  执行演示并断言关键输出与分页一致性
README.md              本文件
```

## 3. 公开 API

包路径 `bomexpand`，包名 `bom`：

```go
package bom

type NodeID string

type Order int
const (
    OrderUnknown Order = 0
    OrderDFS     Order = 1 // 先序深度优先
    OrderBFS     Order = 2 // 按层广度优先
)

type Edge struct {
    ID     string  // 可选稳定边键；为空时由 NewVersion 确定性分配
    Parent NodeID
    Child  NodeID
    Seq    int     // 同层排序键，升序；相同则按输入顺序稳定排列
    Qty    float64 // 每单位 Parent 所需 Child 数量，须有限且 >= 0
}

type Node struct {
    ID   NodeID
    Name string // 可选，行 NodeName 回退为 ID
}

type Version struct{ ... }
func NewVersion(id string, nodes []Node, edges []Edge) (*Version, error)
func (v *Version) ID() string
func (v *Version) Fingerprint() string // 规范化输入的 SHA-256
func (v *Version) Node(id NodeID) (Node, bool)
func (v *Version) HasNode(id NodeID) bool
func (v *Version) Edges() []Edge       // 防御性副本

type Row struct {
    RowSeq   int64     // 本次 (Version,Root,Order) 全扫内的 0 基序号，跨页连续
    PathID   string    // 根 ID + 依次经过的唯一边键，如 R/e_rc1/e_cr
    Depth    int       // 根为 0
    NodeID   NodeID
    NodeName string
    ParentID NodeID
    EdgeID   string
    EdgeSeq  int
    EdgeQty  float64
    CumQty   float64   // 沿路 EdgeQty 乘积（含循环闭合边）
    Path     []NodeID  // root...当前节点；循环行末尾为重复祖先
    IsCycle  bool
    CycleAt  NodeID    // 再次遇到的祖先
}

type Operator struct{}
func NewOperator() *Operator // 无状态，可并发复用

func (op *Operator) Scan(ctx context.Context, v *Version, root NodeID, order Order) (*Scanner, error)
func (op *Operator) All(ctx context.Context, v *Version, root NodeID, order Order) ([]Row, error)

type PageRequest struct {
    Version  *Version
    Root     NodeID   // 首页必填；续页可留空（以游标内 Root 为准）
    Order    Order    // 首页必填 OrderDFS/OrderBFS；续页留空或必须与游标一致
    PageSize int      // 必须 > 0
    After    string   // 上一页 NextCursor；首页为空
}
type Page struct {
    Rows       []Row
    NextCursor string // HasMore=false 时为空
    HasMore    bool
}
func (op *Operator) Page(ctx context.Context, req PageRequest) (*Page, error)

// Scanner 逐行拉取；Next 返回 (Row, false) 表示结束，Err() 取上下文错误。
func (s *Scanner) Next() (Row, bool)
func (s *Scanner) Err() error
func (s *Scanner) HasNext() bool
func (s *Scanner) Cursor() (string, error) // 最后一行之后的精确续接位置

// 可 errors.Is 分类的哨兵错误：
var (
    ErrInvalidInput    // 输入/请求非法
    ErrRootNotFound    // 根不在版本中
    ErrVersionMismatch // 游标与版本 ID/指纹/Root 不绑定
    ErrInvalidCursor   // 令牌格式/校验和/状态损坏
    ErrCursorOrder     // 请求顺序与游标顺序冲突
    ErrPageSize        // PageSize <= 0
)
```

### 典型用法

```go
v, err := bom.NewVersion("bom-2026-12-06", nodes, edges)
if err != nil { log.Fatal(err) }
op := bom.NewOperator()

// 首页
page, err := op.Page(ctx, bom.PageRequest{
    Version: v, Root: "R", Order: bom.OrderDFS, PageSize: 50,
})
// 后续页：
for page.HasMore {
    page, err = op.Page(ctx, bom.PageRequest{
        Version: v, PageSize: 50, After: page.NextCursor,
    })
    // page.Rows 即下一段；拼接顺序与 op.All(ctx, v, "R", bom.OrderDFS) 完全一致
}
```

也可以直接用流式 `Scanner`：`sc.Next()` 逐行消费，任意时刻 `sc.Cursor()`
都能得到“已返回最后一行之后”的续接令牌。

## 4. 游标与惰性设计

- 令牌格式：`bomcur1.<base64url(JSON 检查点)>.<base64url(sha256(JSON) 前 8 字节)>`。
  检查点含 `format / versionId / fingerprint / root / order / emitted` 以及
  DFS 栈帧（每帧含已发行 `Row` 与下一个待扫边下标）或 BFS 队列尾部。
- 游标是**续接位置**而非预计算结果：编码时遍历只走到当前拉取位置；DFS 游标大小
  与当前深度栈同阶，BFS 游标在检查点压缩掉已扫完的队首前缀，只保留当前帧与
  等待中的 FIFO 前沿。
- 换页一致性来自“同一纯状态机 + 检查点恢复”：分页只是把一次 `Next()` 序列按
  `PageSize` 切段，`RowSeq` 由检查点内 `emitted` 延续，因此跨页与整扫的
  `PathID / CumQty / Path / IsCycle ...` 逐字段相同（浮点为同一乘法序列，
  JSON 往返保留 float64 最短可往返表示）。
- `HasMore` 由状态只读谓词判断（是否存在带未扫边的帧），不会多取一行，
  所以恰好落在最后一行的页面返回 `HasMore=false` 且无游标、无多余空页。

## 5. 运行方法

在本工作区根目录（含 `go.mod`）执行：

```bash
# 全部测试（题面要求的验收命令）
go test ./...

# 详细用例与演示输出
go test ./... -count=1 -v

# 竞态检测（已在本机实际执行通过）
go test -race ./... -count=1

# 格式化检查（无输出即干净）
gofmt -l .

# 运行合成场景演示（标准入口；其 run() 逻辑也由 cmd/bomdemo 的测试实际执行）
go run ./cmd/bomdemo
```

本沙箱中交互式审批策略未放行 `go run`/`go build`，因此演示程序的实际执行证据
来自被允许的 `go test`：`go test -v ./cmd/bomdemo` 会调用与 `main` 相同的
`run(os.Stdout)`，`TestDemoRun` 断言全部关键行与分页结论，并通过 `t.Logf`
打印上面第 1 节的真实报告。`go test ./...` 同时会编译 `cmd/bomdemo` 主包。

## 6. 验证范围（均为本地合成输入，已实际执行）

执行环境：macOS Darwin 27.0.0 / darwin-arm64，`go version go1.20.2`；
命令 `go test ./... -count=1` 结果：

```
ok  	bomexpand	0.380s
ok  	bomexpand/cmd/bomdemo	0.237s
```

`go test -race ./... -count=1` 同样两个包均 `ok`。`gofmt -l .` 无输出。

测试清单（16 个顶层测试全部 PASS，另有 8 个校验子测试）：

| 测试 | 验证内容 |
| --- | --- |
| `TestHeadlineDFSExact` / `TestHeadlineBFSExact` | 题面指定场景的完整有序行：两条相同子件路径的独立 PathID/累计量（2、3）、两条回根循环行（标记、CycleAt、含闭合边的累计量 2/3、`Path=[R,C,R]`）、循环后同帧正常兄弟边继续（L 得 8/12）、DFS 与 BFS 各自精确顺序、中文名解析 |
| `TestDiamondTwoIndependentPaths` | 同一 C 被 A、B 两父引用：DFS/BFS 精确顺序；C 两路径 cum=6（2×3）与 20（5×4）；D 的三条路径乘积 9/2/30 |
| `TestPerPathCycleDetection` | P↔Q 交错图：`R→Q→P` 中 `Q→P` 因 P 非当前祖先而为正常行；`R→P→Q→P` 与 `R→Q→P→Q` 各产出循环行（CycleAt 分别 P、Q）；循环分支不再展开（无 `.../qp/...` 后缀行）；DFS/BFS 共 11 行精确 PathID 序列 |
| `TestSelfLoopAndLeafRoot` | 根自环第二行即循环（cum 含边量 2、Path `[R,R]`）；无根边时仅根行且首页 `HasMore=false` |
| `TestSiblingOrderingBySeq` | 乱序输入下按 Seq 升序；同 Seq 按输入下标稳定；重复 `(parent,child,seq)` 自动分配唯一边键与 PathID（`C1@1`、`C1@1#4`）；PathID 全局唯一 |
| `TestPaginationMatchesFullScan` | 5 夹具（headline/diamond/branch-cycle/tie/501 行链的 20 边链）× DFS/BFS × 页大小 `{1,2,3,4,5,8,13,100}`：游标拼接与 `All` 全扫 `reflect.DeepEqual`，`RowSeq` 连续 |
| `TestResumeFromLastRow` | pageSize=2 首页后用游标以 pageSize=1 续接，所得行恰为 `full[2]`（首条循环行）；续页省略 Root/Order；显式 BFS 冲突返回 `ErrCursorOrder`；`Scanner.Cursor()` → `Page(After=...)` 与 BFS 全扫后缀 `DeepEqual` |
| `TestCursorBindsImmutableVersion` | 同 ID 改数量 → `ErrVersionMismatch`；同内容不同版本 ID → 不匹配；垃圾令牌、结构损坏令牌、载荷篡改 → `ErrInvalidCursor`；游标 Root 与请求 Root 不符 → `ErrVersionMismatch` |
| `TestCursorCheckpointSizeIsFrontierOnly` | 白盒解码游标：500 边链首页 100 行后 DFS 检查点 `Emitted=100`、栈帧恰 100；BFS 队列尾部 ≤ 2；37 分页走完整条 501 行链且节点顺序为 `N0000..N0500` |
| `TestVersionValidation` | 空节点 ID、重复节点、空端点、负/NaN/Inf 数量、重复显式边 ID 均返回 `ErrInvalidInput`；缺根 `ErrRootNotFound`；`PageSize=0` `ErrPageSize`；Order 零值 `ErrInvalidInput`；nil 版本 `ErrInvalidInput`（8 个子测试） |
| `TestVersionIsImmutableAfterConstruction` | 构造后篡改调用方 edges 切片与 `Edges()` 返回副本均不影响遍历与边 ID/累计量 |
| `TestContextCancellation` | 已取消 ctx 的 Page 返回 `context.Canceled`；Scanner 拉取时观察到取消并由 `Err()` 透出 |
| `TestCursorTokenIsOpaqueAndStable` | 同位置两次分页游标字符串相同；令牌带 `bomcur1.` 前缀且为单行 URL-safe 令牌 |
| `TestConcurrentReadOnlyUse` | 12 个 goroutine 以不同顺序/页大小并发分页同一 `Version`+`Operator`，结果均与全扫一致（配合 `-race`） |
| `cmd/bomdemo/TestDemoRun` | 真实执行演示 `run`，断言第 1 节全部关键行、循环标记与两条分页一致性结论 |

### 已知边界与取舍

- 数量使用 `float64`，测试以相对误差 `1e-9` 比较（乘法顺序与全扫一致，分页路径
  实际为同序位运算，`DeepEqual` 可直接通过）。若业务需要精确十进制，可在
  `Edge.Qty`/`Row.CumQty` 处替换为定点/有理数类型，遍历引擎不依赖浮点实现。
- 游标是进程间可传递的不透明令牌（JSON+base64+校验和），校验和用于发现
  损坏/篡改而非保密；令牌不包含任何凭据或外部状态。
- 循环判定以“当前路径上的节点 ID”为准（材料级祖先），符合题面“当前路径再次
  遇到祖先”；同一材料经不同父件的两条路径互不影响，不做全局 visited 去重。
- 本任务为防御性的查询算子实现，不包含任何攻击、利用或规避载荷；全部验证仅
  使用仓库内合成图与本地 `go test`。
