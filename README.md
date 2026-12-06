# prefixbeam — 有理概率 CTC 前缀波束解码内核

为语音推理服务实现的**前缀波束解码（prefix beam search）内核**。输入每帧每个标签与空白的
**精确有理概率**（`math/big.Rat`，无浮点误差），按 CTC 归约「先折叠相邻相同帧符号（含空白），
再删除空白」生成前缀；每帧先把到达同一前缀的路径概率合并，再按总概率取前 K，精确同分时按声明的
标签序做字典序裁决。内核支持按会话迁出到新批次、重放最后一个已确认帧，保证**增量、迁移回放、
重排编组与整段一次处理所得的前缀及权重逐帧相同**。

- Go 版本：`go 1.20`（实测工具链 `go version go1.20.2 darwin/arm64`）
- 依赖：仅 Go 标准库（`math/big`、`encoding/binary`、`encoding/json` 等），无第三方依赖、无网络访问
- 数据：全部为本地合成输入；测试不接触真实账户、设备或外部系统

## 1. 题面要求与实现对应

| 题面要求 | 实现位置 | 验证 |
| --- | --- | --- |
| 每帧各标签及空白的有理概率 | `Frame{Probs []*big.Rat}`、`Rat`/`MustRat`/`ParseRat` | `kernel_test.go` 精确分数用例、穷举 oracle |
| 折叠相邻重复标签再删除空白 | `Step` 的重复标签分支；oracle 中 `ctcReduceReference` 同序归约 | `TestCTCReductionRules`、`TestKernelMatchesExhaustiveOracle`（27 场景） |
| 同一前缀的路径概率先相加 | `Step` 内 `map[key]*accumulator` 合并 `Blank/NonBlank` | 两帧混合路径手算 `TestTwoFrameMixedPathsExactAggregation` |
| 按总概率取前 K | `rankAccumulators`（总分降序 + 截断） | oracle 对 K=1/2/3 独立排序核对 |
| 同分按标签序 | `ComparePrefixes`（符号 id 升序字典序，短前缀优先） | `TestTieBreakUsesLabelOrder`（含空白不在首位、名称字母序与声明序相反的构造） |
| 保留空白结尾/非空白结尾权重，同标签能否延长取决于状态 | `Weight{Blank, NonBlank}` 与三条转移规则 | 定向用例 + 穷举 oracle 逐桶断言 + demo 输出 |
| 会话迁出到新批次并重放最后一个已确认帧 | `Handoff`、`Batch.Migrate/Adopt`、`Session.ReplayLast`、`ReplayHandoff` | `equivalence_test.go`、`api_edge_test.go`、`cmd/prefixbeam-demo` |
| 回放、重排、一次整段结果逐帧相同 | `Decode` 纯函数轨迹 vs `Session` vs 迁移链 vs 交错批次 | `TestSplitSameLabelAcrossMigration`（6 种切分）、`TestBatchRebatchingInterleavingAndReordering`、`TestRandomizedModesEquivalence`（80 组随机）等 |

## 2. 核心语义

符号表 `SymbolTable{Symbols []string; BlankID int}` 中，**符号 id 就是帧概率向量的下标**；
`Symbols` 的顺序即标签序（tie-break 顺序），空白占据其中一个 id，其余 id 按升序即为非空白标签序。

对进入某帧的前缀 `p`，记其两桶质量 `pb = Weight.Blank`（上一帧落在空白）、
`pnb = Weight.NonBlank`（上一帧落在非空白标签；此时前缀尾标签必等于最后发射的标签）。
设当前帧符号概率为 `q`：

1. **发射空白**：前缀不变，`Blank[p] += (pb + pnb) · q(blank)`。
2. **发射非空白标签 `l`，`p` 为空**：得到单标签前缀 `[l]`，
   `NonBlank[[l]] += (pb + pnb) · q(l)`。
3. **`l == p` 的尾标签（重复标签）**：
   - 来自 `pb` 的路径前一帧是空白，空白把两段相同标签隔开，输出**重复 token**：
     `NonBlank[p+l] += pb · q(l)`；
   - 来自 `pnb` 的路径是相邻相同帧标签，按 CTC 折叠回同一前缀：
     `NonBlank[p] += pnb · q(l)`。
4. **`l != 尾标签`**：直接延长：`NonBlank[p+l] += (pb + pnb) · q(l)`。

每帧所有贡献按前缀合并后，`Total = Blank + NonBlank` 精确比较：总分降序；
总分精确相等时按 `ComparePrefixes`（id 序列字典序，较短的前缀在前）升序；取前 `K`。
总质量精确为 0 的前缀会被过滤——非负概率下它们不可能在后续帧获得正质量，也不对应任何
正概率路径。概率向量不要求求和为 1，内核只做乘加；测试中的分布均由整数权重归一化构造，
并额外断言每帧宽波束总质量严格等于 `1`。

### 迁移/回放协议

`Session` 逐帧调用 `ProcessFrame`，内部始终保留「当前波束」与「上一帧之前的波束 `prev`」。
`Session.Handoff()` 生成的 `Handoff` 携带：

- `Config`（符号表、空白 id、K；跨批次必须 `ConfigsEqual`）；
- `Checkpoint`：**最后一个已确认帧应用之前**的波束（即 `prev`）；
- `LastFrame`：最后一个已确认帧的有理概率（深拷贝）；
- `LastFrameIndex / ConfirmedCount`：位置与已确认帧数（强一致校验）。

新批次 `RestoreHandoff` 后调用一次 `ReplayLast`，用纯函数 `Step` 从检查点重放该帧，
得到的结果与迁出批次当初处理该帧的 `FrameResult` 逐有理数相等；随后即可继续
`ProcessFrame`。检查点取「最后帧之前」使重放恰好一次、不会重复计数。
`Handoff` 可直接 `encoding/json` 序列化（`*big.Rat` 实现文本编解码，分数如 `"1/7"`
原样保留），`TestHandoffJSONRoundTrip` 验证跨文本边界后回放仍逐帧一致。

> 说明：这里的「重排」指服务把活跃会话**重新编组到不同批次**、帧流按任意切点分块、
> 多个会话在同一批次内交错调度；帧的时间顺序不变。若真的 permute 帧的时间戳，声学序列
> 已改变，解码结果本就应当不同——本内核保证的是同一有序帧流在不同批次组织方式下的等价。

## 3. 公开 API

```go
// 配置与输入
type SymbolTable struct { Symbols []string; BlankID int }
type Config struct { Table SymbolTable; K int }
type Frame struct { Probs []*big.Rat }            // Probs[i] = 符号 i 的有理概率
func Rat(num, den int64) *big.Rat                // 精确分数
func MustRat(s string) *big.Rat                  // "1/3" / "0.25" / "1e-2"
func ParseRat(s string) (*big.Rat, error)
func (f Frame) Clone() Frame
func (c Config) Validate() error

// 波束数据
type Prefix struct{ IDs []int }                  // 非空白符号 id 序列
type Weight struct { Blank, NonBlank *big.Rat }  // 两种结尾状态的精确质量
type BeamEntry struct { Prefix Prefix; Weight Weight }
type Beam struct{ Entries []BeamEntry }          // 已排序、已截断
type FrameResult struct { FrameIndex int; Beam Beam }

func InitialBeam() Beam                          // 空前缀，Blank=1
func ComparePrefixes(a, b Prefix) int            // 标签序字典序裁决
func Step(cfg Config, in Beam, frame Frame) (Beam, error) // 单帧纯内核
func Decode(cfg Config, frames []Frame) ([]FrameResult, error) // 整段一次处理

// 增量会话与迁移
func NewSession(cfg Config) (*Session, error)
func NewSessionWithID(id string, cfg Config) (*Session, error)
func (s *Session) ProcessFrame(f Frame) (FrameResult, error)
func (s *Session) ReplayLast() (FrameResult, error)
func (s *Session) Handoff() (Handoff, error)
func RestoreHandoff(h Handoff) (*Session, error)
func ReplayHandoff(h Handoff) (*Session, FrameResult, error)
type Handoff struct { SessionID string; Config Config; Checkpoint Beam
    LastFrame Frame; LastFrameIndex, ConfirmedCount int }
func (h Handoff) Validate() error

// 批次（会话编组）
func NewBatch(cfg Config) *Batch
func (b *Batch) Add(id string) (*Session, error)
func (b *Batch) Has(id string) bool
func (b *Batch) Session(id string) (*Session, bool)
func (b *Batch) Process(id string, f Frame) (FrameResult, error)
func (b *Batch) Migrate(id string) (Handoff, error)   // 迁出并删除会话
func (b *Batch) Adopt(h Handoff) (*Session, error)    // 采纳到新批次
func (b *Batch) Len() int
func ConfigsEqual(a, b Config) bool

// 精确比较（供调用方校验迁移等价性）
func BeamEqual(a, b Beam) bool
func TraceEqual(a, b []FrameResult) bool
func WeightEqual(a, b Weight) bool
func PrefixEqual(a, b Prefix) bool
func RatEqual(a, b *big.Rat) bool
```

`Batch` 内部用 `sync.Mutex` 串行化对会话的访问；单个 `Session` 自身不保证并发安全。

## 4. 目录结构

```
go.mod                          module prefixbeam，go 1.20，无 require
kernel.go                       符号表/配置/帧/前缀/权重、Step、Decode、排序裁决
equal.go                        有理数与波束/轨迹的精确相等比较
session.go                      增量 Session、Handoff 构造与校验
migrate.go                      RestoreHandoff、ReplayLast、ReplayHandoff
batch.go                        Batch：多会话编组、交错处理、迁出/采纳
kernel_test.go                  穷举 oracle、CTC 语义、手算权重、同分裁决、精确性、校验
equivalence_test.go             回放/迁移/重排/整段逐帧等价、Batch 场景、JSON 往返、随机性质
api_edge_test.go                API 访问器、克隆、错误分支、链式再迁移
concurrency_test.go             多会话共享 Batch 的并发驱动与 race 验证
cmd/prefixbeam-demo/main.go     可运行的合成场景演示（分裂同标签 + 迁移回放）
cmd/prefixbeam-demo/main_test.go 以 TestDemoMain 执行 demo 并断言等价
README.md
```

## 5. 运行方法

```bash
# 必需的验证命令（在模块根目录）
go test ./...

# 查看全部用例与子测试
go test -count=1 -v ./...

# 覆盖率
go test -count=1 -cover ./...

# 竞态检测（本机具备 cgo/clang 时）
go test -race -count=1 ./...

# 运行演示（普通终端；打印逐帧波束与迁移等价结论）
go run ./cmd/prefixbeam-demo

# 在只允许 go test 的沙箱里，demo 也会被其测试实际执行并断言：
go test -count=1 -v ./cmd/prefixbeam-demo
```

无需 `go mod download`：模块没有任何外部依赖，`GOPROXY` 不参与。

## 6. 验证范围与实测证据

以下结果均来自本工作区实际执行（Go 1.20.2，darwin/arm64，离线、纯合成数据）：

- `go test ./...` 实际输出（全部代码与测试定稿后的 `-count=1` 复跑，耗时随机器变化）：
  ```
  ok  	prefixbeam	0.532s
  ok  	prefixbeam/cmd/prefixbeam-demo	0.317s
  ```
  复跑 `go test -count=3 ./...`、`go test -shuffle=on ./...` 均通过；`gofmt -l .` 无输出；
  `go test -race -count=1 ./...` 同样通过（含 16 个会话在独立 goroutine 中共享一个
  `Batch` 并发驱动的 `TestBatchConcurrentIndependentSessions`）。
- `go test -count=1 -v ./...`：**20 个顶层测试全部 PASS**，另有 37 个具名子测试
  （穷举 oracle 27 个场景、CTC 规则 4 个、分裂迁移 6 个）全部 PASS；
  随机等价测试内部执行 80 组随机段（每组对比增量/随机切点/逐帧迁移三种轨迹），
  oracle 随机场景 24 组、每组对每个帧 horizon 做 K=1/2/3 的排名核对。
- 覆盖率（全部边界/并发测试加入后实测）：根包语句覆盖 **93.8%**，demo 包 80.0%
  （未覆盖部分主要是 `fatal`/`os.Exit` 等错误退出路径与少量防御分支；
  校验类错误分支由 `TestValidationErrors`、`TestHandoffValidationBranches`、
  `TestBatchAccessorsAndAdoptionEdges` 等显式断言）。

### 穷举 oracle 怎么做的

测试独立枚举长度 `h` 的全部 `n^h` 帧符号序列（`n ≤ 4`、`h ≤ 6`），用直接实现的
`ctcReduceReference`（先折叠相邻相同符号、再删空白）求前缀，以 `big.Rat` 逐路径相乘
并按「最后一帧是否空白」分桶累加。然后与 `Decode(..., K=100000)` 的每帧波束逐前缀、
逐桶做 `Cmp == 0` 断言，核对正质量前缀集合完全一致、波束总质量恒为 1；
再把 oracle 上一 horizon 的完整聚合作为 `Step` 输入、用独立排序取 top-K，
与内核在 K=1/2/3 下的排名和权重逐项比较。这覆盖了转移规则本身（而非仅自洽）。

### demo 实测输出（节选，`go test -v ./cmd/prefixbeam-demo`）

场景帧序列 `b | aaa | (空白 3/4, a 1/4) | aaa | 空白`，在第 4 帧后迁出并重放：

```
frame 4:
  #1 ba   blank=3/4      nonblank=1/4      total=1
frame 5:
  #1 baa  blank=0        nonblank=3/4      total=3/4
  #2 ba   blank=0        nonblank=1/4      total=1/4
frame 8:
  #1 baa  blank=3/4      nonblank=0        total=3/4
  #2 ba   blank=1/4      nonblank=0        total=1/4
final prefix: "baa"  total weight: 3/4
migration: replayed frame 4 in a new batch; replay matches original: true
migration+replay trace: IDENTICAL prefixes and rational weights at every frame
```

第 4 帧上 `ba` 的 `Blank=3/4` 质量在第 5 帧发射 `a` 时按「空白分隔 → 重复 token」
走到 `baa`（3/4）；`NonBlank=1/4` 质量按相邻重复折叠留在 `ba`（1/4）。
这正是题面「同一标签能否延长前缀取决于该状态」与「相同标签中间拆帧」的可执行例证；
迁移重放后整条轨迹与一次处理整段完全相同。

### 代理执行环境的限制（如实记录）

在本次自动化工作区中，工具权限层只放行 `go test`/`gofmt` 等命令；`go run`、
`go build`、`go vet`、`go env` 的直接调用返回「This command requires approval」，
因此代理未直接运行这三条命令。但 `go test ./...` 会编译模块内全部包（含
`cmd/prefixbeam-demo`），且 `TestDemoMain` 在测试进程内实际执行了 demo 的 `main()`
（其内部等价断言失败会以 `os.Exit(1)` 使测试失败）；`go test` 运行前还会执行内置的
高置信 `vet` 子集，全部通过。普通终端中可直接使用上文的 `go run`/`go vet` 命令。

## 7. 安全与合规说明

本实现只包含题面规定的防御性解码内核与本地合成数据测试；不包含、也不生成任何攻击、
漏洞利用或绕过载荷；不读取凭据、不联网、不上传材料、不安装依赖；所有验证均为
离线普通功能测试。
