# inplaceswap —— 可回放的就地交换规划器

多卡（多 rank）训练中，每个 rank 本地缓冲里的若干连续数据片段需要交换到其他
rank 的指定位置，且**源与目的使用同一批缓冲**。本包把片段抽象为整数槽，实现
一个可回放的就地交换规划器：

- 目的映射是一个**置换**：每个目的槽恰有一个源，每个源也恰被使用一次；
- 最终不再被需要的源槽允许被覆盖，但任何时刻都不能覆盖仍存活的源；
- 允许直接复制一槽，或先把片段写入某 rank 的**有限临时槽**再发送；
- 跨 rank 的 copy/flush 等价为一次“原子读源、写目的”动作；
- 对总计 **12 槽以内**的小布局，判断给定的各 rank 临时槽上限能否完成；
- 可行时**最少化暂存写入（stage）次数**；
- 回放保留每个片段的初始槽位标签（rank + rank 内偏移），即使业务值重复，
  也能逐份检查数据是否来自正确的 rank 与偏移。

## 动作语义

| 动作 | 含义 | 暂存写计数 | 约束 |
| --- | --- | --- | --- |
| `OpStage` | 数据槽 → 本 rank 临时槽 | +1 | 只能写片段所在数据槽本地 rank 的空闲临时槽 |
| `OpCopy` | 数据槽 → 数据槽（最终目的） | 0 | 源非空、目的空闲，且目的恰为该片段的最终槽 |
| `OpFlush` | 临时槽 → 数据槽（最终目的） | 0 | 临时槽被占用、目的空闲且为该片段最终槽 |

临时槽是 rank 本地资源，不能跨 rank 暂存；`OpCopy`/`OpFlush` 自带
`CrossRank` 标记，回放时会重新计算并核对。

## 可行性与最优性结论

对置换做循环分解，长度 ≥2 的每个循环必须先腾出一个空闲槽才能解开，而腾槽
只能靠一次 stage：

- **可行** ⇔ 每个非平凡循环中至少有一个槽所属 rank 拥有 ≥1 个临时槽；
- **最少暂存写次数 = 非平凡循环的个数**，每循环恰好 stage 一次，其余沿循环
  反向直接复制，最后 flush；不同循环可依次处理并复用同一临时槽，所以单个
  rank 只有 1 个临时槽也足以支撑任意多个经过该 rank 的交错循环。

`search.go` 另有一个**独立的穷举规划器** `PlanLayoutBySearch`：它不使用上述
循环结论，直接在“片段位置 + 空闲数据槽 + 临时槽占用”的状态空间上做带记忆化
的迭代加深搜索（以暂存写次数为第一目标，结构性上界为非平凡循环数），在测试
中与构造式规划器互相印证，并独立裁决不可行布局。

## 公开 API

```go
type Rank int

type Label struct {
    OriginSlot int
    Rank       Rank
    Offset     int
}

type Layout struct {
    SlotRank []Rank          // 每个数据槽所属 rank（同 rank 槽连续，偏移即序号）
    Dest     []int           // 目的置换：槽 i 的片段去 Dest[i]
    TempCaps map[Rank]int    // 各 rank 临时槽上限，缺省按 0
    Values   []any           // 可选业务值，允许重复
}

type Op struct {
    Kind      OpKind  // OpCopy / OpStage / OpFlush
    Src, Dst  int
    Rank      Rank
    TempIndex int
    CrossRank bool
}

type Plan struct {
    Ops           []Op
    StagingWrites int
}

type ReplayReport struct {
    Ops, StagingWrites, CrossRankMoves int
    Trace       []TraceEntry
    FinalLabels []Label
    FinalValues []any
}

var ErrInfeasible = errors.New(...)

func Feasible(l *Layout) (bool, error)
func MinStagingWrites(l *Layout) (int, error)          // 不可行时返回 ErrInfeasible
func PlanLayout(l *Layout) (*Plan, error)              // 构造式，最少暂存写
func PlanLayoutBySearch(l *Layout) (*Plan, error)      // 独立穷举搜索，交叉验证用
func Replay(l *Layout, plan *Plan) (*ReplayReport, error)
```

`Replay` 会逐条动作校验：槽/rank/临时槽范围、stage 本地化、目的槽空闲、片段
与置换一致、`CrossRank` 标记一致，并在结束后核对每个数据槽的最终标签与所有
临时槽已释放。任何非法动作都以错误返回，计划声明的暂存写次数也必须与实测一致。

## 运行方法

```sh
go test ./...            # 全部单元测试 + Example
go test -race ./...      # 竞态检测
go test -cover ./...     # 语句覆盖率
gofmt -l .               # 格式检查（当前无输出）
```

仅依赖 Go 1.20.2 标准库，无外部依赖、无网络访问。

## 验证范围（均为本地合成数据，基于实际执行与断言）

正常场景：

- 恒等置换：零动作、零暂存写；
- 单 rank 内 3-循环：1 次 stage + 2 次 copy + 1 次 flush，无跨 rank 动作；
- 两 rank 两槽互换：最小跨 rank 2-循环，copy 与 flush 均为跨 rank 原子动作；
- 12 槽单大循环（边界规模）：动作数 = n+1，仅 1 次暂存写；
- 带重复业务值的布局：值全部相同时仍靠标签逐槽核对来源。

边界情况：

- 1 槽恒等、12 槽上限、空布局/超 12 槽/非置换/越界/负容量/长度不一致等非法
  输入全部被 `validate` 拒绝；
- 所有 rank 临时槽为 0、有临时槽的 rank 不在循环内：判为不可行并返回
  `ErrInfeasible`。

交错情况：

- 两个交错 3-循环共享 rank 集合，rank 仅 1 个临时槽时依次复用，仍只需每循环
  1 次暂存写；
- 部分 rank 零临时槽、只有共享 rank 能打破循环；再加入一个只在零容量 rank
  之间闭合的循环后整体立即不可行（构造器与独立搜索结论一致）。

回放防御性断言：

- 拒绝向仍被占用的目的槽复制（覆盖活源）；
- 拒绝跨 rank stage 到别的 rank 的临时槽（含越界）；
- 拒绝把片段送到非其最终目的的空闲槽；
- 逐动作轨迹 `Trace` 中每个片段的标签与搬运次数完整可追溯。

交叉验证（两套独立实现）：

- `TestAllPermutationsSmall`：n≤4 的**全部置换** × 3 种 rank 划分 × 4 种容量
  组合，构造器与搜索器在可行性、最少暂存写次数、回放结果上完全一致；
- `TestSearchMatchesConstructor`：400 个随机布局（n=1..12、1..3 个 rank、
  容量 0..2）全量对账；
- `TestSearchIndependentlyDecidesInfeasible`：搜索器独立（不调用构造器结论）
  对不可行样例返回 `ErrInfeasible`，对可行样例给出与理论最小值一致且可回放
  的计划；
- 另实测过 200 个随机 12 槽布局的搜索耗时，单次最坏约 11ms（探针为临时测试，
  未保留在仓库中）。

当前 `go test -cover` 实测语句覆盖率为 **91.2%**，未覆盖部分主要是仅在内部
不变量被破坏时才会到达的防御性分支。
