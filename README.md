# adpcmseam — 自适应差分码接缝连续性鉴定（Go 1.20.2，纯标准库）

本题要求判断两段自适应差分码能否在声称的接缝处连续解码，并输出：

- 所有可行的接缝状态（以**区间**形式保留饱和合并后的结果与**不连续的可能区间**）；
- 每个接缝区间/每个具体接缝点都关联**一条能重放两段、且满足全部带误差旁证的起始状态**；
- 当加入新的采样旁证后，能指出**是哪一条新增旁证**使原本成立的接缝被排除。

## 0. 规格来源的诚实说明

本次任务的独立工作区在开始时只有一个空的 git 快照，**没有随题附带的规则表文件**。题面给出的编码顺序——

> 每个码先按当前步长索引更新整数采样值并饱和，再按表更新步长索引并截断

——与业界标准的 **IMA/DVI ADPCM（4-bit ADPCM）** 解码过程逐字对应，因此本实现：

1. 内置规范 IMA/DVI 规则作为默认 `Rule`（89 项步长表、16 项索引增量表、采样饱和 `[-32768,32767]`、索引截断 `[0,88]`，重建公式与标准一致）；
2. 把 `StepTable`、`IndexDelta`、饱和/截断边界全部做成导出字段，若鉴定案确实随附了另一套表，只需构造自定义 `adpcmseam.Rule` 传入 `Request.Rule`，分析引擎与归因逻辑完全复用。

全部验证只使用本地合成输入与离线普通功能测试；不读取凭据、不联网、不访问真实设备/账户、不安装任何依赖（`go.mod` 无 require）。

## 1. 编码规则（默认 IMA/DVI，顺序严格按题面）

对一个 4-bit 码 `code ∈ [0,15]` 与当前状态 `(sample, index)`：

**第一阶段——用“当前”索引更新采样并饱和：**

```
step = StepTable[index]
mag  = (step >> 3)
     + (code & 0x4 != 0 ? step      : 0)
     + (code & 0x2 != 0 ? step >> 1 : 0)
     + (code & 0x1 != 0 ? step >> 2 : 0)
delta = (code & 0x8 != 0) ? -mag : mag
sample' = clamp(int64(sample) + delta, SampleMin, SampleMax)
```

**第二阶段——按表更新索引并截断：**

```
index' = clamp(index + IndexDelta[code], IndexMin, IndexMax)
```

关键顺序保证：第一阶段使用的是更新前的旧索引；第二阶段才改索引。`rule_test.go` 中用手工向量钉死了这一点（例如起始 `(sample=0,index=0)` 连续两个码 `4`：路径为 `(0,0) → (7,2) → (17,4)`，第二个码必须使用 `StepTable[2]=9` 而非 `StepTable[0]=7`）。

所有中间运算走 `int64`，再截断回 `int32` 边界，不会溢出。

## 2. 时间线与旁证坐标

统一时间线坐标 `t` = 已应用的码数：

- `t=0`：第一段的起始状态（起始采样范围约束在此）；
- `t=len(First.Codes)`：**声称接缝**，即第一段末状态、第二段入口状态（二者是同一个 `State`，连续解码天然不重置）；
- `t=len(First.Codes)+len(Second.Codes)`：第二段最后一个码之后。

`Witness{ID, At, Value, Error}` 表示位置 `At` 的解码采样必须落在 `[Value-Error, Value+Error]`。提供了坐标辅助函数：

```go
adpcmseam.PositionInitial()                                   // 0
adpcmseam.PositionAfterFirstCode(codeIndexWithinFirst)         // codeIndex+1
adpcmseam.PositionAtSeam(firstCodeCount)                       // firstCodeCount
adpcmseam.PositionAfterSecondCode(firstCodeCount, codeIndex)    // firstCodeCount+codeIndex+1
```

旁证切片可以按任意顺序给出（测试覆盖乱序与接缝前后交错），结果与输入顺序无关。另有 `NibblesFromBytes(data, highNibbleFirst)` 用于把打包的字节流拆成码序列。

## 3. 求解算法（精确区间传播，非暴力枚举）

对每个候选起始索引 `i0`（`Start.Index` 非空时只算它；为 `nil` 时枚举 `0..88` 全部 89 个）：

1. **索引轨迹与采样偏移与起始采样无关**：索引更新只依赖码序列和 `i0`，故可预先算出每个码位置的带符号偏移 `c_t` 和确定性索引轨迹。
2. 每个采样转移都是 `x_{t+1} = clamp(x_t + c_t, A, B)`——单调、斜率仅 0/1、带饱和平台。
3. 把起始范围与所有旁证误差带作为各时间点的区间约束 `C_t`，从时间线末端做**反向精确原像传播**：对输出带 `[lo,hi]` 求 `clamp(x+c,A,B) ∈ [lo,hi]` 的前驱区间，再与 `C_t` 相交。一遍反向递推得到的 `C_0` 就是满足全部旁证的**精确起始采样区间**（空则该索引不可行）。
4. 把该起始区间沿第一段正向映射到接缝，端点映射即得到精确的接缝采样区间（整数像无空洞）。
5. 汇总所有可行轨迹，按接缝索引分组；对区间按左端点排序，**仅合并重叠或相邻整数区间**，真实缺口（`next.lo > cur.hi+1`）保留为独立 `SeamRange`。同一接缝索引因此可能输出多个分离区间（不同起始索引轨迹因饱和/步长差异分叉）。
6. 每个区间取可行起点下端点作为代表 `Witness`，用 `Replay` 重放**两段完整码序列**并调用 `VerifyWitnesses` 逐条核对旁证，只有通过才写入报告。
7. 点级关联：`Report.WitnessForSeam(sample, index)` 在覆盖该点的轨迹起始区间上对单调前缀映射做二分查找，再完整重放+校验；`Report.EachSeamState` 流式遍历区间内每个具体接缝点并给出已验证起点；`CountSeamStates` 给出具体状态总数。

饱和合并由此被精确建模：例如起始范围 `[32700,32767]`、索引 88、码 `4` 时，68 个不同起值全部饱和到接缝 `(32767,88)`，报告为一个退化区间，但 `StartLo/StartHi` 仍保留完整的可能起值范围。

## 4. 公开 API

包名 `adpcmseam`，导入路径 `adpcmseam`（模块名即此，无外部依赖）。

### 规则与解码

```go
r := adpcmseam.DefaultRule() // 规范 IMA/DVI 规则（返回可改的独立副本）
// 规则表不一致时 Analyze/Replay 会返回校验错误（StepTable 长度、IndexDelta 长度等）。

r.ApplySample(sample, index, code) // 第一阶段：用当前索引更新采样并饱和，返回 int32
r.ApplyIndex(index, code)         // 第二阶段：IndexDelta 表更新并截断，返回 int
r.Offset(code, index)             // 该码在当前索引下的带符号采样增量（int64）
r.Apply(state, code)               // 按规定顺序执行一个码，返回新 State

path, err := adpcmseam.Replay(r, codes, start)          // path[t] = 应用 t 个码后的状态
err = adpcmseam.VerifyWitnesses(path, witnesses)         // 逐条核对误差旁证
codes := adpcmseam.NibblesFromBytes(packedBytes, true)   // 打包字节 -> 码序列（高/低半字节顺序可选）
```

### 接缝分析

```go
idx := 0
req := adpcmseam.Request{
    Rule:   adpcmseam.DefaultRule(),     // nil 也会取默认规则
    First:  adpcmseam.Segment{Name: "exhibit-A", Codes: []int{12}},
    Second: adpcmseam.Segment{Name: "exhibit-B", Codes: []int{4}},
    Start: adpcmseam.StartSpec{
        SampleLo: -2, SampleHi: 2,
        Index:    &idx,                  // nil => 枚举全部合法起始索引
    },
    Witnesses: []adpcmseam.Witness{
        {ID: "w-seam", At: adpcmseam.PositionAtSeam(1), Value: -7, Error: 2},
        {ID: "w-post", At: adpcmseam.PositionAfterSecondCode(1, 0), Value: 3, Error: 2},
    },
}
rep, err := adpcmseam.Analyze(req)

rep.Feasible()                 // 是否存在可行接缝
rep.Ranges                     // []SeamRange：保留缺口的可行接缝区间（按 Index,Lo 排序）
rep.Trajectories               // 每个候选起始索引的详细求解（可行起始区间/接缝区间/代表起点）
rep.CountSeamStates()          // 区间宽度求和 = 具体 (sample,index) 接缝状态数

st, ok := rep.WitnessForSeam(sample int32, index int) // 任意具体接缝点 -> 可重放起点
rep.EachSeamState(func(p adpcmseam.SeamPoint) bool {   // 流式枚举所有接缝点及其关联起点
    _ = p.Seam; _ = p.Start
    return true
})
```

`SeamRange` 关键字段：`Index`（接缝索引）、`SampleLo/SampleHi`（可行接缝采样闭区间）、`Witness StartState`（一条可重放两段的起点）、`Seam State`（该起点实际产生的接缝状态）、`StartLo/StartHi`（该轨迹精确可行起值区间）。

### 新增旁证的排除归因

```go
after, ex, err := adpcmseam.ExplainAdditions(baseReq, []adpcmseam.Witness{newWitness})
ex.After                        // 加入全部新增旁证后的报告
ex.Removed                      // []RemovedInterval：消失/收缩的接缝片段
// 每段含 Index/Lo/Hi、Causes []Witness（单独加入即排除该片段的新增旁证）、
// CauseIDs、CombinedOnly（需多条共同作用）、Detail（中文归因说明）
fmt.Print(ex.Text())            // 可直接写入鉴定意见的中文说明

diff := adpcmseam.DiffReports(beforeRep, afterRep) // 纯结构差：被删除的区间片段
```

归因口径：对每个被移除片段 Q，把基准旁证与**每一条**新增旁证单独组合后重新分析；若该单条证据使 Q 在同接缝索引下无任何重叠可行区间，则它被记为 Q 的 `Cause`（题面所问“哪一条新增旁证”）。若没有任何单条能完全排除、但全部加入后 Q 消失，则如实标记 `CombinedOnly=true` 并说明是多证据共同约束——测试同时覆盖了“单条决定性排除”“精确旁证使区间收缩”“两条互斥精确旁证共同排除（各自仍可行）”三种情形。

### 命令行

```bash
go run ./cmd/seamcheck                         # 内置合成鉴定演示（场景一排除归因 + 场景二不连续区间）
go run ./cmd/seamcheck -case cmd/seamcheck/testdata/case.json
```

JSON case 格式见 `cmd/seamcheck/testdata/case.json`（字段与上述 Go 结构的 json tag 一致；`start.index` 用 `null` 表示索引未知；`added` 非空时输出排除归因）。CLI 的 `run(args, stdout)` 入口由 `cmd/seamcheck/main_test.go` 在进程内直接断言。

## 5. 运行方法与实测验证

环境：macOS arm64，`go version go1.20.2 darwin/arm64`（与要求一致）；仅标准库。

实际执行并通过的命令（完整日志见仓库内 `verification.log`）：

```bash
go test ./...                       # 两个包全部通过
go test -count=1 -v ./...           # 23 个顶层测试、0 失败（含全部子测试与 300 组暴力先知对照）
gofmt -l .                          # 无输出（格式干净）
```

测试覆盖与断言证据（均为本地合成数据）：

| 测试文件 | 覆盖内容 |
|---|---|
| `rule_test.go` | 89 项步长表/16 项索引表与规范一致且返回独立副本；16 个码在 index=0 的手工向量；**先采样后索引的顺序**（`[4,4]` 路径 `(0,0)→(7,2)→(17,4)`）；正负饱和、索引上下截断、code0/8 在 index=88 的 `step>>3` 基项与 88→87；非法码/坏规则报错；nibble 高低位拆包 |
| `analyze_test.go` | 手工两码接缝全区间 `index=2 [-9,-5]`、代表起点 `(-2,0)`、5 个具体点逐一重放+校验；`WitnessForSeam(-8,2)=(-1,0)`；68 个起值饱和合并为单点 `(32767,88)` 且保留起值区间；**索引缺省时 89 条轨迹产生大量分离区间**，精确断言 `index=2 [-9,-5]`、`index=88 [-30473,-30469]`、`index=88 [-32768,-32768]` 两个同索引分离片段及间隙，且全部约 400 个枚举点都有关联起点并通过旁证校验；旁证乱序结果一致；7 类输入校验错误；空段边界 |
| `exclude_test.go` | 矛盾新旁证 `w-new-post`（At=2, 100±1）单独排除整个 `[-9,-5]` 且归因点名；精确旁证 `value=2,error=0` 把接缝收缩为单点 `-8` 且 `DiffReports` 给出 `[-9,-9]` 与 `[-7,-5]` 两个移除片段；收缩证据+致命证据同时加入时把最终排除归于 `w-kill`；两条互斥精确旁证共同排除但各自可行 → `CombinedOnly`；冗余宽旁证不改变结论 |
| `synthetic_test.go` | 固定种子 `20261207` 的 **30 组随机码对**（段长 1..6、随机码、真实起点采样 `[-1000,1000]`、索引 0..88），从真实重放路径派生交错位置（含起点/接缝/末端与随机侧位）的误差旁证，断言真接缝必在报告中、每个枚举点关联起点可完整重放并满足证据、`WitnessForSeam` 命中真接缝；另一个端到端剧情测试断言新矛盾旁证触发并命名排除 |
| `oracle_test.go` | **暴力枚举独立先知**：固定种子的 300 组随机短码 + 随机误差带（含矛盾带），对小起始范围逐整数直接 `Replay+VerifyWitnesses`，与区间传播结果逐项比对——可行起点区间端点/无空洞、接缝像区间端点/无空洞、空结果一致，且每个暴力接缝点都能经公开 `WitnessForSeam` 找到可校验起点 |
| `cmd/seamcheck/main_test.go` | 进程内运行内置 demo 与 `testdata/case.json`，断言输出含可行区间表、`w-new-post`、`被排除/收缩的接缝片段 2 段`、`[-9,-9]`、`[-7,-5]`、不连续地标 `[-32768,-32768]`；缺文件返回码 1；`-h` 返回 0 |

实测结果摘要（`verification.log`，耗时随机器变化）：

```
--- 23 个顶层测试全部 --- PASS，--- FAIL 计数 0
ok  adpcmseam                    0.269s
ok  adpcmseam/cmd/seamcheck      0.259s
```

复核说明（如实记录）：本会话的命令授权策略只放行 `go test` 类命令，`go build`/`go run`/`go vet`/`go env` 的直接调用返回了“需要批准”而未执行；因此 `go run ./cmd/seamcheck` 的进程级启动未由我直接跑过，但 `go test ./...` 会编译 `cmd/seamcheck` 包，且其测试直接调用 CLI 的同一 `run(args, stdout)` 入口（含内置 demo 与 JSON 文件加载路径）并对输出文本做了断言，`main()` 仅为 `os.Exit(run(os.Args[1:], os.Stdout))` 薄封装。所有算法结论均有上面列出的实际执行与断言支撑，而非仅设计推断。

## 6. 目录结构

```
go.mod                         # module adpcmseam, go 1.20, 无依赖
rule.go                        # Rule、规范 IMA 表、两阶段 Apply/Offset
decode.go                      # State/Segment/Witness、时间线坐标、Replay、VerifyWitnesses、nibble 拆包
analyze.go                     # Request/Report/SeamRange、反向区间传播、合并、点级关联
exclude.go                     # DiffReports、ExplainAdditions、中文归因 Text
rule_test.go / analyze_test.go / exclude_test.go / synthetic_test.go / oracle_test.go
cmd/seamcheck/main.go          # 离线 CLI（内置合成 demo + -case JSON）
cmd/seamcheck/main_test.go
cmd/seamcheck/testdata/case.json
verification.log               # 最近一次 `go test -count=1 -v ./...` 完整日志
README.md
```

## 7. 边界与使用注意

- 默认采样域是 16-bit 预测器域 `[-32768,32767]`；若案面规则使用其他整数位宽，构造自定义 `Rule` 并保证 `StepTable` 长度等于索引跨度、`IndexDelta` 长度为 16（重建公式按 4-bit nibble 位布局）。
- 区间传播是**精确**的（整数闭区间、int64 中间运算），不依赖采样枚举；`EachSeamState` 为按需流式枚举，在起始范围极大且无约束时具体状态数最多约 89×65536，应优先使用区间报告或 `WitnessForSeam` 定点查询。
- 本工具只实现题面规定的防御性/鉴定性判断（约束求解与证据归因），不含任何编码攻击、漏洞利用或规避载荷；所有数据均为本地合成。
