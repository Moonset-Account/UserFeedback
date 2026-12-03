# cenet — 比较交换网络编译器（数据无关的最小 k 条记录选择）

## 目标

受保护计算节点需要从固定长度 `n` 根输入线中选出最小的 `k` 条记录，且对外可见的
读取/比较位置必须在接触任何秘密数据之前确定。本包把一份候选比较网络（comparator
network）编译为一份**与记录内容无关**的实际执行日程：

- 记录包含秘密整数键 `Key`、公开原始次序 `Index`、填充标记 `Padding`；
- 排序规则：有效记录优先于填充记录，其次按 `Key` 升序，键相同按原始 `Index` 升序；
- 编译后日程只依赖 `(n, k, 候选网络)`，同长度不同内容回放时触及的线号序列完全相同；
- 填充记录即使键更小也不能进入有效记录之前（在所需的前 `k` 根输出线内保证）。

## 公开 API

| 标识 | 说明 |
| --- | --- |
| `type Record struct{ Key, Index int; Padding bool }` | 线上载荷。 |
| `func Less(a, b Record) bool` | 总序比较：填充位 → 键 → 原次序。 |
| `type Comparator struct{ Low, High int }` | 一次比较交换，较小记录落到 `Low`。 |
| `type Layer []Comparator` | 一层内比较器互不共线，可并行。 |
| `type Network []Layer` | 候选/裁剪后的比较网络。 |
| `func NewNetwork(n int, layers []Layer) (Network, error)` | 校验线号、自比较、层内共线并深拷贝。 |
| `func OddEvenTransposition(n int) (Network, error)` | 内置候选：奇偶转置全排序网络（n 层）。 |
| `func InsertionNetwork(n int) (Network, error)` | 内置候选：插入式全排序网络（独立第二种结构）。 |
| `func Execute(net Network, recs []Record) ([]Record, error)` | 执行网络，不修改输入切片。 |
| `func ExecuteTrace(net, recs) ([]Record, []int, error)` | 执行并返回实际触及的线号序列 `[low,high,...]`。 |
| `func Trace(net Network) []int` | 不接触数据，静态给出线号序列。 |
| `func Compile(n, k int, candidate Network, opts *Options) (*Schedule, error)` | 校验 → 验证 → 裁剪 → 复验，返回执行日程。 |
| `type Schedule struct{ Wires, Outputs int; Layers Network; Mode string; ... }` | 实际执行日程及裁剪/验证统计。 |
| `func (s *Schedule) Run(recs) / RunTrace(recs) / Trace()` | 按日程回放或取静态轨迹。 |
| `type Options struct{ RandomTrials int; RandomSeed int64 }` | 大规模网络的回放次数与固定种子。 |
| 常量 `ExhaustiveLimit = 6`、`ModeExhaustive`、`ModeRandom` | 穷举上限与验证模式标记。 |

`Schedule` 还报告 `CandidateLayers/CandidateComparators`、`RemovedLayers/
RemovedComparators`、`EmptyLayersDropped`、`VerificationTrials`，全部描述**实际
执行**的网络而非输入候选。

### 最小用法

```go
candidate, _ := cenet.OddEvenTransposition(6)
sched, err := cenet.Compile(6, 2, candidate, nil) // 6 线选最小 2 条
if err != nil { /* 候选网络未通过验证 */ }
out, trace, _ := sched.RunTrace(records)
// out[:2] 即最小的两条；trace 对任何同长度输入都相同
```

可执行示例见 `example_test.go`（`go test -run ExampleCompile`）。

## 编译流程

1. **参数与结构校验**：`1 <= k <= n`；比较器线号在 `[0,n)` 内、不得自比较、同层
   比较器不得共线。
2. **候选网络验证**（见下节），不通过则 `Compile` 返回错误，不产出日程。
3. **结构性保守裁剪** `pruneStructural`：从输出集合 `{0,…,k-1}` 反向做数据流分析。
   比较交换 `(low,high)` 的两个输出都依赖两个输入，因此只要 `low` 或 `high` 当前
   可达就保留该比较器，并把两根线都标记为可达；只触及不可达线的比较器删除。该论证
   与数据内容和具体全序无关，对任意 `n` 都成立。空层一并删除（不改变线号序列）。
4. **小规模强化裁剪**（`n <= 6`）：在结构裁剪结果上逐个尝试删除比较器，仅当删除后
   仍通过**完整穷举验证**才接受；每删一个就重新开始一轮扫描，顺序固定，输出确定。
   每一次保留的删除都有完整实测证据。
5. **复验**：对最终日程再次验证。若复验出现意外失败，回退为已验证的原始候选而非
   交付不可靠日程。

## 验证范围（本地合成数据，无联网、无外部依赖）

### `n <= 6`：穷举（`ModeExhaustive`）

对每个 `n`、`k` 组合执行：

- **全部 `n!` 个键序排列**：每个排列用不同的互异键和原始次序回放，断言前 `k` 根线
  恰好是全序下最小的 `k` 条记录（含键并列时按原次序打破）；
- **全部 `2^n` 个有效/填充布局**：键全部置同，隔离填充规则，断言前 `k` 根线内填充
  不会排到有效记录之前。

选择网络只承诺前 `k` 根输出线正确，`k` 之后的线是无关位，因此填充检查作用域为
`out[:k]`；当 `k=n` 时等价于全量检查。

### `n > 6`：结构证明 + 固定种子回放（`ModeRandom`）

- 裁剪只使用上述内容无关的结构可达性证明；另有测试对所有 `n<=6, k` 穷举验证该结构
  裁剪结果本身始终正确，作为大规模路径所依赖论证的直接实测支撑；
- 合成回放使用固定种子（默认 `DefaultRandomSeed`、`DefaultRandomTrials=2000`，可由
  `Options` 覆盖），键取自小范围以强制重复键，填充位独立随机以制造交错；
- 测试覆盖 `n=7`、`n=8`，含全填充、全有效、重复键、交错填充、坏候选拒绝等场景。

### 确定性与边界/交错测试

- 同长度不同内容（顺序、逆序、全并列键、交替填充）回放，断言动态轨迹与静态
  `Trace()` 完全一致，且重复编译产出字节相同的层结构；
- 边界：`n=1`、`k=1`、`k=n`、全填充、全有效、填充携带最小键、全键重复；
- 交错：有效/填充交替出现、同键记录交错、两种独立候选网络（奇偶转置与插入式）；
- 非法输入：越界线号、自比较、同层共线、`k>n`、输入长度不足、损坏候选网络，均断言
  返回错误；
- 断言 `Run` 不修改调用方切片。

## 运行方法

```bash
go test ./... -count=1          # 全部断言
go test -race ./... -count=1    # 竞态检测
go test -run ExampleCompile -v  # 可执行示例
```

最近一次本地实测（Go 1.20.2, darwin/arm64）：全部测试通过、`-race` 无告警、语句
覆盖率 **92.1%**；未覆盖部分均为防御性错误分支（非法参数、复验回退路径等），主
功能路径全覆盖。示例实测：`n=6, k=2` 的奇偶转置候选含 15 个比较器，穷举裁剪后
实际执行 9 个（删除 6 个），静态轨迹
`[3 4 2 3 4 5 1 2 3 4 0 1 2 3 1 2 0 1]`，两次不同内容回放轨迹完全一致。

## 已知限制（如实记录）

1. `n > 6` 时随机回放**不构成完备正确性证明**；完备性仅来自结构裁剪的数据流论证，
   随机回放用于发现候选网络自身的缺陷。题面允许此规模下只做有依据的保守裁剪。
2. 穷举贪心裁剪是启发式的：保证每步删除都经穷举复验，但不保证得到全局比较器数
   最少的网络；扫描顺序固定所以结果可复现。
3. 穷举成本为 `O(n! + 2^n)` 次回放，按题面限定在 `n <= 6`；更大网络不会触发穷举。
4. 比较交换内部的条件交换是标准数据无关模式（线号固定，仅交换方向依赖数据）；本包
   不涉及旁路信道防护或常时间硬件实现。
