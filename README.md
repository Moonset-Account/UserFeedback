# ringverify — 旋转校验盘离线验号库

设备展柜用旋转校验盘确认插入的是哪只已登记模块。本库是一个**纯 Go 标准库、零第三方依赖、完全离线**的验号求解与识别库：

- 输入每只模块的环形黑白标记（离散环形格子）、可安装读头的角度（网格槽位）与费用、允许的停位偏差；
- 精确选出**费用最低**的读头组合，保证任意两只不同模块即使各自停在不同偏差位置，读数向量仍然可区分；
- 费用相同时按**角度序号（`Head.Index`）的字典序**确定性决胜；
- 解码入口 `Plan.Identify` 依据实际观测（至多一只读头未知、未知位置显式标明）返回**唯一模块**或**要求重读**（附候选模块与原因）；
- 当周期对称标记导致无解时，`SolveResult.Witness` 给出**确实无法区分的两只模块及各自停位**，并可由测试中的独立预言机逐子集复核。

环境：`go1.20.2 darwin/arm64`（`go.mod` 声明 `go 1.20`，仅用 1.20 及以前的语言特性）。

---

## 1. 模型与语义约定

### 1.1 环形标记与角度网格

- 环上有 `N` 个等距格子，顺时针编号 `0..N-1`；每格为 `White(0)` 或 `Black(1)`。同一库内所有模块的标记长度必须相同。
- 读头安装角度用同一 `N` 网格上的槽位 `Angle ∈ [0,N)` 表示，物理角度为 `Angle * 360 / N` 度。角度序号 `Index` 是调用方给定的唯一非负整数（建议按角度升序赋 `0,1,2,…`），用于决胜与观测寻址。
- 角度（度）与槽位互转：`SlotFromDegrees(deg, N)`（四舍五入到最近槽位并归一化）、`DegreesFromSlot(slot, N)`。

### 1.2 停位偏差与“整圈共享”

- 允许停位偏差以**标记节距（pitch）**为单位，容差 `tol ≥ 0` 且 `tol < N`；偏差集合为
  `D = {-tol, -tol+1, …, 0, …, tol}`。
- 一次校验中整圈共享**同一个**旋转偏差 `d`，因此同一假设下所有读头都用同一个 `d`：

  ```
  读头 r（槽位 a_r）对模块 m 在偏差 d 下的读数 = Mark_m[(a_r + d) mod N]
  ```

  （符号方向取 `+d`；因 `D` 关于 0 对称，反向约定不改变任何可区分性结论。）
- 选头判据比较**不同模块**时，两只模块的停位 `dA、dB` 可以独立取遍 `D`——对应“即使停位不同”。
- 解码真实观测时，每个候选假设 `(模块 m, 偏差 d)` 同样只使用**一个**共享 `d` 去匹配全部已知读头。

### 1.3 选头判据

设候选头集合为 `H`，选定子集 `S ⊆ H`。`S` 可行当且仅当：

```
对任意模块 m ≠ n，任意 dA, dB ∈ D：
    向量 (Mark_m[(a_h+dA) mod N])_{h∈S}
 ≠ 向量 (Mark_n[(a_h+dB) mod N])_{h∈S}
```

目标：在所有可行 `S` 中最小化 `Σ Cost(h)`；费用相同时选择按 `Index` 升序排列的序号列表**字典序最小**的集合（标准序列字典序，短前缀更小；例如 `[0,1] < [0,3] < [1,2]`）。

### 1.4 未知读头

- 实际观测通过 `Reading{Seq, Value, Unknown}` 给出；`Unknown=true` 的读头位置（`Seq`）被标明，其值按通配处理。
- 库按题面契约处理**至多一个**未知头；若传入多于一个未知/缺失坐标，或出现重复序号、未选头、非法比特等，`Identify` 返回 `StatusReread` 及具体 `Reason`，不会猜测。
- 默认选头满足题面字面判据（每个模块对至少有一个选定头可区分）。若希望“任意一个选定头未知后仍保证唯一”，可使用 `SolveWithOptions(SolveOptions{UnknownRobust: true})`，它要求每个模块/停位对在选定集合上至少有 **2** 个不同读数的头（删去任意一个坐标仍有差异）。该模式下 `Identify` 对合法观测必返回唯一模块。

---

## 2. 运行方法

```bash
# 运行全部测试（任务要求的验收命令）
go test ./...

# 详细输出（每个测试与见证日志）
go test ./... -count=1 -v

# 竞态检测
go test -race ./... -count=1

# 覆盖率
go test ./... -count=1 -cover

# 仅运行某个场景
go test ./... -count=1 -run TestNoSolution_ShiftedPeriodicMarkersDifferentStops -v

# 格式检查（应无输出）
gofmt -l .
```

无外部依赖、无需联网、无需安装任何模块。

### 目录内容

| 文件 | 内容 |
| --- | --- |
| `go.mod` | 模块 `ringverify`，`go 1.20`，无 require |
| `ring.go` | 公开类型 `Module/Head/Bit/Collision/Library`、输入校验、角度换算、读数向量预计算、无解见证 |
| `solve.go` | 差异掩码约束、精确分支限界选头、费用/序号决胜、`Plan` 与 `SolveResult` |
| `identify.go` | `Reading/Outcome` 与解码入口 `Plan.Identify` / `IdentifyVector` / `ExpectedReading` |
| `ringverify_test.go` | 全部合成数据场景、边界、交错、无解复核与 420 组随机暴力对拍 |
| `README.md` | 本文件 |

---

## 3. 公开 API

### 3.1 构造与校验

```go
import "ringverify"

// Mark 是 []ringverify.Bit，每个元素为 ringverify.White(0) 或 ringverify.Black(1)。
modules := []ringverify.Module{
    {ID: "module-alpha", Mark: []ringverify.Bit{ringverify.White, ringverify.White, ringverify.White, ringverify.White}},
}
heads := []ringverify.Head{
    {Index: 0, Angle: 0, Cost: 1, Name: "north"}, // Angle 是 N 网格槽位
    {Index: 1, Angle: 2, Cost: 1, Name: "east"},   // N=4 时槽位 2 对应 180°
}
lib, err := ringverify.NewLibrary(modules, heads, tolerance) // tolerance 为允许停位偏差（节距）
```

`NewLibrary` 校验：至少一个模块；模块 ID 非空且唯一；标记非空、等长、比特合法；`tol ≥ 0` 且 `tol < N`；头数 ≤ `MaxHeads(64)`；`Head.Index` 非负且唯一；`Angle ∈ [0,N)`；`Cost ≥ 0`。失败返回用 `fmt.Errorf("%w: …", ringverify.ErrInvalidInput)` / `ErrTooManyHeads` 包装的错误，可用 `errors.Is` 判定。

`Library` 只读访问器：`RingSize() int`、`Tolerance() int`、`DeviationSet() []int`、`Modules() []Module`、`Heads() []Head`（均返回副本）。

角度换算：`ringverify.SlotFromDegrees(degrees, n) int`、`ringverify.DegreesFromSlot(slot, n) float64`。

### 3.2 选头

```go
result, err := lib.Solve()          // 默认判据 + 序号字典序决胜
// 或：
result, err = lib.SolveWithOptions(ringverify.SolveOptions{UnknownRobust: true})

if !result.Feasible {
    fmt.Println(result.Witness.Describe()) // 两只不可区分模块 + 停位 + 读数
    return
}
plan := result.Plan
fmt.Println(plan.SelectedSequences(), plan.Cost()) // 角度序号列表、最低费用
```

`SolveResult` 字段：

| 字段 | 含义 |
| --- | --- |
| `Feasible bool` | 是否存在可行组合；为 true 时 `Plan` 非空 |
| `Plan *Plan` | 胜出的最小费用组合 |
| `Witness *Collision` | 无解时的确定性碰撞见证（按模块对、`dA`、`dB` 升序取第一个） |
| `CandidateHeads int` | 候选头数 |
| `ConstraintCount int` | 跨模块×停位对的约束数 `C(M,2)·|D|²` |
| `MinCost int` | 最优总费用 |
| `Robust bool` | 是否为“一未知稳健”模式 |

`Plan` 方法：`SelectedHeads() []Head`（按 `Index` 升序的副本）、`SelectedSequences() []int`、`Mask() uint64`（按排序秩的内部掩码）、`Cost() int`、`Robust() bool`、`Tolerance() int`。

`Collision` 字段：`ModuleA, ModuleB string`；`DevA, DevB int`；`ReadA, ReadB []Bit`（在**全部候选头**的 `Index` 序上的相等读数）；`DiffMask uint64`（每位表示某候选头是否能区分该对；默认无解时为 `0`）；`RingLevel bool`（若在全部 `N` 个网格槽位上两整圈在该停位仍相等，则为周期/旋转对称导致的真正环级不可区分）。方法 `Describe() string`。

### 3.3 识别入口

```go
out := plan.Identify([]ringverify.Reading{
    {Seq: 0, Value: ringverify.White},
    {Seq: 1, Value: ringverify.Black},
    // 未知头：{Seq: 2, Unknown: true}  —— 位置由 Seq 标明
})

switch {
case out.IsUnique():                 // out.Status == ringverify.StatusUnique
    fmt.Println("模块 =", out.ModuleID)
case out.Status == ringverify.StatusReread:
    fmt.Println("要求重读，原因 =", out.Reason, "候选 =", out.Candidates)
}
```

`Outcome` 字段：`Status`（`StatusUnique="unique"` / `StatusReread="reread"`）、`ModuleID`、`Candidates []string`（与观测一致的模块，按注册顺序）、`Matches []Match`（全部一致的 `(ModuleID, Deviation)` 假设，偏差即该次校验的共享偏差）、`UnknownSeq *int`（被标明的未知头序号）、`Reason string`。

`Reason` 常量：`ReasonAmbiguous`（多个模块一致，应重读）、`ReasonNoMatch`（无任何假设一致，观测矛盾）、`ReasonTooManyUnknown`、`ReasonBadReading`、`ReasonDuplicateReading`、`ReasonUnknownHead`（观测指向未选头）、`ReasonBadLength`、`ReasonNilPlan`。

辅助：

- `plan.IdentifyVector(values []Bit) Outcome`：输入与 `SelectedHeads()` 同序的完整已知向量（无未知），用于仿真与测试；
- `plan.ExpectedReading(moduleID, deviation) ([]Bit, error)`：离线合成某模块在某允许偏差下、与选定头同序的读数向量。

### 3.4 完整最小示例（与 `TestQuickstartExample` 一致并已实际执行）

```go
package main

import (
    "fmt"
    "ringverify"
)

func main() {
    modules := []ringverify.Module{
        {ID: "module-alpha", Mark: []ringverify.Bit{0, 0, 0, 0}},
        {ID: "module-beta",  Mark: []ringverify.Bit{1, 1, 1, 1}},
        {ID: "module-gamma", Mark: []ringverify.Bit{0, 1, 0, 1}},
    }
    heads := []ringverify.Head{
        {Index: 0, Angle: ringverify.SlotFromDegrees(0, 4),   Cost: 1},
        {Index: 1, Angle: ringverify.SlotFromDegrees(90, 4),  Cost: 1},
        {Index: 2, Angle: ringverify.SlotFromDegrees(180, 4), Cost: 1},
        {Index: 3, Angle: ringverify.SlotFromDegrees(270, 4), Cost: 1},
    }
    lib, err := ringverify.NewLibrary(modules, heads, 0)
    if err != nil { panic(err) }
    res, err := lib.Solve()
    if err != nil { panic(err) }
    if !res.Feasible {
        fmt.Println(res.Witness.Describe())
        return
    }
    plan := res.Plan
    fmt.Println(plan.SelectedSequences(), plan.Cost()) // 输出 [0 1] 2

    out := plan.Identify([]ringverify.Reading{
        {Seq: 0, Value: ringverify.White}, // 0° 头：gamma 槽0 = 白
        {Seq: 1, Value: ringverify.Black},  // 90° 头：gamma 槽1 = 黑
    })
    fmt.Println(out.Status, out.ModuleID) // unique module-gamma

    recheck := plan.Identify([]ringverify.Reading{
        {Seq: 0, Value: ringverify.White},
        {Seq: 1, Unknown: true}, // 关键头未知 -> alpha 与 gamma 都只剩白
    })
    fmt.Println(recheck.Status, recheck.Reason, recheck.Candidates)
    // reread ambiguous_between_modules [module-alpha module-gamma]
}
```

无解示例（周期对称标记，节录自 `TestNoSolution_ShiftedPeriodicMarkersDifferentStops`）：

```go
mods := []ringverify.Module{
    {ID: "PHASE-A", Mark: []ringverify.Bit{0, 0, 1, 1, 0, 0, 1, 1}}, // "00110011"
    {ID: "PHASE-B", Mark: []ringverify.Bit{0, 1, 1, 0, 0, 1, 1, 0}}, // "01100110"，B[x]=A[(x+1) mod 8]
}
heads := make([]ringverify.Head, 8) // 8 个全角度候选头：Index=i、Angle=i、Cost=1
for i := range heads {
    heads[i] = ringverify.Head{Index: i, Angle: i, Cost: 1}
}
lib, _ := ringverify.NewLibrary(mods, heads, 1) // D = {-1, 0, 1}
res, _ := lib.Solve()
// res.Feasible == false
// res.Witness: ModuleA=PHASE-A ModuleB=PHASE-B DevA=0 DevB=-1 RingLevel=true
// 含义：A 在 0 偏差、B 在 -1 偏差时整圈读数完全相同，任何头组合都无法区分。
```

---

## 4. 算法说明

1. **假设展开**：对每只模块 `m` 和每个偏差 `d ∈ D` 预计算在全部候选头（按 `Index` 升序为秩 `r`）上的读数向量 `vec[m][d][r]`。
2. **差异约束**：对每对不同模块 `(m,n)` 与每对停位 `(dA,dB)` 生成一个 64 位掩码 `C`，其第 `r` 位为 1 当且仅当两假设在候选头 `r` 上读数不同。选定子集掩码 `S` 可行 ⇔ 对所有约束 `popcount(S & C) ≥ need`（默认 `need=1`；稳健模式 `need=2`）。
3. **无解判定**：若某约束在全部候选头上的差异位数 `< need`（默认即 `C=0`），则任何子集都不可能满足它，立即返回第一个确定性碰撞见证。单调性保证：全候选头都无法区分的一对，任何子集也无法区分。
4. **精确优化**：对候选头按 `Index` 升序做 include/exclude 分支限界 DFS：
   - 费用剪枝（部分费用已超过当前最优可行费用，费用非负）；
   - 覆盖闭包剪枝（未决头中不足以补足某约束所需差异数）；
   - 先用贪心覆盖得到紧的费用上界；
   - 叶子处按 `(费用升序, 序号列表字典序)` 更新最优。
   结果是**全局精确最优**，不是启发式。最坏复杂度 `O(2^K · P)`（`P = C(M,2)·|D|²`），实际剪枝后很小；`K ≤ 64`。
5. **解码**：把观测按 `Seq` 映射到选定秩；已知坐标逐位比对，未知坐标通配；枚举全部 `(模块, 共享偏差)` 假设，汇总去重模块 ID：一个 → `unique`；零个 → `reread/no_consistent_module`；多个 → `reread/ambiguous` 并给出候选。

---

## 5. 验证范围与实测证据

以下均为本工作区在本机实际执行的结果（命令、断言在 `ringverify_test.go` 中）：

| 验证项 | 对应测试 | 实测结果 |
| --- | --- | --- |
| 任务验收命令 | `go test ./... -count=1` | `ok ringverify`，17 个顶层测试全部 `PASS`（`TestNewLibrary_Validation` 另含 12 个子用例） |
| 竞态 | `go test -race ./... -count=1` | `ok ringverify`（本机实测约 0.6 s） |
| 覆盖率 | `go test ./... -count=1 -cover` | `coverage: 93.9% of statements` |
| 格式 | `gofmt -l .` | 无输出 |
| 正常选头 + 同费序号决胜 | `TestHandCrafted_TieBreakByAngleIndex` | N=4/tol=0 三模块，全费用 1，胜出 `[0 1]`、费用 2（`[0,1]` 是所有可行等费组合 `[0,1]/[0,3]/[1,2]/[2,3]` 中序号字典序最小） |
| 费用优先于序号 | `TestHandCrafted_MinCostOverridesAngleOrder` | 费用 `[100,1,1,100]`，胜出 `[1 2]`、费用 2 |
| 未知头导致重读 + 候选正确 | `TestIdentify_UnknownAtCriticalHeadReturnsReread` | 计划 `[1,2]`；seq1 未知 → 重读，候选 `[A-white C-alt]`；seq2 未知 → 候选 `[B-black C-alt]`；`UnknownSeq` 正确回标 |
| 共享偏差 + 未知交错（全量） | `TestProperty_SharedDeviationAndUnknownInterleaving` | N=8、4 模块、tol=1、8 候选头；解为 `[0 1 6 7]` 费用 6；对 4×3 个 `(模块,偏差)` 全向量识别全部唯一正确；每个选定头逐一置未知，唯一时必为真模块、重读时真模块必在候选中 |
| 非零偏差手工下标观测 | `TestIdentify_HandComputedShiftedReadings` | 测试侧独立计算 `d=-1/0/+1` 的读数并走公开 `Identify`，全部唯一命中 `M1` |
| 周期对称完全相同标记无解 | `TestNoSolution_IdenticalPeriodicMarkers` | `01010101` 对 `01010101`，tol=1，8 全角度头；见证 `(SYM-A,SYM-B,dA=-1,dB=-1)`，`DiffMask=0`、`RingLevel=true`；独立重算一致且 **256 个子集逐一投影均保持碰撞**；暴力预言机亦无可行子集 |
| 周期平移对称 + 不同停位 | `TestNoSolution_ShiftedPeriodicMarkersDifferentStops` | `00110011` 与 `01100110`（后者为前者循环移 1 格），tol=1；见证精确为 `(PHASE-A, PHASE-B, dA=0, dB=-1)`；tol=0 时同数据可解，证明无解由允许偏差范围导致 |
| 候选角度缺失关键区分位 | `TestNoSolution_MissingDiscriminatingAngle` | 全白 vs 仅槽 5 黑，只装角度 0..3；无解见证 `(0,0)`、`RingLevel=false`，并经全部 16 子集复核 |
| 求解器与独立暴力对拍 | `TestSolver_RandomParityWithBruteForce` | 固定种子 300 组随机实例（N 4–8、M 2–4、K 1–9、tol 0–2、随机费用），逐一枚举 `2^K` 子集并用独立签名语义求最优；可行性、胜出掩码、费用、序号决胜全部一致；无解例见证全部通过真实性复核 |
| 一未知稳健模式对拍与安全性 | `TestSolver_RobustRandomParityAndUnknownSafety` | 120 组随机实例与 `need=2` 暴力 oracle 一致；稳健计划在每个模块/偏差/每个选定头未知下 `Identify` 均返回正确唯一模块 |
| 单模块边界 | `TestSingleModule_EmptyCombinationIsOptimal` | 无需区分对象，空组合费用 0，`Identify(nil)` 唯一返回该模块 |
| 协议与防御性输入 | `TestIdentify_ProtocolAndDefensiveCases`、`TestNewLibrary_Validation` | 重复序号/未选头/非法比特/双未知/向量长度错/nil 计划/矛盾观测均返回约定 `Reread` 原因；12 类非法构造与 65 头上限均返回预期错误 |
| 角度换算、确定性、规模冒烟、README 示例 | `TestDegreeSlotHelpers`、`TestSolve_DeterministicAcrossRuns`、`TestSolver_LargerScaleSmoke`、`TestQuickstartExample` | 度数↔槽位边界正确；重复求解掩码/费用稳定；K=16/M=4/N=12/tol=2 解为 `[0 1 2 4 7]` 费用 13（本机约 0.5 ms 量级）；README 最小示例代码同构测试通过 |

测试中所有“无解见证确实无法区分”的断言都不是只看求解器自述：`assertWitnessGenuine` 会 (a) 比对见证读数相等，(b) 用原始标记和见证停位从测试侧重新计算每个候选头读数，(c) 把见证碰撞投影到**每一个**头子集上验证仍相等。

### 未覆盖/已知限制（如实记录）

- 模型把环形标记离散为 `N` 个等宽格子、偏差为整数节距；若实际标记是连续黑白区间且停位偏差为亚节距连续量，应把 `N` 取为足够细的采样分辨率（或在接入真实硬件时扩展连续边界模型）。本库交付的是题面组合语义下的离线精确库，合成数据与测试均在该模型内自洽。
- 选择掩码使用 `uint64`，候选头上限 64；展柜场景的读头数量远小于此。
- 未在真实硬件/真实标记图像上验证；验证数据全部为本地合成的比特环，无任何联网或外部数据。
- `go vet ./...` 在本会话的权限沙箱中需要额外授权、未直接执行；但 `go test` 默认运行了编译器内置的一组 vet 检查且全部通过，`gofmt` 干净。

---

## 6. 安全与合规说明

本库只实现题面规定的防御性身份核验与组合优化判断：输入仅为本地标记/角度/费用数据，不包含任何读取凭据、联网访问、漏洞利用或攻击载荷；未知头、矛盾观测等异常一律走“要求重读”的安全回退，不产生绕过逻辑。
