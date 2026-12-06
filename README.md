# blockshrink — 块卷尾部缩容规划与回放模块

用 Go 1.20.2 实现的纯离线、无第三方依赖的缩容规划（shrink compaction
planning）与回放（replay）库。它面向如下场景：

> 块卷的高地址尾部需要下线，但保留前缀 `[0, P)` 内的空闲块分散在多个已分配
> 区段之间；部分物理底块被主卷与多个快照共同引用。模块输入物理块→逻辑区段
> 映射、不可移动的固定元数据、要保留的物理前缀长度和可用中转块数，产出有序
> 可执行步骤、每步可回收块，并支持在任一步的映射切换前后中断、验证全部逻辑
> 读值。

所有数据均为本地合成数据，不接触真实设备、账户或外部系统；模块只实现题面
要求的防御性规划与安全判断，不包含任何攻击/利用/绕过载荷。

## 1. 物理与逻辑模型

| 概念 | 类型/字段 | 含义 |
| --- | --- | --- |
| 物理块 | `BlockID int64` | 物理块地址，卷范围 `[0, TotalBlocks)` |
| 连续区间 | `BlockRange{Start, Length}` | 半开区间 `[Start, Start+Length)` |
| 保留前缀 | `Request.PrefixLength = P` | 最终所有存活数据与固定元数据必须位于 `[0,P)`；尾部 `[P,N)` 待下线 |
| 中转块 | `Request.TransitBlocks = K` | 额外的连续中转池 `[N, N+K)`，用于打破碎片依赖的中间跳搬 |
| 固定元数据 | `Request.Fixed []BlockID`、`Request.FixedRanges` | 钉住、不可移动、不可作为复制目标的块 |
| 逻辑区段 | `Request.Segments []Segment` | `{View, Logical, Length, Phys}`：某逻辑视图（主卷或快照）中一段连续逻辑块到一段连续物理运行的映射 |
| 规范运行 | `Plan.Runs []RunInfo` | 物理 `(Phys,Length)` 完全相同的区段归并为一个 `Run`；其 `Refs` 是全部共同引用它的逻辑区段 |

关键语义：

- **共享即同运行**：不同视图（含快照）中物理区间完全相同的区段属于同一个
  `Run`。规划只复制一次该连续运行；该步的 `Step.Switch` 包含该运行的全部
  引用，提交时一次性把所有视图的映射原子切到同一新位置——搬迁后共享关系
  保持（新位置引用计数 = 引用区段数）。
- **一步两阶段**：`Copy` 把一段连续数据复制到当前完全空闲的目标；此时源
  仍被映射、保持不动。`Commit` 做原子映射切换（回放器中是一次运行位置
  状态迁移，所有引用经同一运行位置派生）。切换后旧区间不再被任何逻辑视图
  引用，即该步 `Step.Reclaim` 报告的可回收块。
- **复制安全前置**：目标块不得被任何当前映射或固定元数据引用；源/目标必须
  等长且不重叠；源块必须有可读镜像。违规的 `Copy` 直接返回错误且不改变
  回放阶段状态。
- **可中断验证**：`RunUntil(step, phase)` 可在任意一步的
  `PhaseAfterCopy`（复制完成、切换前）或 `PhaseAfterCommit`（切换后）
  暂停并返回完整 `VerifyReport`；也可以手动逐步调用 `Copy/Commit`，或用
  `Replayer.Run(Hooks)` 配合 `ErrInterrupt` 钩子暂停。

## 2. 公开 API 速览

```go
import "blockshrink"

// 1) 规划：不可行时返回 *blockshrink.PlanError（Code 为稳定原因码）
plan, err := blockshrink.NewPlan(req)

// 2) 回放引擎（用请求中的合成数据初始化，golden 为各运行的规范载荷）
rp, err := blockshrink.NewReplayer(req, plan)

// 3a) 一键执行并校验
report, err := rp.RunAll()

// 3b) 或在任意一步的切换前后中断并校验
repCopy, err := rp.RunUntil(stepIndex, blockshrink.PhaseAfterCopy) // 切换前
repCommit, err := rp.RunUntil(stepIndex, blockshrink.PhaseAfterCommit) // 切换后

// 3c) 或手动驱动
_ = rp.Copy(&plan.Steps[i])
rep, _ := rp.Verify()   // 任意时刻校验全部逻辑读
_ = rp.Commit(&plan.Steps[i])
```

也可以使用一次性便捷函数：

```go
plan, report, err := blockshrink.PlanAndReplay(req)
```

主要导出符号：

- 规划：`NewPlan(Request) (*Plan, error)`、`PlanAndReplay(Request) (*Plan, *VerifyReport, error)`
- 类型：`Request`、`Segment`、`BlockID`、`BlockRange`、`Plan`、`RunInfo`、
  `MappingRef`、`Step`、`PlanError`、`VerifyReport`、`ReadFailure`、
  `Hooks`、`InterruptError`、`Phase`
- 原因码：`ReasonInvalidInput`、`ReasonFixedInTail`、
  `ReasonInsufficientSpace`、`ReasonRunTooLargeForPrefixSegment`、
  `ReasonNoContiguousPlacement`、`ReasonNoMoveSpace`
- 中断相位：`PhaseAfterCopy`、`PhaseAfterCommit`；钩子哨兵 `ErrInterrupt`
- 回放器方法：`NewReplayer`、`Copy`、`Commit`、`RunAll`、`Run`、
  `RunUntil`、`Verify`、`ReferenceCount`、`IsReferenced`、
  `CurrentLocation`、`CopyCount`、`CopyRecords`、`CommittedCount`、
  `Phase`、`NextStep`
- 回收查询：`Step.ReclaimBlockIDs()`、`Plan.ReclaimableBlocksAfterStep(i)`、
  `Plan.AllReclaimable()`；`Step.Reclaim` 为 `[]BlockRange`

`*PlanError` 同时给出机器可读 `Code`、可读 `Message`、结构化数字字段
（`FixedTail`、`NeedBlocks`、`HaveBlocks`）与 `Details` 诊断 map。

## 3. 规划算法与“明确原因”

`NewPlan` 按以下顺序判定，任何硬约束不满足都返回带原因的 `*PlanError`，
不返回半成品步骤：

1. **输入归一化与校验**：前缀/卷长/块长合法；同一视图逻辑区间不重叠；
   物理区间不得部分重叠（完全相同者归并为共享运行）；固定块不得与映射
   区间重叠；显式载荷长度匹配。
2. **固定块在尾部**（`ReasonFixedInTail`）：列出所有 `BlockID >= P`
   的固定块。即使总空间足够，这也是硬阻塞——尾部下线会销毁不可移动元数据。
3. **前缀总容量**（`ReasonInsufficientSpace`）：
   `Σ 运行长度 > P - 固定块数` 时返回 `NeedBlocks/HaveBlocks`。
4. **固定屏障下的连续段**（`ReasonRunTooLargeForPrefixSegment`）：固定块
   把前缀切成交错的自由段；任一运行长于最大自由段即不可放置。
5. **前缀装箱**（`ReasonNoContiguousPlacement`）：先 first-fit-decreasing，
   小输入再用带对称剪枝与节点预算的精确 DFS，把运行分配到固定块分隔的
   前缀段中并生成互不重叠的目标区间。
6. **搬移序列调度**：在离散区间模拟上维护有序自由间隙；每轮先把所有目标
   区间已完全空闲的运行直接搬到最终槽位（可级联解锁）；停滞时选择最阻塞
   的运行做一次中间 `park` 跳搬（优先使用前缀边界之外的尾部/中转间隙，
   取最小适配间隙），从而打破依赖环。对极小实例（宇宙 ≤24 块、运行 ≤8）
   若构造调度停滞，再用有状态预算的 BFS 求任意可达目标布局作为兜底；仍无
   合法搬移则返回 `ReasonNoMoveSpace`，`Details` 给出最大自由间隙、最小
   待搬运行长度与中转块数，说明中转资源不足。

每个 `Step` 记录：`RunID`、`Src`（执行前应处位置）、`Dst`（复制目标）、
`Switch`（原子切换的全部映射引用）、`Reclaim`（切换后回收的源区间）、
`Kind`（`final`/`park`/`bfs`）与 `Note`。规划模拟与回放器执行同一套前置
条件，回放器还会逐步骤核对当前位置与 `Step.Src` 一致。

## 4. 验证与回放校验内容

`Verify()` 在任意回放时刻执行：

1. **逐区段逻辑读**：沿当前映射读取每个 `Segment` 的全部块，与该运行初始化
   时捕获的规范 golden 载荷逐字节比较（合成内容默认由初始物理块号与种子
   确定性生成，因此搬错地址/复制错块都会暴露；也可通过 `Segment.Data`
   提供指定载荷）。
2. **整视图镜像**：按 `ViewSizes`（缺省取最高映射末端）组装每个视图的
   完整逻辑镜像，未映射逻辑块按零填充，与 golden 组装结果比较。
3. **结构不变量**：各运行当前区间互不重叠、不越界、不压固定块；共享运行
   切换后新位置引用计数等于其引用区段数，旧区间引用计数为 0；尾区间
   `[P,N)` 与中转池 `[N,N+K)` 在完整规划结束后引用计数全为 0。

## 5. 运行方法

环境：Go 1.20.2（`go version` 实测 `go1.20.2 darwin/arm64`），仅使用标准库，
`go.mod` 无任何第三方依赖，无需联网或安装依赖。

```bash
go test ./...                 # 题面要求的完整测试
go test -v ./...              # 查看每个用例与 Example 输出
go test -race ./...           # race 检测器（单线程模型，仍通过）
go test -vet=all ./...       # 完整 vet（本机独立 go vet 受执行策略限制时的等价方式）
gofmt -l .                    # 应为空；格式化用 gofmt -w .
```

## 6. 验证范围与实测证据（2026-12-07，本机实际执行）

工作区文件：`go.mod`、`types.go`、`layout.go`、`planner.go`、`replay.go`、
`planner_test.go`、`property_test.go`、`example_test.go`、`README.md`。

`go test ./... -count=1 -v` 实测结果：**13 个测试函数 + 3 个 Example 全部
PASS，`ok blockshrink`**；`go test ./... -count=3` 与 `go test -race ./...`
均通过；`gofmt -l .` 无输出；`go test -vet=all ./...` 通过。

测试覆盖（均为本地合成输入与普通功能断言，无外部系统）：

| 测试 | 覆盖的题面要求/边界 |
| --- | --- |
| `TestNarrativePlanSequence` | 题面主场景：N=32/P=20、固定块 0、前缀内 5 个分散区段与 3 个碎洞、尾部 2 个区段；锁定 8 步确定性序列（含 2 次 park 跳搬）、每步 Src→Dst/Reclaim/Switch；完整回放后全部运行进入前缀、尾部引用计数为 0、复制次数=步数 |
| `TestReclaimBecomesUnreferencedAfterCommit` | 逐步 Copy/Commit：复制阶段源块仍被引用；提交后 `Reclaim` 区间引用计数归零、目标块引用计数等于该运行的共享引用数；每个相位都 `Verify` |
| `TestSharedSnapshotsRemainShared` | 主卷 + 两个快照共同引用同一尾块运行：仅复制 1 次、单步原子切换 3 个引用到同一新位置；切换前旧块引用计数 3、目标未映射计数 0；切换后新块计数 3、旧尾块计数 0；切换前后中断校验全部读值 |
| `TestFragmentedPrefixTransitBoundary` | 4 个长度 2 运行被长度 1 碎洞隔开、末运行贴齐卷尾：K=0 与 K=1 均返回 `no_contiguous_move_space` 且诊断含最大间隙 1/最小运行 2/中转数；K=2 经中转池一次 park 引导完成 4 步，回放校验通过且尾/中转块最终全空闲 |
| `TestFixedBlockInTailReason` | 空间充裕但固定块 15 在尾部 → `fixed_block_in_tail` 且 `FixedTail=[15]`；固定区间 `[9,12)` 跨边界时精确报出尾部块 `[10,11]` |
| `TestInsufficientSpaceReason` | 总容量不足 → `insufficient_prefix_space`，`NeedBlocks=6 HaveBlocks=4` |
| `TestFixedBarrierPlacementReasons` | 固定块把前缀切成 5/4 两段：总量恰好但无法连续装箱 → `no_contiguous_placement`；单运行长 6 > 最大段 5 → `run_too_large_for_prefix_segment` |
| `TestInterruptAtEveryStepAndPhase` | 对主场景全部 8 步 × 2 个相位，各用全新回放器 `RunUntil` 中断并 `Verify`：全部 OK；并断言相位/`NextStep`/`CommittedCount` 状态正确 |
| `TestHookInterruptAndReport` | `Run(Hooks)` 在 AfterCopy/AfterCommit 返回 `ErrInterrupt` 时得到携带校验报告的 `*InterruptError` |
| `TestReplayerPhaseGuardsAndUnsafeDestination` | 未 Copy 先 Commit、跳步 Copy、重复 Copy 均被拒；篡改目标到仍被 run-0 引用的区间时 Copy 以 “still referenced” 拒绝且不改变阶段；源/目标重叠被拒 |
| `TestExplicitPayloadMovesVerbatim` | 指定 16 字节显式载荷，搬迁后逐字节一致 |
| `TestPlanAndReplayConvenience` | 一键 `PlanAndReplay` 端到端 |
| `TestRandomSyntheticProperty` | 固定随机种子 300 个随机小布局（N 8–18、P 1–N、K 0–4、0–2 固定块、2–6 个长度 1–3 运行、随机快照共享）：成功规划 106 个并全部通过回放与最终引用不变量；194 个被分类拒绝（`fixed_block_in_tail` 101、`insufficient_prefix_space` 89、`no_contiguous_move_space` 4）；其中 44 次随机步/相位中断校验通过 |
| `ExampleNewPlan` / `ExampleNewPlan_fixedInTail` / `ExampleReplayer_RunUntil` | 以外部包 `blockshrink_test` 演示公开 API，`// Output:` 被 `go test` 实际校验 |

复现证据（属性测试日志原文）：

```
random property: 106 plans succeeded, 194 rejected; rejection counts=
map[fixed_block_in_tail:101 insufficient_prefix_space:89 no_contiguous_move_space:4];
random interrupt checks=44
```

## 7. 建模假设与限制（如实说明）

- 中转块数 `K` 被具体化为紧跟卷地址空间的连续空闲池 `[N,N+K)`；若调用方的
  中转资源并非连续，可将其作为额外物理区间纳入同一宇宙或按实际区间扩展。
- “原子替换映射”在本模块中建模为回放器内一次运行位置指针迁移（同运行的全部
  引用派生自该位置，因而对所有视图同时生效）；真实系统中对应一次原子元数据
  提交/映射表替换。
- 装箱是 NP-hard 问题：实现采用 FFD + 小实例精确 DFS（节点预算 200000）；
  搬移调度为确定性构造算法并对 ≤24 块/≤8 运行的实例提供 BFS 完备兜底。
  本任务的验证规模均为小型合成布局；超大输入下调度器以显式 `PlanError`
  报告无法在预算内收敛，而不会产出未经验证的步骤。
- 回放镜像为内存中的合成字节（默认块长 64，测试用 16/32）；模块不做真实
  I/O、不读取凭据、不联网、不安装依赖，也不生成或执行任何攻击、利用、
  入侵或规避载荷。
