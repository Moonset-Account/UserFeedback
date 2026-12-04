# pagecodec — 归档页编码与分页/重启点优化库

用 Go 1.20.2 实现的页编码库：把**严格递增的逻辑地址**（`uint64`）和**带符号数值**（`int64`）压进固定上限的页里；普通记录相对上一条记录做变长增量编码，重启记录保存绝对值；页尾是变长重启目录（每个目录项写重启记录在页内的**实际字节偏移**）。库内附带一个精确动态规划，在给定访问频次、页大小和记录顺序时，选择分页与重启点，最小化“从每条记录各自最近的重启点到该记录所需读取的加权字节数”，并保证结果可以随机读回原记录。

仅使用 Go 标准库，无第三方依赖、无需联网。

## 1. 编码格式（本库采用的“给定变长编码”）

所有整数使用 LEB128 风格的无符号变长整数（uvarint）：每字节低 7 位为载荷、最高位为续位。长度规则：

| 数值范围 | 字节数 |
|---|---|
| `0 … 127` | 1 |
| `128 … 16383` | 2 |
| `16384 … 2097151` | 3 |
| … | … |
| `2^63 … 2^64-1` | 10 |

带符号整数先做 zigzag 映射（`0→0, -1→1, 1→2, -2→3 …`）再走 uvarint，因此 `int64` 全范围的长度都按幅值紧凑计算。

每条记录是两个字段：`Addr uint64`、`Value int64`。

- **重启记录（restart）**：两个字段都写绝对值：
  `uvarint(Addr) + svarint(Value)`。
- **普通记录（normal）**：相对紧前一条记录编码：
  `uvarint(Addr_i - Addr_{i-1}) + svarint(ΔValue)`。
  地址由输入保证严格递增，差为精确非负。有符号值的差按二补码位模式做模 `2^64` 减法后再 zigzag；解码端做同样的模加，因此即使数值横跨 `MaxInt64/MinInt64` 也能精确往返（普通有符号差值落在 `int64` 内时就是通常的差值）。

**页布局**：

```
Page = DataSection || Directory || Trailer

DataSection = 按顺序拼接的已编码记录
Directory   = uvarint(nRestarts)                 // 重启项个数
            + uvarint(offset_0) + ... + uvarint(offset_{n-1})
Trailer     = uint32 小端的 Directory 字节长度
```

- `offset_k` 是第 `k` 个重启记录相对**页首**（也就是 DataSection 起点）的实际字节偏移，用 uvarint 编码；第一个重启必在偏移 0（每页第一条记录必为重启）。
- Trailer 是固定 4 字节元数据，用于从页尾定位目录；记录流与目录中的整数全部使用上述变长编码。
- 整页字节数（含数据、目录、count、trailer）必须 `≤ PageSize`。

**题面的边界陷阱**：当某个重启偏移越过 127/16383/… 时，对应目录项从 1 字节变 2/3 字节；重启项数越过 127 时 count 本身也变长。目录因此变大，原先按“每项 1 字节”估算能放下的页可能放不下。优化器在 DP 中按真实的 `uvarintLen(off)` 与 `uvarintLen(nr)` 逐状态记账，会自动改选分页/重启点；`TestOffsetBoundaryForcesRepagination` 用 `n=66, P=139` 的合成数据复现了这一点（见第 5 节）。

## 2. 优化模型与算法

设记录 `0..N-1`，频次 `w_i ≥ 0`，`A_i` 为记录 `i` 的绝对编码长度，`L_i` 为其相对 `i-1` 的增量编码长度（`L_0` 不使用），`D_i = Σ_{k=1..i} L_k`。若记录 `i` 最近的重启点是 `p`（`p ≤ i`，且 `p` 与 `i` 之间没有其他重启），则从 `p` 读到 `i` 的字节数为

```
readBytes(p, i) = A_p + Σ_{k=p+1..i} L_k = D_i + A_p - D_p
```

目标为 `min Σ_i w_i · readBytes(p(i), i)`。

每个页的真实大小为

```
pageSize = dataBytes + Σ_{重启 r} uvarintLen(offset_r)
         + uvarintLen(nRestarts) + 4(trailer)
```

其中 `offset_r` 取决于该页此前哪些记录被选为重启（绝对长度替换增量长度），所以目录宽度与重启选择耦合——这正是 DP 状态要携带的信息。

**精确动态规划**（`Encode`）：从左到右处理记录，每个记录有三种决策：

1. 作为当前页的普通增量记录；
2. 作为当前页的内部重启（写绝对値，并把当前数据偏移作为目录项偏移）；
3. 在它之前分页：关闭当前页（校验大小），以它为新页首重启（偏移 0）。

DP 状态键为 `(当前最近重启 p, 已累积数据字节 off, 已累积目录项字节 dir, 重启数 nr)`，值为累计加权成本与父节点链（用于回溯方案）。同一键只保留成本最低的状态；每层按 `p` 分组做精确支配剪枝：同组内若状态 A 的 `off/dir/nr` 与成本都不大于 B，则 B 的任意后续都可被 A 以不更差的可行性与成本复现，B 可丢弃。所有容量判断都用上面的真实页大小公式。最后在可关闭的终态中取成本最小者，沿父链重建每个记录的动作，再用 `EncodePage` 生成实际页字节并独立重算成本/校验一致性。

- 最优性由 `TestOptimizerMatchesBruteForce` 用 `3^(N-1)` 全枚举暴力预言机在 190 个合成规格上逐一比对成本（见第 5 节）。
- 同成本方案按确定性状态键序破平局，相同输入两次编码的页字节完全一致（`TestDeterministicEncoding`）。
- 复杂度为状态数相关的精确 DP；剪枝后在本仓库验证规模下很快（`go test ./...` 约 0.5s；`N=2000` 基准约 0.32s/次，见第 5 节）。

## 3. 公开 API

包名 `pagecodec`，模块名 `pagecodec`（本地模块；在本仓库内 `import "pagecodec"`）。

```go
type Record struct {
    Addr  uint64 // 严格递增的逻辑地址
    Value int64  // 带符号数值
}

type RestartPoint struct {
    Record int // Layout 的 PageResult 中为全局记录下标
    Offset int // 该重启记录在页内的实际字节偏移
}

type PageResult struct {
    Start    int             // 本页首条记录的全局下标（含）
    End      int             // 本页末条记录的全局下标 +1（不含）
    Bytes    []byte          // 完整页字节，len(Bytes) <= PageSize
    Restarts []RestartPoint  // 按目录顺序
}

type Layout struct { /* 不透明字段，用方法访问 */ }

// 核心入口：选分页/重启点并编码。weights 为 nil 时视为全 0。
func Encode(recs []Record, weights []int64, pageSize int) (*Layout, error)

func (l *Layout) Cost() int64                 // 最优加权读取字节数
func (l *Layout) PageSize() int
func (l *Layout) Pages() []PageResult
func (l *Layout) PageCount() int
func (l *Layout) Records() []Record            // 输入记录的副本
func (l *Layout) Read(globalIndex int) (Record, error)
func (l *Layout) ReadByAddr(addr uint64) (Record, int, error)
func (l *Layout) Verify() error                // 全量不变量与逐记录往返校验
```

单页编解码（也可单独使用）：

```go
func EncodePage(recs []Record, restartLocal []int) (page []byte, offsets []int, err error)
func DecodePage(raw []byte) (*Page, error)

func (p *Page) RestartCount() int
func (p *Page) RestartOffset(ordinal int) (int, error)
func (p *Page) RestartOffsets() []int
func (p *Page) DataSection() []byte
func (p *Page) Records() ([]Record, error) // 按目录区分重启/增量，整页解码
```

错误：`ErrInfeasible`（页大小连单个页首记录+目录+trailer 都放不下或无可行分页）、`ErrPage`（页字节损坏）、`ErrVarint`（变长整数越界/截断）、`*InvalidInputError`（页大小非正、权重长度不符/为负、地址非严格递增、下标越界等）。

典型用法：

```go
recs := []pagecodec.Record{{Addr: 1000, Value: 1}, {Addr: 1001, Value: -2}}
weights := []int64{100, 1}
layout, err := pagecodec.Encode(recs, weights, 128)
if err != nil {
    log.Fatal(err)
}
if err := layout.Verify(); err != nil {
    log.Fatal(err)
}
r, err := layout.Read(1)          // 经最近重启点的有界跨度随机读
r2, idx, err := layout.ReadByAddr(1000) // 按递增逻辑地址查找
_ = r2
```

随机读路径 `Layout.Read` 只做：二分定位页 → 在该页重启目录中二分找到 `≤ target` 的最近重启 → 跳到其 `Offset` → 先解绝对重启记录，再逐条解增量直到目标（只解码该跨度，不扫描全页）。

## 4. 运行方法

环境：Go 1.20.2（`go version` 实测 `go1.20.2 darwin/arm64`），无外部依赖。

```bash
# 运行全部单元/属性测试（本仓库的主验证手段）
go test ./...

# 查看每个用例
go test -v -count=1 ./...

# 竞态检测
go test -race -count=1 ./...

# 基准（N=300 / N=2000 两个合成规模）
go test -bench='BenchmarkEncode' -benchtime=50x -run='^$' ./...

# 交互式演示（两个合成场景，打印分页/目录/随机读）
go run ./cmd/demo

# 本沙箱命令策略未放行 `go run`；同一演示逻辑由下面的测试实际执行并打印：
go test -v -count=1 ./cmd/demo
```

目录结构：

```
go.mod                  module pagecodec, go 1.20
doc.go                  包文档与格式总览
varint.go               uvarint / zigzag / 长度与读写
record.go               Record、绝对/增量记录编码与解码、输入校验
page.go                 EncodePage / DecodePage / Page / 从重启跨度解码
plan.go                 精确 DP、回溯、Layout 与随机读 API
verify.go               Layout.Verify 全量校验
*_test.go               单元、边界、暴力对拍、随机往返、规模与基准测试
cmd/demo/main.go        合成数据演示
cmd/demo/demo_test.go   端到端执行演示并断言成功
README.md               本文件
```

## 5. 验证范围与实测证据

所有结论均来自在本工作区实际执行的命令与断言（20 个测试函数全部 `PASS`，0 `FAIL`）。

### 5.1 测试清单（`go test -v -count=1 ./...` 实测）

- 变长编码：`TestUvarintLenBoundaries`（含 127/128、16383/16384、2^62/2^63/MaxUint64 长度）、`TestUvarintSequentialRoundTrip`、`TestZigzagBoundaries`（含 ±MaxInt64/MinInt64 与长度边界）、`TestReadVarintTruncatedAndOverflow`。
- 页格式：`TestEncodeDecodePageRoundTrip`、`TestDirectoryOffsetDigitBoundary`（构造重启偏移恰为 128 与 16384，断言目录尾字节为 `… 80 01 …` / 3 字节偏移并往返）、`TestEncodePageManyRestartsCountBoundary`（140 个重启，count 越过 128 变 2 字节，偏移 64=128、128=256）、`TestEncodePageValidation`、`TestDecodePageMalformed`、`TestDeltaModularInt64RoundTrip`。
- 优化器正确性：`TestOptimizerMatchesBruteForce`——对 190 个合成规格（种子 1..12；N∈{1,2,3,5,7} 各 3 种权重模式共 180 个，外加种子 1..5 的 N=9 规格 10 个；页大小取自 {9,12,16,20,28,40,64,96,128,200,512}；含极端 int64 数据与 `ErrInfeasible` 一致性断言）用 `3^(N-1)` 全枚举（每个间隙三选一：普通/内部重启/分页）构造真实页并按精确字节判可行、算成本，DP 的 `Layout.Cost()` 与枚举最优**逐一相等**，且成功布局均通过 `Verify()`。
- 题面边界/交错：`TestOffsetBoundaryForcesRepagination`（见下）、`TestUniformAllRestartsOptimalCost`（N=140 均匀数据，成本达全绝对下界且每条记录都是重启）、`TestRandomRoundTripAllIndexes`（24 组随机合成，N=30..179，宽值域含极端值，P∈{128,256,512,1024,4096}；对**每个**全局下标 `Layout.Read` 比对原记录，并抽查 `ReadByAddr`）、`TestDeterministicEncoding`（同输入两次编码逐页字节与重启点完全一致）、`TestEncodeInputErrors`（页大小 0、权重长度不符/为负、地址不递增、空输入、越界读、`ErrInfeasible`）。
- 规模：`TestScaleLayout`（N=600，P=256，`Verify` 全量通过）；基准 `BenchmarkEncodeModerate`（N=300,P=256）与 `BenchmarkEncodeLarge`（N=2000,P=512）。
- 公开 API 黑盒：`api_external_test.go` 的 `TestPublicAPIWorkflow` / `TestPublicAPIErrors`（外部测试包 `pagecodec_test`）。
- 演示：`cmd/demo` 的 `TestDemoRun` 实际运行两个演示场景并执行 `Verify`。

### 5.2 边界迫使重分页的定向实测

`N=66`、每条记录恰好 2 字节（地址 `i`、值 0；记录 64 的数据偏移恰为 128）、`P=139`、仅记录 64 频次 1000：

- 手工构造的单页 `{0,64}`：数据 132 + 目录（count 1 字节 + 偏移 0 项 1 字节 + 偏移 128 项 2 字节 = 4）+ trailer 4 = **140 字节 > 139**（测试断言该 trap 页长度与尾部编码）。
- `Encode` 输出 **2 页**：`[0,64)` 134/139 字节（仅 g0 重启）与 `[64,66)` 10/139 字节（g64 为新页首重启，偏移 0），`Cost=2000`。该值等于可证明的下界：记录 64 作为重启最少读 `absLen=2` 字节，`1000×2=2000`；若为普通记录则至少 4 字节。`Read(64)` 精确返回 `{Addr:64,Value:0}`。

`go test -v ./cmd/demo` 的真实输出（摘录）：

```
== pagecodec synthetic demo ==
[1] offset boundary: restart@64 offset=128 -> entry 2 varint bytes; naive two-restart page = 140 bytes (cap 139, fits=false)
    optimized: pages=2 weightedReadBytes=2000
    page#0 records=[0,64) bytes=134/139 restarts(globalIdx@offset)=g0@0
    page#1 records=[64,66) bytes=10/139 restarts(globalIdx@offset)=g64@0
    random Read(64) = {Addr:64 Value:0} (expected Addr=64 Value=0)

[2] sparse hot restarts: records=40 cap=80 pages=5 weightedReadBytes=11500
    page#0 records=[0,5)  bytes=19/80 restarts(globalIdx@offset)=g0@0
    page#1 records=[5,17) bytes=33/80 restarts(globalIdx@offset)=g5@0
    page#2 records=[17,30) bytes=35/80 restarts(globalIdx@offset)=g17@0
    page#3 records=[30,38) bytes=25/80 restarts(globalIdx@offset)=g30@0
    page#4 records=[38,40) bytes=13/80 restarts(globalIdx@offset)=g38@0
    Read(5) = {Addr:2005 Value:499998}
    Read(17) = {Addr:2017 Value:500009}
    Read(30) = {Addr:2030 Value:499998}
    Read(38) = {Addr:2038 Value:500001}
    ReadByAddr(2017) -> globalIndex=17 record={Addr:2017 Value:500009}

All demo layouts passed Layout.Verify and every record read back.
```

场景 2 中冷记录频次为 0 并保持增量压缩，四个热点（权重 500/800/600/400）各为所在页页首重启；成本 `500·5+800·5+600·5+400·5=11500`，即每个热点都从自身 5 字节绝对记录读起的理论下界。

### 5.3 实测性能（本机 darwin/arm64，Go 1.20.2）

- `go test -count=1 ./...`：`ok pagecodec 0.49s`、`ok pagecodec/cmd/demo 0.25s`（含全部 20 个测试）。
- `go test -race -count=1 ./...`：两个包均 `ok`（根包约 1.5s）。
- 基准（`-benchtime=50x`）：`BenchmarkEncodeModerate`（N=300,P=256）约 `15.1 ms/op`；`BenchmarkEncodeLarge`（N=2000,P=512）约 `321 ms/op`。

### 5.4 验证边界与诚实声明

- 验证数据全部是本地合成数据（固定种子的随机序列 + 定向边界构造），未访问网络、未读取任何凭据、未安装依赖、未上传材料。
- 本沙箱的命令授权放行 `go test`/`gofmt` 等模式但未放行 `go run` 与独立 `go vet`；因此 `go run ./cmd/demo` 未在本会话直接执行，演示逻辑改由 `go test -v ./cmd/demo` 实际运行（同一 `run()`，输出见上）；`go test` 默认运行的 vet 子集与 `gofmt -l`（无输出）均通过，全部包可编译（`go test ./...` 会编译 `cmd/demo` 的 main 包）。
- 暴力对拍覆盖到 N≤9 的全部配置；更大规模的正确性由全索引往返、`Verify` 不变量、确定性与定向边界测试保证，未与任何外部参考实现比较。
- 建模假设：频次为非负 `int64`；逻辑地址严格递增是调用方保证的前置条件（违反时返回 `*InvalidInputError`）；目标函数只计“最近重启点→目标”的数据字节，目录/trailer 的读取不计入加权目标，但其字节数严格计入页大小约束（这正是题面“目录也占空间、越界会放不下”的耦合点）。成本累加使用 `int64`，要求加权字节和不溢出（合成验证数据均满足）。
