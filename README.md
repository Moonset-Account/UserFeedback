# subtitleaudit — 字幕证物来源复核模块（Go 1.20.2，零第三方依赖）

本题工作区独立实现。输入为四份本地合成/证物字幕稿：**总稿**（`Master`）、
**两份同期校样**（`ProofA` / `ProofB`）、**一份最终放映稿**（`Final`）。
模块在离线、仅使用标准库的条件下，对最终稿做来源解释（provenance
explanation）：允许一条字幕拆成两条、或相邻两条合并；只有**文本相接后相等**
且**时间覆盖边界在给定容差内**的片段才能对应；最终稿的不同片段可以分别
取自两份校样，每发生一次校样来源切换收取固定代价；字幕编号仅为编辑元数据，
不参与匹配与计费，因此重编号不计作改写。

模块输出：

- 最低代价的来源解释 `Best`；
- 所有（或保留上限内的）最优回溯 `Alternatives`——重复台词造成并列时，
  至少保留两种来源回溯供审阅；
- 跨**全部**最优解释计算的逐帧一致来源 `ConsensusRuns` / `Track`，以及
  最优解释之间存在分歧的区间 `AmbiguousRuns` / `CueConsensus`；
- 可选的总稿旁证审计 `Master`（咨询性，不参与优化）。

## 运行方法

要求 Go 1.20+（开发与实测版本为 `go1.20.2 darwin/arm64`）。无需联网、
无需 `go get` 任何依赖：

```bash
go test ./...                 # 运行全部单元测试、表驱动边界用例与 Example
go test -count=1 -v ./...     # 详细列出每个用例
go test -count=1 -cover ./... # 覆盖率
gofmt -l .                    # 应为空（本仓库已 gofmt）
```

实测（本工作区，`go test -count=1 -cover ./...`）：

```
ok  	subtitleaudit	0.702s	coverage: 92.6% of statements
```

17 个顶层测试 + 6 个容差子用例 + 1 个可执行 Example 全部 `PASS`。
（在受限沙箱环境中若 Go 无法写入构建缓存，需允许 Go 工具链写缓存或在
非沙箱模式运行同一命令；模块本身不访问网络。）

## 公开 API

包名 `subtitleaudit`，模块路径 `subtitleaudit`。核心入口：

```go
report, err := subtitleaudit.Review(subtitleaudit.ReviewRequest{
    Master:  masterScript,   // 可选；非 nil 时做总稿旁证审计
    ProofA:  proofAScript,   // 校样甲（必需）
    ProofB:  proofBScript,   // 校样乙（必需）
    Final:   finalScript,   // 最终放映稿（必需，必须被完整解释）
    Options: subtitleaudit.DefaultOptions(), // 可按需覆盖
})
if err != nil {
    // errors.Is(err, subtitleaudit.ErrNoAlignment) 表示无满足闸门的完整解释
    log.Fatal(err)
}
r := report.Result
r.OptimalCost          // 最低总代价（= 切换次数 × SwitchCost，外加可选 skip 代价）
r.Best                 // 确定性规范最优解释（也是 Alternatives[0]）
r.Alternatives         // 保留的不同最优回溯（上限 MaxAlternatives，默认 16）
r.AlternativesTruncated
r.ConsensusRuns        // 所有最优解释一致的帧区间（半开 [Start,End)，带 Source）
r.AmbiguousRuns        // 最优解释之间来源分歧的帧区间
r.CueConsensus         // 逐条最终字幕的候选来源集合与 Unanimous 标志
r.Track                // 展开的逐帧标签（FrameProofA/B/FrameMixed/FrameEmpty）
report.Master          // 总稿旁证（可选）
```

主要类型：

```go
type Cue struct {
    No         int    // 编号：仅元数据，不参与对齐/计费
    Text       string
    StartFrame int64  // 半开区间 [StartFrame, EndFrame)
    EndFrame   int64
}
type Script struct { Name string; Cues []Cue }

type Options struct {
    FrameTolerance   int64                          // 每条对应块两端边界的最大帧偏差（含），0=严格相等
    SwitchCost       int64                          // 相邻对应块切换校样的固定代价，默认 1
    MaxAlternatives  int                            // 保留最优回溯上限，默认 16
    MaxTrackFrames   int64                          // 逐帧展开长度保护上限，默认 2,000,000
    NormalizeText    func(string) string            // 文本规范化钩子；nil 用 DefaultNormalize
    AllowSourceSkips bool                           // 允许跳过校样中未被选用的相邻字幕
    SourceSkipCost   int64                          // 每跳过一条校样字幕的代价
}

type Explanation struct {
    Blocks      []Block    // 按最终稿顺序排列的对应块
    Skips       []SkipEvent
    Cost        int64
    SwitchCount int
}
type Block struct {
    FinalStart, FinalEnd   int      // 最终稿 Cues 下标半开区间
    Source                 SourceID // "proof-a" / "proof-b"
    SourceStart, SourceEnd int      // 校样 Cues 下标半开区间
    Shape                  string   // "1:1" | "1:2"（1 条最终:2 条校样）| "2:1"
    IncurredSwitch         bool
    SwitchCost, Cost       int64
}
```

`FrameTrack.At(frame)` 可点查任意帧的共识标签；`ExampleReview_repeatedLineTie`
（`example_test.go`）是可执行的最小端到端示例，其 `// Output:` 断言会被
`go test` 校验。

## 语义约定（与题面逐条对应）

1. **对齐粒度**：每个对应块只允许三种基数 —— `1:1`、`1:2`（一条最终字幕
   对应两条相邻校样字幕，即“拆成两条”）、`2:1`（两条相邻最终字幕对应一条
   校样字幕，即“相邻两条合并”）。更大的组由 DP 拆成连续块处理。
2. **文本相接**：块内各字幕 `Text` 按顺序直接拼接后做规范化比较
   （`normalize(join(texts...))`）。默认 `DefaultNormalize` 修剪首尾空白并把
   Unicode 空白串折叠为单个空格；规范化发生在拼接之后，因此跨字幕边界的
   换行/空格差异可被容忍。可用 `Options.NormalizeText` 替换（例如去全部空格
   或完全精确比较）。
3. **时间覆盖容差**：块的覆盖区间取两侧字幕的 `[min StartFrame, max EndFrame)`
   并集；要求 `|最终起点-校样起点| <= FrameTolerance` 且
   `|最终终点-校样终点| <= FrameTolerance`（边界偏差含等于容差）。
4. **来源与切换代价**：每个块归属 `ProofA` 或 `ProofB`；相邻块来源不同则加
   `SwitchCost`（固定代价，默认 1，可设为 0）。通过 `(i, ja, jb, last)`
   状态保证：最终稿按序全覆盖；每份校样的已用片段按其自身顺序单调推进、
   不可复用字幕。
5. **重编号**：`Cue.No` 在任何匹配/代价路径中都不被读取；测试
   `TestRenumberingDoesNotMatter` 使用跨稿完全不同甚至为负的编号验证。
6. **最低代价与并列回溯**：前向 DP 求每个状态的最小代价，终端
   `i == len(Final)` 的最小值即 `OptimalCost`；随后做反向 DP 与
   最优边判定 `f[u] + cost(e) + b[v] == OptimalCost`，再沿最优边 DFS
   枚举不同完整解释（受 `MaxAlternatives` 截断），并以反向计数给出
   `OptimalPathCountCapped` / `AlternativesTruncated`。
7. **跨全部最优解释的逐帧一致来源**：共识不依赖枚举数量，而是对**所有
   位于某条最优路径上的块边**做并集分析 —— 某条最终字幕若在所有最优
   解释中都归属同一校样，则 `CueConsensus.Unanimous=true` 并并入
   `ConsensusRuns`；否则记为 `FrameMixed` 并进入 `AmbiguousRuns`。
   `TestPartialConsensusTieWithCrossedNeighbors` 另以 `MaxAlternatives=1`
   证明截断回溯不影响精确共识。
8. **重复台词并列**：`TestRepeatedLineTieKeepsTwoBacktracks` 构造两份校样
   含相同重复台词的情形，断言恰好得到两条零切换最优回溯（全 A / 全 B），
   重复区间在共识中为 `[10,30)` 的 mixed 区间，`ConsensusRuns` 为空。
9. **总稿角色**：题面规定最终稿只从两份校样选用片段、切换代价只发生在
   两校样之间，因此总稿不进入优化目标；`Master` 提供后，`auditMaster`
   用同一套文本拼接与时间容差闸门，检查 `Best` 的每个块是否能在总稿中
   找到 1–2 条相邻字幕的同文同覆盖佐证，结果在 `Report.Master`
   （`TestNormalOneToOneBaseline`、`TestInterleavingForcedSwitches`、
   `TestMasterCorroboratesSplitRun` 覆盖佐证/缺失两种情况）。

## 合成数据验证范围（全部为本地虚构输入）

测试不读取任何外部文件、不访问网络、不接触真实账户或设备；合成数据直接
构造于 `*_test.go`：

| 测试 | 验证的题面要求 / 边界 |
| --- | --- |
| `TestNormalOneToOneBaseline` | 正常 1:1；代价 0；共识区间合并；逐帧标签；总稿全佐证 |
| `TestSplitOneFinalCueToTwoProofCues` | 1:2 拆分；边界漂移恰好 1 帧（容差=1）通过 |
| `TestMergeTwoFinalCuesToOneProofCue` | 2:1 合并；共识区间 |
| `TestTimeToleranceBoundary`（6 子用例） | 精确、等于容差通过、起点/终点超 1 帧失败、双侧不对称 |
| `TestRenumberingDoesNotMatter` | 编号跨稿完全不同/为负仍对齐，重编号不计改写 |
| `TestWhitespaceJoinedAcrossCues` | 跨字幕边界空白在拼接规范化后相接 |
| `TestCustomNormalizer` | 自定义规范化钩子（恒等/去空格） |
| `TestNoAlignmentReturnsSentinel` | 无对应时返回 `ErrNoAlignment`（`errors.Is` 可判） |
| `TestValidation` / `TestValidationAdditionalBranches` | nil 稿、空稿、负帧、End<Start、负代价等防御性校验 |
| `TestInterleavingForcedSwitches` | A-B-A-B 交错来源，混合 1:1/2:1/1:2；3 次切换×代价 3=9；精确四段共识与逐帧抽查；总稿部分缺失只降级审计 |
| `TestRepeatedLineTieKeepsTwoBacktracks` | 重复台词并列：恰好两条最优回溯（全 A/全 B），重复帧全 mixed |
| `TestPartialConsensusTieWithCrossedNeighbors` | 强制 B 前置 + 重复中句 + 强制 A 后置的对称并列：两端一致、中句分歧；含校样间隙跳过；cap=1 共识仍精确 |
| `TestSourceSkipRequiredAndPriced` | 严格模式下校样前部多余字幕导致无解；开启 skip 后按 `SourceSkipCost` 计入最优代价 |
| `TestTrackSizeGuard` | 帧时间轴超 `MaxTrackFrames` 时省略展开轨道但保留区间共识 |
| `TestDeterministicOutput` | 同输入两次 `Review` 的 JSON 结果完全一致（map 迭代不泄漏顺序） |
| `ExampleReview_repeatedLineTie` | 公开 API 端到端可执行示例，输出由 `go test` 断言 |

说明：在“带零代价 skip 的交叉邻居”场景中，DP 会列出 6 条最优路径，差异
仅在于未选用校样字幕的跳过位置；它们归并为**两种来源回溯**（重复中句取
A 或取 B），这正是题面要求保留的两种审阅回溯；默认严格（不开 skip）的
纯重复台词场景则恰好产生 2 条路径并被测试精确断言。

## 文件清单

- `go.mod` — 模块 `subtitleaudit`，`go 1.20`，无外部依赖。
- `types.go` — 全部公开类型、选项、结果与错误类型。
- `match.go` — 文本拼接/规范化、覆盖区间、容差闸门、脚本校验。
- `solve.go` — 状态 DP、前向/反向最优边、共识计算、最优回溯枚举。
- `master.go` — 总稿旁证审计（咨询性）。
- `*_test.go` — 上述全部合成数据测试与 Example。
- `README.md` — 本文件。

## 边界与安全声明

- 本模块只实现题面规定的防御性对齐/复核判断；不含、也不生成任何利用、
  入侵、攻击或规避载荷；所有验证均使用本地合成字幕。
- 不联网、不读取凭据、不安装依赖；`go test` 仅使用 Go 标准库与本地构建缓存。
- 算法面向中小规模证物（状态数约为 `(n+1)(na+1)(nb+1)×3`，实测数十条
  字幕毫秒级）；超大帧坐标有 `MaxTrackFrames` 保护，超大最优路径数有
  `MaxAlternatives` 截断，而逐帧共识由最优边分析保证精确、不受截断影响。
- 当不存在满足闸门的完整解释时返回包装 `ErrNoAlignment` 的错误，而不是
  猜测性输出；调用方可据此决定人工复核。
