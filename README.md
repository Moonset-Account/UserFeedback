# moeprefetch — MoE 路由树预取规划器

一个针对**小型混合专家（MoE）路由树**的精确预取规划器。它在「唯一传输通道 +
有限节点缓存 + 路由器逐层公布分支」的约束下，求出使**期望等待拍数最小**的加载/
取消/驱逐策略，并能沿任意一条具体路由路径回放逐拍时间线与缓存内容。

## 建模规则（与题面逐条对应）

| 题面约束 | 模型实现 |
| --- | --- |
| 一个专家占用唯一传输通道若干拍 | 任意时刻通道至多一个在途专家 `(inf, r)`，加载持续 `LoadBeats` 拍 |
| 加载完成时才占用缓存 | 加载期间不进缓存；完成拍结束时该专家位才置位 |
| 运行中的专家不可驱逐 | 仅缓存中的**空闲**专家可被驱逐；当前节点所需专家被固定（pinned） |
| 推理与预取可重叠 | 节点计算拍 `ComputeBeats` 内的通道工作零等待成本 |
| 分支公布前所有后继共用已做出的加载决定 | 计算窗内的预取对全部子分支共享，公布时缓存/在途状态原样继承 |
| 公布后可继续或取消未完成加载 | 子节点等待阶段枚举「继续」与「取消并立即改载」 |
| 取消耗去拍数不退回 | 取消是零拍控制动作，已耗拍沉没；改载的新专家照常消耗当前拍 |
| 至多六个专家 | 校验 `len(Experts) <= 6`，内部用 8 位掩码表示缓存 |
| 子分支有理概率 | 全程使用 `math/big.Rat` 精确有理运算，期望不引入浮点误差 |

## 求解方法

求解器是一个**迭代逆序动态规划**，因此状态图按构造即无环，不存在递归重入风险：

1. 节点按树的**后序**处理，保证公布边引用的子节点表已填好。
2. 计算阶段状态 `(节点, 缓存掩码, 在途专家, 剩余通道拍 r, 剩余计算拍 c)` 按
   `c = 0..ComputeBeats` 递增填写；`c=0` 是公布边，按子分支概率求期望。
3. 等待阶段状态 `(节点, 缓存掩码, 在途专家, 剩余通道拍 r, 已等待拍 t)` 按
   `t = 上界..0` **递减**填写；每个等待动作消耗一拍并只引用 `t+1` 行（已填）。
4. 不可达的枚举状态（如缓存已满却有无法落位的在途专家）赋予有限的高惩罚值，
   保证可达状态的最优选择不受影响，且每个表项都有有限值。

所有比较取最小值；并列时按固定枚举顺序取第一个，使策略完全确定、可回放。

## 公开 API

```go
// 输入描述
type Tree struct {
    Experts      []ExpertSpec // 最多 6 个专家
    Nodes        []NodeSpec
    RootID       string
    CacheSlots   int          // 节点缓存容量
    InitialCache []string     // 可选，根入口已驻留专家
}
type ExpertSpec struct { ID string; LoadBeats int }
type NodeSpec struct {
    ID           string
    ExpertIDs    []string    // 开算前必须驻留的专家集
    ComputeBeats int         // 可与预取重叠的计算时长（可为 0）
    Children     []ChildSpec // 空表示叶子
}
type ChildSpec struct { NodeID string; ProbNum, ProbDen int64 }

// 求解
p, err := moeprefetch.Solve(tree)
exp := p.ExpectedWaiting()        // *big.Rat，最小期望等待拍数

// 沿一条具体路由路径回放（路径从根开始）
tr, err := p.Replay([]string{"root", "mid", "leaf"})
tr.TotalWaitingBeats              // 该路径实际等待拍数
tr.Events                         // 逐拍事件流
tr.CacheAtEnter / tr.CacheAtAnnounce
```

`Trace.Events` 的事件类型：`node_enter`、`wait_beat`、`load_start`、
`load_progress`、`load_complete`、`load_cancel`、`evict`、`compute_beat`、
`announce`。每个事件都带全局拍号、缓存快照、在途专家与剩余拍、累计等待拍。

输入校验会拒绝：超过 6 个专家、非正加载时长、未知/重复专家或节点、概率和不为 1、
缓存小于最大所需专家集、非树结构（含环/多入边/不可达节点）、非法回放路径等。

## 运行方法

```bash
go test ./...          # 运行全部测试（含独立暴力交叉验证）
go test -cover ./...   # 查看语句覆盖率
go test -v ./...       # 查看每个用例
```

仅依赖 Go 1.20 标准库，无外部依赖，无需联网。

## 验证范围

测试全部基于本地合成数据，覆盖题面要求的正常、边界与交错情形：

- `TestSingleNodeLeaf`：无路由不确定性的基础加载/计算/驻留。
- `TestSharedPrefetchExpectation`：公布前共享预取，计算窗内串行预取两个后继专家，
  精确核对期望值与两条分支的等待拍数、共享缓存内容。
- `TestInFlightAcrossAnnouncement`：公布时加载未完成；匹配分支继续、错配分支取消
  （沉没拍不退回）并改载，逐拍核对取消不耗拍。
- `TestEvictionAndPinning`：缓存满时驱逐空闲专家，当前节点所需专家固定不被驱逐。
- `TestChannelSerializes`：从事件流重建通道占用，验证任意时刻至多一个在途加载。
- `TestChildContinueBeatsCancel` / `TestChildCancelBeatsContinue`：分别构造「继续更优」
  与「取消改载更优」的交错场景。
- `TestReplayWeightedIdentity`：枚举全部根到叶路径，验证概率加权回放等待严格等于
  DP 期望值。
- `TestBoundaryLoads`：1 拍加载、0 计算叶子、预驻留根零等待、加载恰在公布边界完成。
- `TestSixExpertCapacity`：6 专家上限 + 多专家节点的完整求解与回放。
- `TestValidationErrors`：各类非法输入与非法回放路径的错误处理。
- `TestBruteForceCrossCheck`：**独立的暴力 DFS 求解器**（不共享 DP 表逻辑）在 60 个
  随机小型树上与规划器期望值逐一相等；`TestReplayMatchesBruteForceOnPaths` 再核对
  加权回放与暴力最优一致。

`assertTraceInvariants` 对每条回放独立校验结构不变量：等待计数与等待事件数一致、
缓存不超容量、计算拍发生时所需专家均驻留、缓存快照与进入/公布映射一致、通道排他、
拍号单调、完成的加载必入缓存。

实测证据：`go test ./...` 通过，语句覆盖率约 89%；随机交叉验证 60/60 相等。
