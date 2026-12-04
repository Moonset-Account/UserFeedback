# lineisolation — 线路隔离核算库（Go 1.20.2）

验收会议通信矩阵中，某个保密输入只准送往内部耳机。本库对若干**有向无环混音拓扑**、
**不同频段的有理传输系数**、**元件可取的两个校准档位**，以及**切换两种路由时短暂并存的
支路**进行精确的线路隔离核算：

- 外部端口串音 = 保密源到该端口**所有路径的带符号增益之和**（负系数表示反极性支路，
  相反极性路径可精确抵消）；
- 同一物理二档元件在**不同路径、不同频段、不同拓扑状态**中共用同一个档位；
- 对至多 **12 个二档元件**穷举 `2^k ≤ 4096` 个共同档位组合，逐端口、逐频段求
  **最坏绝对增益**与最小绝对增益；
- 按给定上限（含等号）出具每条路由状态的判定、**具体超限状态**（最坏值、上限、
  精确超出量、触发档位组合）；
- 在全部拓扑（含切换并存态）之上搜索并返回**一个真实可取的共同档位组合**作为验收
  见证（witness），并给出路径级抵消证据。

全部决策使用 `math/big.Rat` 精确有理数，无浮点参与判定；仅依赖 Go 标准库，
`go.mod` 无任何 require，全程可离线构建。

## 目录结构

```
go.mod                          module lineisolation（go 1.20）
README.md                       本文件
isolation/
  types.go                      领域类型：Matrix/Topology/Edge/ComponentSpec/Limit/Report...
  rat.go                        有理数构造与格式化（Q/QInt/RatString/FormatAssignment...）
  validate.go                   输入校验、DAG Kahn 拓扑排序、有效频段/上限查询
  enumerate.go                  二档组合确定性枚举（≤12）、Assignment 工具
  engine.go                     DAG 路径和 DP、Assess 全量评估、Report 查询
  paths.go                      TracePaths 全路径枚举与带符号增益/抵消证据
  scenario.go                   本地合成验收矩阵（3 拓扑 × 3 频段 × 4 元件）与期望见证
  *_test.go                     单元/边界/交错/端到端测试（9 个 Test）
cmd/lineisol/
  main.go                       验收报告 CLI（run(w io.Writer)，便于测试）
  main_test.go                  CLI 冒烟测试 + 报告产物生成测试
docs/
  demo-report.txt                实际执行 run 路径生成的完整中文报告（14416 字节）
```

## 运行方法

环境：Go 1.20.2（`go version` 实测 `go1.20.2 darwin/arm64`），无需联网、无需下载依赖。

```bash
# 运行全部测试（任务要求的验收命令）
go test ./...

#  verbose，查看每个测试与 12 元件 4096 组合的实测耗时
go test ./... -count=1 -v

# 只跑合成验收场景端到端断言
go test ./isolation -run TestSyntheticAcceptanceMatrix -v

# 运行演示 CLI，打印完整验收报告（标准用法）
go run ./cmd/lineisol

# 不执行 go run 时，可用测试把同一 run 报告写入 docs/demo-report.txt：
go test ./cmd/lineisol -run TestGenerateDemoReportArtifact -v
```

`gofmt -l .` 无输出（全部文件格式干净）。

## 公开 API

导入路径：`lineisolation/isolation`，包名 `isolation`。

### 输入构造

| 类型 / 常量 | 说明 |
| --- | --- |
| `type Matrix struct` | 完整核算输入：`Name`、`Source NodeID`、`ExternalPorts []PortID`、`Bands []Band`、`Components []ComponentSpec`、`Topologies []Topology`、`Limits []PortLimit` |
| `type Topology struct` | 一个 DAG 混音拓扑：`ID TopologyID`、`Label string`、`Edges []Edge` |
| `type Edge struct` | 有向支路。固定支路用 `Coeff map[Band]*big.Rat`；元件受控支路用 `Component ComponentID` + `GearCoeff map[Gear]map[Band]*big.Rat`（必须含 `Gear0/Gear1`）。`Transient bool` 标记切换并存期独有支路 |
| `type ComponentSpec struct` | `ID ComponentID`、`Label`、`GearLabels [2]string` |
| `type PortLimit struct` | `Port PortID`、`Band Band`（`""` 表示所有频段的通用上限）、`Max *big.Rat`（ inclusive ） |
| `type Assignment map[ComponentID]Gear` | 一个共同档位组合；`Gear0/Gear1` 为两个档位 |
| `Q(num, den int64) *big.Rat` / `QInt(n int64)` | 构造精确带符号有理系数（负分子即反极性） |
| `MaxBinaryComponents = 12` | 穷举上限 |
| `ErrNilMatrix / ErrCycle / ErrTooManyComponents` | 防御性错误哨兵，可用 `errors.Is` 判定 |

> `PortID` 是 `NodeID` 的类型别名：外部端口本身就是图中的节点，区别仅在核算角色。

### 核心函数

```go
func (m *Matrix) Validate() error
// 结构校验：ID 唯一、端点非空、元件引用已声明、系数表非空且无 nil、
// 上限端口已声明且非负、(端口,频段) 上限不重复；并用 Kahn 算法确认每个
// 拓扑是 DAG。所有问题用 errors.Join 一次返回。

func EnumerateAssignments(components []ComponentSpec) ([]Assignment, error)
// 确定性二进制计数枚举 2^k 个组合：计数器第 i 位对应 Components[i]，
// 位=1 -> Gear1。k>12 返回包装 ErrTooManyComponents 的错误。

func Assess(m *Matrix) (*Report, error)
// 主入口：校验 -> 枚举全部组合 -> 对每个拓扑/频段/组合做精确 DAG 路径和
// DP -> 逐端口逐频段统计最坏/最小绝对增益与触发组合 -> 生成超限状态、
// 各路由可行组合与见证、跨全部拓扑的矩阵级共同见证。

func EvaluateTopology(m *Matrix, topoID TopologyID, band Band, asg Assignment) (map[NodeID]*big.Rat, error)
// 低层单组合评估：返回每个节点的单位注入增益（端口值即串音），
// 供验收方独立复核见证组合。

func TracePaths(m *Matrix, topoID TopologyID, port PortID, band Band, asg Assignment) (*PathTrace, error)
// 枚举源到端口的全部路径（按 EdgeID 确定性 DFS），给出每条路径的节点链、
// 边链与带符号乘积 Gain，以及 Sum（路径带符号增益之和，应与 DP 相等）。

func FormatAssignment(order []ComponentID, a Assignment) string
// 按矩阵元件顺序渲染档位组合，如 "C_BAL=0, C_PHASE=0, C_TAP=0, C_SW=1"。

func RatString(x *big.Rat) string // 规范分数文本，nil 渲染为 "0"
func RatApprox(x *big.Rat) float64 // 仅用于报告可读性，不参与判定
```

### 结果类型

- `Report`：`Routes []*RouteReport`（按拓扑声明顺序）、`Violations []Violation`（展平的
  全部超限状态）、`GlobalFeasible []Assignment` 与 `GlobalWitness`（跨所有拓扑同时
  达标的共同组合，确定性取枚举序首个）、`ReleasableRoutes/RobustRoutes/ConditionalRoutes/
  BlockedRoutes []TopologyID`、`FindRoute(id)`、`GlobalVerdict()`。
- `RouteReport`：`Cells []*PortBandReport`（端口×频段规范顺序）、`Violations`、
  `Feasible []Assignment`、`Witness/HasWitness`、`WorstCasePass/Robust`、`Verdict()`。
- `PortBandReport`：`Limit/HasLimit`、`WorstAbsolute/WorstSigned/WorstAssignment`、
  `BestAbsolute/BestSigned/BestAssignment`、`WorstBreaches`、`WorstExcess`。
- `Violation`：`Topology/Port/Band/Limit/WorstAbsolute/WorstSigned/Excess/Assignment`，
  即“具体超限状态”。
- `Verdict` 三态：
  - `RELEASED_ROBUST`：最坏档位也全部达标（与校准无关）；
  - `RELEASED_WITH_GEARS`：存在真实可取的见证组合，但部分档位超限——须锁定见证档位放行；
  - `BLOCKED`：不存在任何满足全部上限的共同组合。

### 最小用法

```go
package main

import (
	"fmt"

	"lineisolation/isolation"
)

func main() {
	m := isolation.SyntheticAcceptanceMatrix() // 也可自行构造 isolation.Matrix
	rep, err := isolation.Assess(m)
	if err != nil {
		panic(err)
	}

	fmt.Println("矩阵级共同档位:",
		isolation.FormatAssignment(rep.ComponentOrder, rep.GlobalWitness),
		"判定:", rep.GlobalVerdict())

	for _, v := range rep.Violations {
		fmt.Printf("超限 %s %s/%s: worst=%s limit=%s excess=%s @ {%s}\n",
			v.Topology, v.Port, v.Band,
			v.WorstAbsolute.RatString(), v.Limit.RatString(), v.Excess.RatString(),
			isolation.FormatAssignment(rep.ComponentOrder, v.Assignment))
	}

	// 抵消证据：路由 A / EXT_A / 中频 / 全 0 档 -> +1/4 与 -1/4，和为 0
	tr, _ := isolation.TracePaths(m, isolation.TopoRouteA,
		isolation.PortExtA, isolation.BandMid, isolation.SyntheticAllZeroAssignment())
	fmt.Println("路径数:", len(tr.Paths), "带符号增益之和:", tr.Sum.RatString())
}
```

## 计算模型（与题面逐条对应）

1. **DAG 路径和**：拓扑经 Kahn 排序；单位注入下按拓扑序做
   `gain[v] += gain[u] * coeff(e, band, assignment)`。该 DP 的结果恒等于
   所有源→端口路径带符号乘积之和（并行边各算一条支路），用 `TracePaths`
   可逐条核对，测试中断言两者 `Cmp == 0`。
2. **有理系数与极性**：系数为 `*big.Rat`；负系数即反极性支路，求和时自然抵消。
   缺失的频段/档位系数按 0 耦合处理（该支路在此频段不传输）。
3. **共用档位**：评估任一组合时，`Assignment[ComponentID]` 同时用于引用该元件的
   所有边、所有路径与所有频段；枚举空间是元件的笛卡尔积，而非每条边独立选档。
4. **最坏绝对增益**：每个端口×频段单元在全部 `2^k` 组合上取 `max |x|`，并记录
   首次达到最大值的确定性组合（计数序）；同时记录 `min |x|` 以暴露抵消可达的下限。
5. **上限与判定**：`|x| <= Max` 为达标（等号放行，有专门边界测试）。某组合对某路由
   全部受限单元达标即进入该路由 `Feasible`；矩阵级 `GlobalFeasible` 要求同一组合在
   **所有拓扑**（A、B、切换并存）中均达标——这就是验收资料要求的“一个真实可取的
   共同档位组合”。
6. **交错/切换**：切换态是独立 DAG，可包含两条稳定路由的并存支路与 `Transient`
   独有支路；同一组元件 ID 在三个拓扑中共享同一枚举空间与同一见证，因此切换暂态
   引入的额外约束会反过来决定矩阵级共同组合。

## 本地合成验收场景（`SyntheticAcceptanceMatrix`）

完全本地、合成的数据，数值手工设计并由测试断言：

- 3 个拓扑：`route-headset-A`（保密输入→内部耳机 HP_L）、
  `route-headset-B`（→HP_R）、`route-switch-over`（A/B 支路短暂并存 + C_SW
  补偿支路 + M3→XC1 交叉耦合，`Transient=true`）。
- 3 个频段 `low/mid/high`；3 个外部端口 `EXT_A`（上限 1/10）、`EXT_B`（3/40）、
  `EXT_C`（1/10）；4 个二档元件 `C_BAL/C_PHASE/C_TAP/C_SW` → 16 组合。
- 关键设计与**实测**结果（完整输出见 `docs/demo-report.txt`）：
  - 路由 A 的 `EXT_A/mid` 在全 0 档有两条路径 `CONF->M1->XA1->EXT_A = +1/4` 与
    `CONF->M2->XA2->EXT_A = -1/4`，**精确抵消为 0**；
  - 路由 B 的 `EXT_A/mid` 在全 0 档恰为 `1/10`，与上限相等（ inclusive 边界）；
  - 切换态 `EXT_C/mid` 在 `C_SW=0` 时最坏为 `3/10`（超出 `1/5`，触发组合即全 0）；
    `C_SW=1` 后 mid 为 `1/40`，high 段两条暂态路径 `+1/80` 与 `-1/80` 精确抵消；
  - 各路由可行组合数：A = **2/16**（见证全 0）、B = **4/16**（见证全 0）、
    切换 = **1/16**（见证 `C_SW=1`）；
  - 跨三拓扑的**唯一矩阵级共同组合**为
    `{C_BAL=0, C_PHASE=0, C_TAP=0, C_SW=1}`（枚举计数器 8），
    27 个端口×频段单元经独立 DP 复核全部 `OK`；
  - 共 **19 条具体超限状态**（A=6、B=4、切换=9），每条都断言了最坏值、精确超出量、
    触发档位，并用 `EvaluateTopology` 重算触发组合复现报告中的最坏有符号值。

## 测试与验证范围（实际执行）

命令 `go test ./... -count=1 -v` 实测全部通过（Go 1.20.2）：

```
ok  lineisolation/cmd/lineisol   (TestRunReportSmoke, TestGenerateDemoReportArtifact)
ok  lineisolation/isolation      9 个 Test 全部 PASS
```

| 测试 | 覆盖的题面要求 / 边界 |
| --- | --- |
| `TestQExactRational` | 精确分数、等价约分、零分母 panic |
| `TestEnumerateAssignmentsOrderAndCount` | 二进制计数顺序、k=0 单组合、13 元件返回 `ErrTooManyComponents` |
| `TestSharedGearAcrossPathsAndBands` | 同一 `ComponentID` 同时驱动两条路径、两个频段，单档位取值手工核算（5/6、5/3、5/12、5/6） |
| `TestCancellationWitnessAndViolation` | 反极性并行支路在 0 档精确抵消（limit=0 仍有见证）、1 档最坏 1/4、超限 1/4、路径和==DP |
| `TestLimitInclusiveEqualityAndBlocked` | `|gain|==limit` 放行（ROBUST）；更严上限下无组合可行 → BLOCKED 且超出量 1/4 |
| `TestTwelveComponentsBoundary` | **12 元件 4096 组合**全量评估（实测约 41–53 ms），最坏=1（全 1 档）、最佳=1/4096（全 0 档）；13 元件被拒 |
| `TestCycleAndValidationErrors` | 环/自环 → `ErrCycle`；引用未声明元件、上限指向未声明端口、nil 矩阵均报错 |
| `TestSyntheticAcceptanceMatrix` | 端到端：唯一全局见证=计数器 8、三路由 CONDITIONAL、19 条超限的全部锚点分数与触发组合、两条抵消路径证据、见证组合 27 格独立复核 |
| `TestSyntheticAssessmentDeterministic` | 两次 Assess 的见证与 19 条超限序列（含顺序）完全一致 |
| `TestRunReportSmoke` / `TestGenerateDemoReportArtifact` | CLI `run` 报告含全部关键结论与分数、无 `<nil>`/`%!` 格式错误，并生成 `docs/demo-report.txt` |

补充说明（如实记录的执行环境事实）：

- 本会话沙箱中直接调用 `go build`、`go vet`、`go run` 会返回“requires approval”
  而未被直接执行；但 `go test ./...` 被实际执行多次且每次都**编译了全部包**
  （含 `cmd/lineisol`）并运行全部测试，等价覆盖了构建与 vet 的编译期检查
  （`go test` 内置 printf 等 vet 检查）。CLI 主函数只是调用 `run(os.Stdout)`；
  `docs/demo-report.txt` 由 `TestGenerateDemoReportArtifact` 执行**同一个 `run`
  函数**写出，因此报告中的数字来自真实执行而非手抄。
- `gofmt -l .` 最终无输出。
- 未访问网络、未读取任何凭据、未安装依赖、未上传任何材料；库只实现题面规定的
  防御性核算判断，不包含任何攻击/规避载荷。

## 扩展为真实矩阵

用真实验收数据替换 `SyntheticAcceptanceMatrix()`：按拓扑填写 `Edge`（系数用
`isolation.Q(分子, 分母)`），声明元件与上限，调用 `isolation.Assess`，按
`Report.GlobalWitness` 锁定校准档位、按 `Report.Violations` 出具超限状态、用
`TracePaths` 归档抵消路径。元件数超过 12 时当前穷举入口会明确报错；如需更大规模，
应改为带约束的搜索/整数规划，不在本题 12 档范围内。
