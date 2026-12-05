# forensic-excerpt —— 录音借位帧的取证摘录模块（Go 1.20.2）

法务调取录音中获准披露的样本区间时，录音机的位排布存在一个“向前借位”
特征：某一帧（帧 `i`，`i≥1`）逻辑编码最前面的 `B` 个载荷位没有放在
本帧载荷区，而是被寄存到**前一帧 `i-1` 的空余区起始处**；帧 `i` 其余
后缀紧凑打包在自身载荷区。本模块输入顺序帧采样数、每样本载荷位数、
向前借用位数、逻辑数据长度与获准样本区间（以及各帧 seize 到的原始
字节），输出：

- 获准区间**依赖的全部原始位段**，每段带**逐段来源**（帧下标、区域、
  帧内位/字节坐标、逻辑位坐标、触及样本区间）；
- 段与无关位**共享同一字节时自动清零无关位并给出逐字节掩码**
  （`Mask` / `MaskHex` / `MaskNote`），满足
  `seg.Bytes[j] == original[ByteStart+j] & Mask[j]` 的逐位复核等式；
- 把**仅供内部复核的前件依赖**（宿主帧不在批准样本跨度内，
  `Classification="internal-only"`）与**可直接外发的摘录**
  （重组逻辑位 `Extraction.Excerpt` + `DisclosurePackage` 中仅含
  `exportable` 掩码段）严格分离；
- 前件帧**丢失或截断**时，在 `Extraction.Missing` 中精确标注缺失宿主帧、
  受影响逻辑帧、缺失位区间与波及样本，并令 `Complete=false`；
- `Verify` / `VerifyAgainstLogical` 从原件独立重算掩码并重组位串，
  可对结果做**逐位复核**，并能发现原件篡改。

本模块仅使用 Go 标准库，无第三方依赖，不联网、不读取凭据、不接触真实
设备或外部系统；所有验证均基于仓库内 `*_test.go` 的本地合成数据。

---

## 1. 位布局契约（实现与测试共同遵循的规范化解释）

题面没有给出字节级 packing 细节，本模块采用如下确定、可逐位复核的
布局（测试中的独立编码器按同一契约但独立逐位实现，作为交叉验证）：

1. 帧按输入顺序编号 `0..n-1`。帧 `i` 含 `S_i = Frames[i].Samples`
   个顺序样本；全局样本时间轴上帧 `i` 的起始样本为
   `A_i = Σ_{k<i} S_k`。
2. 每个样本占 `P = PayloadBits` 个逻辑位，MSB 优先打包。全局样本 `s`
   对应逻辑位区间 `[s·P, (s+1)·P)`；帧 `i` 的逻辑段为
   `O_i = A_i·P` 起、长度 `Q_i = S_i·P`。
3. 帧镜像 `Frames[i].Data` 的位编号为帧内绝对位 `0..8·len(Data)-1`，
   同样 MSB 优先：帧位 `p` 在字节 `p/8`，字节内掩码位为
   `1 << (7 - p%8)`。帧 `i` 的载荷区从位 `0` 开始、长 `Q_i`；
   其后到镜像末尾为空余区。
4. 借位规则（`B = BorrowBits`）：对每个 `i≥1`，帧 `i` 逻辑段的
   前 `min(B, Q_i)` 位映射到帧 `i-1` 空余区的位
   `[Q_{i-1}, Q_{i-1}+min(B,Q_i))`；帧 `i` 逻辑段剩余后缀
   （`within ∈ [B, Q_i)`）映射到帧 `i` 载荷区位 `[within-B, Q_i-B)`。
   帧 `0` 无前件，恒等映射（`within → 帧0位 within`）。`B=0` 时
   全部恒等映射。
5. 获准样本区间 `[Start, End)`（半开，全局样本下标）对应唯一连续
   逻辑位窗口 `[Start·P, End·P)`。模块把该窗口按上述映射切成最大
   物理连续运行，逐运行生成 `RawSegment`。
6. **披露分级规则**：宿主帧与 `[Start,End)` 的样本跨度相交
   （`A_i < End && A_i+S_i > Start`）→ `exportable`；否则 →
   `internal-only`。在“借位只向后一帧前缀移入前帧”的方向下，
   唯一可能落在批准跨度之外的宿主通常是首个触及帧 `f0` 的前一帧
   `f0-1`（即使批准区间恰好从帧边界开始，帧 `f0` 的前 `B` 位仍
   寄存于 `f0-1`，这正是题面要求区分的边缘情形）。
7. 证据字节缺失（`Data == nil`/空）或长度不足时，不报错中止：
   可解析前缀照常成段，缺失尾部生成 `MissingDependency`；摘录中
   缺失位以零占位，`Complete=false`。

> 单位约定：所有位数量字段（`PayloadBits`、`BorrowBits`、`LogicalLen`、
> `BitStart/BitLength`、`Excerpt.BitLen`）单位均为**位**；
> 字节坐标字段单位为字节。

---

## 2. 公开 API

包路径：`forensic-excerpt`（仓库根目录即包 `forensic`）。

### 输入

```go
type Request struct {
    Frames        []FrameSpec // 顺序帧；每帧含采样数与原始字节
    PayloadBits   int         // P：每样本载荷位数（>0）
    BorrowBits    int         // B：向前借用位数（>=0）
    LogicalLen    int         // L：逻辑数据总位数（完整性边界）
    ApprovedStart int         // 获准起始全局样本（含）
    ApprovedEnd   int         // 获准结束全局样本（不含，可等于总样本数）
}

type FrameSpec struct {
    Label   string // 可选人类可读帧名，进入来源与报告
    Samples int    // 本帧样本数（>0）
    Data    []byte // 原始帧镜像；nil/短 = 缺失/截断
}

type SampleSpan struct{ Start, End int }
```

结构性非法输入（空帧列表、`P≤0`、`B<0`、`L≤0`、`Samples≤0`、
区间非法或越界、获准逻辑位超出 `LogicalLen`、`B` 超过后继帧 `Q_i`）
由 `Extract` 返回明确的 `error`。证据缺失/截断属于取证状态而非
请求错误，走 `Missing` 报告。

### 主入口

```go
func Extract(req Request) (*Extraction, error)
func Verify(req Request, ex *Extraction) *VerificationReport
func VerifyAgainstLogical(req Request, ex *Extraction, want []byte, wantLen int) *VerificationReport
func BitEquals(b *BitBuffer, want []byte, wantLen int) bool
```

### 结果

```go
type Extraction struct {
    Approved           SampleSpan        // 输入获准区间
    LogicalRange       [2]int           // [LB,RB) 绝对逻辑位窗口
    TouchedFrames      []int            // 与批准区间相交的帧下标（升序）
    Segments           []RawSegment     // 全部段，按逻辑顺序
    ExportableSegments []RawSegment     // 宿主帧在 TouchedFrames 内
    InternalSegments   []RawSegment     // 仅供内部复核的前件段
    Excerpt            *BitBuffer       // 重组出的获准逻辑摘录（MSB 打包）
    Missing            []MissingDependency
    Issues             []Issue          // 非致命元数据一致性观察
    Complete           bool             // 全部依赖位均已解析
}

func (ex *Extraction) DisclosurePackage() DisclosurePackage // 可直接外发包（仅 exportable）
func (ex *Extraction) HasInternalDependencies() bool
```

`RawSegment` 的关键字段：

```go
type RawSegment struct {
    ID             string         // S001、S002…（逻辑顺序）
    Classification Classification // "exportable" | "internal-only"
    Source         SourceRef      // FrameIndex/FrameLabel/Region/
                                  // BitStart/BitLength/ByteStart/ByteEnd/
                                  // LogicalStart/LogicalEnd/SampleStart/SampleEnd
    Bytes          []byte         // 原件覆盖字节拷贝，无关位已清零（JSON base64）
    Mask           []byte         // 每字节依赖位掩码（JSON base64）
    MaskHex        string         // 掩码大写 hex，如 "FFF8"
    MaskNote       string         // 逐字节掩码注明与复核等式说明
}
```

`MissingDependency` 精确到：`Kind`（`missing-frame`/`truncated-frame`）、
`HostFrame`（应承载位的帧）、`DependentFrame`（依赖该前件的逻辑帧）、
`Region`、`BitStart/BitLength`（帧内物理缺失区间）、`AvailableBits`、
`AffectedSamples`（由**缺失对应的逻辑位区间**换算的样本跨度）、
`Detail`（中英文混合的完整文字说明，含帧号与坐标）。

`VerificationReport`：

- `SegmentChecks[]`：每段的 `MaskConsistent`（由 Source 重算掩码比对）、
  `OriginalMatch`（原件 `&Mask` 等式与清零彻底性）；
- `ReconstructOK`：绕过段内清零字节、直接从原件 Source 位独立重组，
  与 `Excerpt` 逐位一致；
- `IntegrityOK`：所有已解析段自身相符（即使存在缺失也可为 true）；
- `Verified`：`IntegrityOK && ReconstructOK && Complete && 无 Missing`
  的严格结论；
- `VerifyAgainstLogical` 额外把 `Excerpt` 与调用方持有的独立期望
  逻辑位串按位比较（`LogicalMatch`）。

`DisclosurePackage` 是面向交接的 JSON 友好结构：`ExcerptHex`
（获准逻辑窗口的大写 hex）、`ExcerptBits`、`Segments[]`
（`DisclosureSegment`，字节/掩码均为 hex 字符串与 `MaskNote`）、
`ExportRule` 与 `ExcludedNote`；**`InternalOnly` 段不会进入该包**。

### 最小用法

```go
req := forensic.Request{
    Frames: []forensic.FrameSpec{
        {Label: "frame-000", Samples: 160, Data: frame0Bytes},
        {Label: "frame-001", Samples: 160, Data: frame1Bytes},
        // ... 顺序帧
    },
    PayloadBits:   16,
    BorrowBits:    11,
    LogicalLen:    40000 * 16,
    ApprovedStart: 8000, // 第 1.0 秒（8 kHz）
    ApprovedEnd:   12000, // 第 1.5 秒
}

ex, err := forensic.Extract(req)
if err != nil {
    log.Fatal(err) // 仅结构性输入错误
}
if !ex.Complete {
    for _, m := range ex.Missing {
        log.Printf("缺失前件：%s", m.Detail) // 精确到帧/位/样本
    }
}

rep := forensic.Verify(req, ex)   // 逐位复核原件
if !rep.Verified {
    log.Printf("复核未通过：%v", rep.Problems)
}

pkg := ex.DisclosurePackage()    // 可直接外发的摘录包（JSON 可序列化）
b, _ := json.MarshalIndent(pkg, "", "  ")
_ = b
// 内部复核材料保留在 ex.InternalSegments / ex.Missing，不放入 pkg。
```

---

## 3. 运行方法

环境：Go `go1.20.2 darwin/arm64`（`go.mod` 声明 `go 1.20`，无 require
依赖；离线可运行）。

```bash
# 在本目录（含 go.mod）下：
go test ./...                 # 运行全部测试（任务要求命令）
go test ./... -v              # 查看每个用例
go test ./... -count=1        # 跳过缓存
go test ./... -cover          # 覆盖率
go test ./... -race           # 竞态检测
gofmt -l .                    # 格式检查（无输出即干净）
go test ./... -vet=all        # 经 go test 运行完整 vet
```

---

## 4. 验证范围与实测证据

所有数据均为测试内用固定种子生成的**本地合成数据**或手工逐位构造的
小向量；测试中的编码器独立实现题面布局（不调用包内规划/映射代码），
期望摘录由独立逻辑流窗口/手算字节给出。未访问网络、真实录音、账户或
设备，未安装任何依赖。

实际执行结果（本轮工作区、Go 1.20.2）：

| 命令 | 结果 |
| --- | --- |
| `go test ./... -count=1` | `ok forensic-excerpt`，10 个顶层测试全部 PASS（含 `TestRequestValidation` 的 10 个子用例） |
| `go test ./... -count=1 -cover` | `coverage: 87.7% of statements` |
| `go test ./... -count=1 -race` | `ok forensic-excerpt`（竞态检测通过） |
| `go test ./... -count=1 -vet=all -cover` | `ok forensic-excerpt`（完整 vet 通过） |
| `gofmt -l .` | 无输出（全部文件格式干净） |

覆盖的题面要求与边界/交错场景：

1. **`TestHandCraftedBorrowMaskAndClassification`**：2 帧、`P=8,B=3`
   手工向量（帧0 `{A5,BF}`、帧1 `{91,E7}`，`BF` 低 5 位与 `E7`
   低 3 位为共享字节的无关残位）。逐字段断言两段坐标、掩码
   `E0` / `FF F8`、清零结果 `A0` / `91 E0`、`MaskHex` 与注明；
   重组摘录必须为 `B2 3C`（样本 0xB2 的高 3 位来自帧0 空余区、
   低 5 位与样本 0x3C 来自帧1，证明跨帧位拼接正确）；`Verify`
   严格通过；`DisclosurePackage` 仅含帧1 段且 JSON 不含
   `"frame_index":0` 与 `S001`。
2. **`TestRequestValidation`**：10 个非法/越界输入子用例，均返回
   包含预期关键词的错误。
3. **`TestMissingPredecessorExactMarking`**：前件帧0 整体置空 →
   `Complete=false`、1 条 `missing-frame` 报告，精确断言
   `HostFrame=0 / DependentFrame=1 / BitStart=8 / BitLength=3 /
   AffectedSamples=[1,2)`；帧1 导出段仍可复核；含零洞摘录为
   `12 3C`；严格 `Verified=false` 但 `IntegrityOK=true`。
4. **`TestTruncatedPredecessor`**：`P=8,B=10` 合成场景把前帧截到
   2 字节，断言 `truncated-frame`、物理缺失 `[16,18)`（2 位）、
   `AvailableBits=8`、缺失波及样本 `[2,3)`，已解析段复核全绿。
5. **`TestVerifyDetectsTamperedOriginal`**：提取后翻转原件帧1 一个
   字节 → `Verify` 报告 `S002` 的 `OriginalMatch=false`，严格结论
   与完整性均失败（证明逐位复核确实读原件）。
6. **`TestMetadataConsistencyIssues`**：`LogicalLen` 与采样派生长度
   不符时留 `logical-length-mismatch` Issue 且映射结果不变；单帧
   声明 `B>0` 时降级为 `borrow-ignored-single-frame` Issue 并按
   恒等映射正确摘录。
7. **`TestFiveSecondRecordingWindow`**：题面“五秒钟”规模合成
   （8 kHz×5 s = 40000 样本；160 样本/帧 × 250 帧；`P=16,B=11`，
   B 非字节对齐迫使每帧首样本跨帧拆分）。获准 1.0–1.5 s
   （样本 [8000,12000)，恰为帧 50–74 边界）：断言触及帧恰为
   50..74、50 个段中仅 1 个 `internal-only`（帧49 空余区
   位 [2560,2571)，掩码 `FF E0`）、49 个导出段宿主均在 50..74；
   8000 字节摘录与独立逻辑流窗口 `logical[16000:24000]` 逐位相等；
   `VerifyAgainstLogical` 通过；外发包 JSON 不含帧49 与
   `"classification":"internal-only"`。另验证全 5 秒区间
   （499 段、0 内部段、整逻辑流一致）与末端仅最后一帧
   （[39840,40000)，内部前件精确指向帧248）两个边界。
8. **`TestRandomRoundTripInterleaving`**：300 次随机组合
   （1–6 帧、每帧 1–5 样本、`P∈{1,2,3,4,5,7,8,12,16}`、
   `B∈[0,min Q]` 含 0 与整前缀边界、随机获准区间），独立编码器
   造数；每次断言重组窗口与已知逻辑流逐位一致、`VerifyAgainstLogical`
   通过、段逻辑区间按序无缝平铺、分级与“宿主帧是否相交”规则完全
   一致、每段满足清零与原件掩码等式、外发包段数等于导出段数。
9. **`TestRandomMissingAndTruncation`**：120 次随机几何，先基线
   提取再从实际依赖段中选宿主注入整帧丢失或字节级截短；断言
   `Complete=false`、每条 `Missing` 的帧/区间/样本字段合法、
   `Verify.IntegrityOK=true` 且严格 `Verified=false`。
10. **`TestZeroBorrowNonByteAlignedPayload`**：`B=0,P=3`（位宽非
    字节对齐）跨三帧区间，重组 12 位窗口正确，且至少出现一个
    非 `0xFF` 部分字节掩码。

测试函数与辅助编码器位于 `forensic_test.go`、`scenario_test.go`
（外部测试包 `forensic_test`，只使用公开 API）。

### 复核方式的独立性说明

- 生产代码的 `Extract` 负责规划/掩码/重组；`Verify` 不调用
  `Extract` 的段字节，而是按 `Source` 直接回读 `Request.Frames`
  原件重算掩码与位串。
- 测试数据由测试内独立编码器按文字契约逐位放置，期望值来自
  独立生成的逻辑流窗口与手算向量，而非复用生产映射函数，因此
  往返一致不是自证。
- 本环境中独立的 `go build ./...`、`go vet ./...` 命令受沙箱
  权限策略限制未能直接执行（返回需要授权）；但 `go test ./...`
  会编译整个包与测试并运行默认 vet 子集，且
  `go test -vet=all` 已通过，`gofmt` 干净。除上述实测外，
  未声称执行过其他检查。

---

## 5. 设计假设与局限

- 题面未规定字节序、空余区起点与借用前缀在窗口内的次序；本模块
  显式采用第 1 节契约（MSB 优先；空余区紧接载荷区；借用块为帧
  逻辑段最前 `B` 位且按序寄存）。若真实录音机格式另有约定，只需
  调整 `layout.go` 中的 `mapLogical`/`plan` 映射，上层
  掩码、分级、缺失、复核与外发包逻辑不变。
- 模块是**防御性取证摘录工具**：只做位布局解析、掩码隔离、来源
  标注与完整性复核；不包含任何音频解码、攻击、绕过或凭据处理功能。
- `LogicalLen` 同时作为边界基准与一致性观察输入；当它与
  `Σ S_i·P` 不一致时给出 `Issue`，映射以样本时间轴为准，且获准
  窗口超出 `LogicalLen` 时返回错误。
- 外发包 `DisclosurePackage` 中的 `Excerpt` 是获准样本的纯化逻辑
  内容（即使其部分位物理上寄存在未批准前帧，内容本身属于批准
  范围）；而未批准帧上的**原始掩码段**只保留在
  `Extraction.InternalSegments` / `Missing`，不进入外发包。
  实际法务交接的合规口径应由授权方确认。

## 6. 文件清单

| 文件 | 职责 |
| --- | --- |
| `go.mod` | 模块 `forensic-excerpt`，`go 1.20`，无依赖 |
| `forensic.go` | 全部公开类型、常量与包文档 |
| `layout.go` | 请求校验、帧时间轴、逻辑→物理位映射、运行切分 |
| `extract.go` | 提取主流程、掩码段构造、缺失报告、摘录重组、外发包 |
| `verify.go` | 原件逐位复核、独立重组、可选期望逻辑流比对 |
| `forensic_test.go` | 独立合成编码器/工具 + 手工向量、校验、缺失、篡改、Issue 测试 |
| `scenario_test.go` | 五秒规模场景、300 次随机往返、120 次随机缺失、非字节对齐边界 |
| `README.md` | 本文件 |
