# evidence-rebuild — 封存介质扇区读取的证物重建库

用 Go 1.20.2 实现的精确证物重建库：在**最多 20 个原始位**的小片段上，综合
多次扇区读取（每位可信权重、每次读取共用一个整体一位对齐偏差）与原设备写入的
**可重叠分组奇偶校验**，按**加权不一致代价**找出所有最低成本解释中被确定的
原始位；仍有歧义的位标记为 `Unknown`，并为每个未知位返回一个取相反值的**等价
（同最低成本）完整解释**作为证据。

仅使用 Go 标准库，无第三方依赖，离线即可构建与测试。

## 1. 题面到模型的映射与语义约定

题面表述较紧凑，本库采用如下**明确、可测**的形式化语义（全部由测试固定）：

- 原始片段为 `x[0..N-1]`，`1 ≤ N ≤ 20`。
- 每次读取 `Read` 给出：
  - `Bits`：`"0"/"1"` 观测串；
  - `Weights`：与 `Bits` 等长的每位可信权重（有限、非负；`0` 表示该位无信任）；
  - `Offset`（可选）：该次读取**所有位共用**的对齐偏差，取值 `-1 / 0 / +1`。
    - 若输入显式给出 `Offset`，该读取固定使用此偏差（对应题面“每次给出……该次
      读取可能整体错开的一位位置”）；
    - 若为 `nil`，求解器在三种偏移中选择成本最低的**成功对齐**（对应“一次读取
      共用一个对齐偏差”与“三种偏移”）。
- 对齐映射约定：偏移 `d` 下，观测下标 `j` 对齐到原始位置 `p = j + d`
  （`d=+1` 表示读串整体向高地址方向错一位）。映射到 `[0,N)` 之外的观测位是
  **边缘位，截去**，不参与不一致代价；其数量在 `AlignmentChoice.Trimmed` 中报告。
- **成功对齐**：某 `(读取, 偏移)` 至少有一个观测位落入片段。
  - 自由读取：无重叠的偏移直接不作为候选；
  - 固定偏移读取：若该偏移零重叠，则按题面“截去边缘时只用成功对齐的读数”
    将**整条读取弃用**（`AlignmentChoice.Aligned=false`，贡献 0 成本）。
  - 因为 `N≥1` 且读串非空，`d=0` 总有重叠，所以自由读取永远至少有一个候选。
- 成本：每个被选用的 `(读取, 偏移)` 收取一次输入给定的边缘处理代价
  `Config.EdgeCosts[k]`（表序固定为 `[-1, 0, +1]`，即
  `EdgeCosts[0]` 对应 `d=-1`、`[1]` 对应 `d=0`、`[2]` 对应 `d=+1`），
  再加上匹配位的加权不一致代价：

  ```
  cost_i(x, d) = EdgeCosts[d] + Σ_{j 匹配} Weights[j] * [ x[j+d] != Bits[j] ]
  ```

  边缘代价是“选用该偏移对齐方式”的一次性代价（与实际截去位数无关，截去位数
  单独透明报告）；它会真实影响偏移选择（见 `TestOffsetTradeoffTieStructure`）。
- 奇偶校验 `ParityGroup{Positions, Parity}` 是原设备写入的**硬约束**：
  `XOR_{p∈Positions} x[p] = Parity`。不同组的 `Positions` 可以任意重叠
  （连续区间可用 `RangeParity(start,end,parity)` 构造）。约束不可满足时
  `Reconstruct` 返回包装 `ErrNoFeasible` 的错误。
- 优化与判定：对所有满足奇偶约束的赋值精确枚举（`2^N ≤ 1 048 576`），
  每个赋值的读取成本取各读取最优偏移之和，得全局最低成本 `C*`。
  对每个位置 `p` 分别求“`x[p]=0` 的最优成本” `C0[p]` 与
  “`x[p]=1` 的最优成本” `C1[p]`：
  - 若相反值的条件最优成本严格高于 `C* + CostTolerance`，该位被确定为当前值；
  - 否则标记 `Unknown`。默认 `CostTolerance = 1e-9`（绝对容差；整数合成数据下
    成本全部精确，等价判断为精确相等）。
- 返回的解释集合：
  - `Canonical`：按位置 `0..N-1`、`0` 优先的**字典序最小**最优完整解释；
  - `UnknownEvidence`：每个未知位一条，给出一个完整的最优成本解释，且该位取
    `Canonical` 中的相反值——即题面要求的“每个未知位取相反值的等价证据”，
    其中独立的条件最优成本由差分 oracle 复核等于 `C*`；
  - `Explanations`：去重后的代表性完整解释集（`Canonical` + 各未知位反值
    见证，多个未知位可共享同一见证）；
  - `OptimalCount`：满足奇偶的最优**完整位赋值**总数（每个赋值按各读取最优
    偏移计分）；当 `OptimalCount ≤ MaxAllOptimal`（默认 128）时，
    `AllOptimal` 按字典序给出全部最优解释（偏移按 `-1,0,+1` 顺序在平局时
    确定性取最小）；否则 `AllOptimal` 为 `nil`，但计数与证据不受影响。

## 2. 运行方法

环境：Go 1.20.2（`go.mod` 声明 `go 1.20`），无外部依赖，不需要联网或
`go get`。在本工作区根目录执行：

```bash
go test ./...                 # 运行全部测试与 Example（Example 带 Output 断言）
go test -count=1 -v ./...     # 查看每个场景的执行结果与 N=20 计时日志
go test -race -count=1 ./...  # 竞态检测
go test -count=3 -shuffle=on ./...   # 重复 + 乱序，检查确定性
gofmt -l *.go                 # 应为空（已全部格式化）
go test -cover ./...          # 覆盖率（实测 98.6% 语句）
```

库被测试以外部包 `package reconstruct_test` 调用，即完全通过公开 API 验证；
两个 `ExampleReconstruct` / `ExampleReconstruct_ambiguity` 同时是可执行文档，
其 `// Output:` 注释由 `go test` 断言。

## 3. 公开 API

模块名 `evidence-rebuild`，包名 `reconstruct`（根目录包）：

```go
import "evidence-rebuild"

res, err := reconstruct.Reconstruct(reconstruct.Config{
    N: 8,                                   // 1..20
    Reads: []reconstruct.Read{
        {
            Bits:    "010110010",           // 观测 0/1 串
            Weights: reconstruct.UniformWeights(9, 1.0),
            Offset:  reconstruct.OffsetRef(-1), // 省略 Offset 则三偏移自由择优
        },
        // ...更多读取
    },
    Parity: []reconstruct.ParityGroup{
        reconstruct.RangeParity(0, 3, 1),  // 覆盖区间可重叠
        {Positions: []int{2, 3, 4, 5}, Parity: 0},
    },
    EdgeCosts:    [3]float64{2, 3, 4},     // 顺序 [-1, 0, +1]
    CostTolerance: 1e-9,                    // <=0 用默认值
    MaxAllOptimal: 128,                     // 0=默认128；<0 不收集 AllOptimal
})
if err != nil {
    // errors.Is(err, reconstruct.ErrInvalidConfig)
    // errors.Is(err, reconstruct.ErrNoFeasible)
}
for p, st := range res.Status {             // reconstruct.BitZero/BitOne/Unknown
    _ = p; _ = st
}
_ = res.Canonical                           // 字典序最小最优完整解释
_ = res.Canonical.Bits                      // []reconstruct.Bit，长度 N
_ = res.Canonical.Cost                      // 权威总成本（逐位重算）
_ = res.Canonical.Alignments                // 每个读取的偏移/匹配/截边/分项代价
_ = res.UnknownEvidence                     // 每个未知位的反值等价见证
_ = res.Explanations                        // 去重代表性解释集
_ = res.AllOptimal                          // 最优集较小时的全部最优解释
_ = res.OptimalCount                        // 最优完整赋值数
_ = res.OptimalCost                         // C*
```

关键类型与函数：

|  API  | 说明 |
| --- | --- |
| `func Reconstruct(cfg Config) (*Result, error)` | 唯一入口；精确求解并组装证据 |
| `type Config struct{ N int; Reads []Read; Parity []ParityGroup; EdgeCosts [3]float64; CostTolerance float64; MaxAllOptimal int }` | 输入配置 |
| `type Read struct{ Bits string; Weights []float64; Offset *int }` | 一次读取；`Offset=nil` 表示偏移待择优 |
| `type ParityGroup struct{ Positions []int; Parity int }` | 一个分组奇偶硬约束，范围可重叠 |
| `type Result struct{ Status []Bit; Canonical Explanation; Explanations []Explanation; UnknownEvidence []UnknownEvidence; AllOptimal []Explanation; OptimalCount int; OptimalCost float64 }` | 重建结果 |
| `type Explanation struct{ Bits []Bit; Cost float64; Alignments []AlignmentChoice; SatisfiesParity bool }` | 完整解释 |
| `type AlignmentChoice struct{ Offset int; Aligned bool; Matched, Trimmed int; MismatchCost, EdgeCost, TotalCost float64 }` | 单读取对齐与代价明细 |
| `type UnknownEvidence struct{ Position int; CanonicalValue, OppositeValue Bit; Explanation Explanation }` | 未知位反值等价证据 |
| `const BitZero, BitOne, Unknown Bit` / `OffsetMinusOne, OffsetZero, OffsetPlusOne` | 状态与偏移常量 |
| `func OffsetRef(d int) *int`、`func UniformWeights(n int, w float64) []float64`、`func RangeParity(start,end,parity int) ParityGroup` | 输入构造辅助 |
| `var ErrInvalidConfig, ErrNoFeasible` | 可用 `errors.Is` 判定的哨兵错误 |

输入校验覆盖：`N` 越界（0 或 21）、空/含非法字符的 `Bits`、权重长度不符、
负/NaN/Inf 权重、非法 `Offset`、负/NaN/Inf 边缘代价、奇偶位置越界、
非法奇偶值、负容差、空奇数奇偶组、互相矛盾的奇偶约束等。

## 4. 算法与复杂度

- 准备阶段把每个 `(读取, 偏移)` 的加权失配写成关于 `x` 的**线性形式**
  `base + Σ coef_p · x[p]`（`r_j='1'` 的项贡献常数 `+w` 与系数 `-w`，
  `r_j='0'` 的项贡献系数 `+w`），并建立“翻转位置 p 会更新哪些
  `oc[read][offset]`”的触发表。
- 求解用按位置 `0→N-1`、每位置先 `0` 后 `1` 的 DFS 枚举全部赋值；
  沿路径增量维护三个偏移的成本，翻位时 O(该位触达项数) 更新并可回退；
  奇偶校验随赋值维护 XOR，在一个组的最大位置被赋值后立即剪枝。
  叶子处总成本为各读取候选偏移最小值之和。
- 第一遍遍历记录全局最优、字典序最小典范、每个 `(位置,值)` 的条件最优与见证；
  第二遍统计最优赋值数并在上限内收集全部最优解释。另用
  `evaluateExplanation` 对每个返回的解释**从头逐对扫描重算**成本与对齐明细，
  作为对外呈现的权威数值（与增量求解相互印证）。
- 复杂度：时间约 `O(2^N · (N + R·3))` 量级（增量更新摊还后更低），
  空间 `O(N·R·3 + N)`（不含结果集；`AllOptimal` 最多保留 `MaxAllOptimal`
  份完整解释）。`N=20`、4–5 个读取、含全片段奇偶组的实测两遍枚举约
  **81 ms**（本机，见下）。

## 5. 验证范围与实测证据

所有验证均使用**本地合成数据**（固定随机种子，可复现），未读取任何凭据、
未联网、未访问真实介质或目标，也未安装依赖。

实际执行并通过的命令（本工作区，Go `go1.20.2 darwin/arm64`）：

| 命令 | 结果 |
| --- | --- |
| `go test ./...` | `ok evidence-rebuild`（全部测试与 Example 通过） |
| `go test -count=1 -v ./...` | 14 个测试函数（含 17 个配置校验子测试）+ 2 个 Example 全部 `PASS` |
| `go test -race -count=1 ./...` | `ok evidence-rebuild`（3.2 s，无数据竞争） |
| `go test -count=3 -shuffle=on ./...` | `ok evidence-rebuild`（重复/乱序稳定） |
| `go test -cover ./...` | `coverage: 98.6% of statements` |
| `gofmt -l *.go` | 无输出（格式干净） |

### 手工构造的题面场景（断言精确期望值）

1. `TestUniqueNormalRecovery`：N=4 正常场景，两个等路径读取（权重 1/2）+
   一致的全段偶校验；唯一恢复 `1010`，`C*=2`（两次 `d=0` 的边缘代价各 1），
   对齐/匹配/截边/分项代价逐字段断言。
2. `TestWeightedConflictAndZeroWeights`：`"00"`(权重10) 与 `"11"`(权重1)
   冲突时按加权代价选 `00`（代价 2）；全零权重读取完全不影响结果。
3. `TestShiftedReadAlignmentInference`：构造真实 `d=+1` 错位读取
   （3 个匹配位 + 1 个截边位），用 `[100,100,0]` 边缘代价使正确偏移成为
   唯一最便宜对齐；未被覆盖的首边位判 `Unknown`，其反值见证正是植入真值
   `1011` 且成本同为 0；再加单比特奇偶钉住该位后全部确定。
4. `TestOffsetTradeoffTieStructure`：边缘代价 `[0,5,0]` 制造跨偏移平局，
   精确断言 5 个最优赋值集合 `{001,100,101,110,111}`、三个未知位、
   反值见证 `100/110/100` 与去重后的代表性解释集（3 条）。
5. `TestOverlappingParityForcesBits`：两个在位置 2 重叠的奇偶组
   `{0,1,2}`、`{2,3,4}` 与一个零权重位，联合把该位逼为 0；另有
   三组合成的奇偶链逐位推出 `1010`。
6. `TestParityOnlyAmbiguityAndEvidence`：无读取 + N=3 偶校验，
   4 个等成本解释 `{000,011,101,110}`，三位全未知，证据见证与
   `AllOptimal` 字典序精确断言；`MaxAllOptimal=-1` 时 `AllOptimal=nil`
   但计数/证据不变。
7. `TestBoundaryN1AndFailedAlignment`：N=1 边界与非零边缘代价收费
   （`C*=3`）；N=1 且固定 `d=+1` 的单位读取零重叠时整条读取弃用，
   该位保持未知且反值证据仍返回，对齐记录为 `Aligned=false, Trimmed=1`。
8. `TestInterleavedReadsAndOverlappingParity`：N=8，三个分别固定
   `d=-1/0/+1`、匹配范围交错重叠的读取（匹配 8/8/7、截边 1/0/1），
   三个互相重叠的奇偶组（含跨两组的 `{2,3,4,5}`）；精确恢复植入真值，
   `C*=2+3+4=9`，三条 `AlignmentChoice` 结构体逐字段相等断言。
9. `TestBoundaryN20FixedMixedOffsets`：**N=20 上限**，5 个固定混合偏移
   读取（权重随机 1..3、边缘字符随机）+ 3 个分段重叠奇偶组；全部 20 位
   与植入真值一致、`OptimalCount=1`、成本等于边缘代价和 16；
   实测耗时 **21.8 ms**。
10. `TestBoundaryN20FreeOffsetsPerformance`：N=20、4 个自由偏移读取 +
    全段奇偶组、边缘代价 `[100,0,100]`；精确唯一恢复，两遍 `2^20`
    枚举实测 **81.4 ms**（断言上限 10 s）。
11. `TestInvalidConfigAndUnsat`：16 个非法配置子测试全部返回包装
    `ErrInvalidConfig`；矛盾奇偶与空奇组返回 `ErrNoFeasible`。
12. `TestEmptyEvenParityGroupIsNoOp`：空偶组作为无操作约束被接受。

### 独立 oracle 差分测试

`reconstruct_test.go` 内另写了一套**不依赖库求解器**的朴素参照实现
（逐掩码枚举 `2^N`、逐读取逐偏移直接扫描配对求和、独立实现奇偶与条件
最优/字典序）。`TestRandomDifferential`（种子 `20261205`，400 例，
`N∈[1,10]`）与 `TestRandomDifferentialWide`（种子 `48052`，30 例，
`N∈[11,12]`）共 **430 个随机合成配置**，随机化覆盖：读取数 0..5、
读长 `1..N+2`（产生边缘截边）、权重 `0/1/2/3` 与二进制可精确表示的
`0.25/0.5/1.5`、偏移固定或三向自由、边缘代价 `0..5`、0..4 个随机
（连续区间或任意子集、随机奇偶位、可重叠）奇偶组，以及必然不可满足的
配置。每例逐项断言：

- 可满足性/不可满足错误与 oracle 一致；
- `Status` 每位判定（确定值或 Unknown）完全一致；
- `OptimalCost`、`OptimalCount`、字典序最小 `Canonical` 一致；
- 每个 `UnknownEvidence` 的反值、见证位、成本、奇偶满足性，以及 oracle
  独立计算的该值条件最优成本等于 `C*`；
- `Explanations` 无重复且每条奇偶满足、对齐数正确；
- 收集到 `AllOptimal` 时，其集合与 oracle 的全部最优赋值键集合完全相等。

测试中出现的任何失败都会打印完整配置（`dumpConfig`）便于复现。

### 验证的诚实边界

- 以上证据全部来自本机合成数据与实际 `go test` 断言；本工作区没有、也未
  尝试获取任何真实封存介质读取数据，因此“真实硬件噪声分布下的表现”不在
  验证范围内。
- 覆盖率未命中的 1.4% 语句是不可达/防御性分支（如自由读取无候选的兜底、
  对已满足奇偶的解释重算 `SatisfiesParity=false` 的分支、内部见证缺失
  错误）；正常与题面要求路径均被断言覆盖。
- 题面未规定浮点容差的具体数值，本库默认 `1e-9` 绝对容差并可经
  `Config.CostTolerance` 调整；测试中的等价平局均使用整数或二进制精确
  小数权重，结论不依赖容差边界。
- 题面未明确“偏移是否由输入逐读给定”。本库同时支持两种用法：`Read.Offset`
  给定即固定对齐，省略即三偏移择优；上述场景对两条路径都有断言。

## 6. 文件结构

```
go.mod                 # module evidence-rebuild, go 1.20, 无依赖
reconstruct.go         # 公开类型/API、输入校验、代价重算、Reconstruct 组装
solver.go              # 增量成本 DFS、奇偶剪枝、两遍精确枚举与见证跟踪
reconstruct_test.go    # 场景测试 + 独立 oracle + 430 例随机差分
example_test.go        # 两个带 Output 断言的可执行示例
README.md              # 本文档
```

`go test -coverprofile=coverage.out ./...` 会按需生成覆盖率剖面
（最近一次实测语句覆盖率 98.6%，该产物不入库、已清理）。
