# refmix — 保密会议桥逐样本回声消除参考轨生成库

用 Go 1.20.2 实现的纯标准库、无第三方依赖的逐样本参考轨（echo-cancellation
reference track）生成库。输入每路离散整数样本、带整数抽头系数与整数延迟的
混音连接，以及各目的端按时间段获准收听的来源；输出的参考轨**精确等于**
“只保留该目的端有权收听的源样本后，按同一混音图重算”的结果，权限对每条
延迟路径同时检查**采集时刻**与**播放时刻**。

## 1. 语义模型（精确定义）

所有通道共享一条整数样本时钟，样本下标 `t >= 0`；时间段一律为半开区间
`[Start, End)`，即 `Start <= t < End`。源数组之外的下标按静音 `0` 处理。

- 连接 `Edge{From, To, Coeff, Delay}` 表示整数抽头：在时刻 `t`，它对 `To`
  节点的贡献为 `Coeff * signal(From)[t-Delay]`；`t-Delay < 0` 时读零。
- 混音图必须是**有向无环图（DAG）**，支持任意多级无环混音；环、负延迟、
  重复源 ID、授权引用不存在的源、非法时间窗等都会返回包装了
  `ErrInvalidSpec` 的错误。
- 对目的端 `D`，把每条 `源 S → D` 的路径展开为一个抽头
  `Tap(S, δ, k)`：`δ` 为路径上所有 `Delay` 之和，`k` 为所有 `Coeff` 之积。
  相同 `(S, δ)` 的并行路径系数**代数相加**；系数和为 `0` 即精确相消
  （例如同一麦克风经两条等延迟、系数 `+c/-c` 的路径送入时结果逐样本为零）。
- 权限是 `Access{DestinationID, Grants}`，每个 `Grant` 给出某目的端对某
  来源的若干时间窗。抽头 `(S, δ, k)` 在播放时刻 `t` 的贡献读取采集时刻
  `c = t - δ` 的源样本，当且仅当：

  ```
  存在 D 对 S 的时间窗覆盖 c   （采集时刻检查）
  且  存在 D 对 S 的时间窗覆盖 t   （播放时刻检查）
  ```

  两个检查各自独立扫描（合并排序后的）窗口；两段时间窗之间的空隙可被延迟
  跨越：例如窗口 `[0,2)` 与 `[3,6)`、延迟 2 时，`c=1` 在第一段采集、
  `t=3` 在第二段播放，该贡献仍被允许。缺少 Grant 或窗口为空表示一律拒绝。
- 全部计算为 `int64` 整数乘加，无浮点、无归一化、无饱和，因此结果是题面
  所要求的“精确等于”，而非近似。
- 输出长度：`Spec.Length > 0` 时所有目的端输出该长度；为 `0` 时每个目的端
  自动取 `max( len(Samples[S]) + δ )`（所有延迟源样本都已通过后的地平线）。

### 分块与边界切换语义

`BlockRenderer` 按固定块大小在同一全局时钟上逐块推进，每路源的已消费样本
以绝对下标保存在跨块持久的历史缓冲中，延迟抽头按绝对采集下标读取——块边界
不会清空滤波器/延迟记忆，因此会场源在第 4 个样本后退出、延迟为 3 时，
`x[3]` 仍会在 `t=6` 产生输出（“退出后几拍旧声音留在滤波器中”）。

- 对**固定连接集**，任意块大小（含不能整除总长度的尾块）下，分块拼接结果
  与 `Render` 整段结果逐样本一致（测试覆盖 `B=1..17` 等多种取值）。
- `Process(n, edges)` / `ProcessBlock(edges)` 允许在块边界传入新的
  `[]Edge` 切换连接集：新集合先校验、编译，再产出该块；传 `nil` 保持当前
  连接集，传非 nil 的空切片表示切换为“无连接”（该块起静音）。切换后新延迟
  路径仍可读到切换前已进入历史缓冲的样本。切换序列的正确性由独立的
  “逐块路径枚举” oracle 断言。
- 切换到非法图（如成环）时返回错误且不推进游标、不替换当前图，之后仍可
  继续用原连接集处理（有专门测试）。

## 2. 公开 API

包名 `refmix`，模块路径 `refmix`（仅标准库）。

```go
type Interval struct{ Start, End int }          // 半开时间窗 [Start,End)
type Source struct { ID string; Samples []int64 } // 一路离散整数样本
type Edge struct { From, To string; Coeff int64; Delay int }
type Grant struct { SourceID string; Windows []Interval }
type Access struct { DestinationID string; Grants []Grant }
type Spec struct {
    Sources []Source
    Edges   []Edge
    Access  []Access
    Length  int // 0 => 每个目的端自动地平线
}

var ErrInvalidSpec = errors.New("refmix: invalid specification")

// 整段渲染：返回 map[目的端ID][]int64
func Render(spec Spec) (map[string][]int64, error)

// 只渲染一个目的端；length=0 用自动地平线
func RenderDestination(spec Spec, destinationID string, length int) ([]int64, error)

// 有状态分块渲染器
func NewBlockRenderer(spec Spec, blockSize int) (*BlockRenderer, error)
func (e *BlockRenderer) BlockSize() int
func (e *BlockRenderer) Cursor() int
func (e *BlockRenderer) Process(n int, edges []Edge) (map[string][]int64, error)
func (e *BlockRenderer) ProcessBlock(edges []Edge) (map[string][]int64, error)
func (e *BlockRenderer) ProcessBlocks(count int, edgesPerBlock [][]Edge) (map[string][]int64, error)
func (e *BlockRenderer) ProcessAll() (map[string][]int64, error)

// 把连续块的 map 按目的端拼接
func ConcatBlocks(blocks []map[string][]int64) map[string][]int64
```

错误均可通过 `errors.Is(err, refmix.ErrInvalidSpec)` 判定为规格校验错误。

### 最小示例

```go
package main

import (
    "fmt"
    "refmix"
)

func main() {
    spec := refmix.Spec{
        Sources: []refmix.Source{{ID: "mic", Samples: []int64{1, 2, 3, 4}}},
        Edges: []refmix.Edge{
            {From: "mic", To: "room", Coeff: 1, Delay: 0}, // 直达路径
            {From: "mic", To: "room", Coeff: 2, Delay: 1}, // 延迟一拍、抽头 2
        },
        Access: []refmix.Access{{DestinationID: "room", Grants: []refmix.Grant{
            {SourceID: "mic", Windows: []refmix.Interval{{Start: 0, End: 8}}},
        }}},
        Length: 6,
    }
    tracks, err := refmix.Render(spec)
    if err != nil { panic(err) }
    fmt.Println(tracks["room"]) // [1 4 7 10 8 0]
}
```

分块与边界切换：

```go
br, _ := refmix.NewBlockRenderer(spec, 4)
// 第 0 块用 spec.Edges；第 1 块在边界切换为新路由（nil 表示不变）
merged, err := br.ProcessBlocks(2, [][]refmix.Edge{
    spec.Edges,
    {{From: "mic", To: "room", Coeff: 1, Delay: 2}},
})
```

## 3. 运行方法

环境要求 Go 1.20.x（实测 `go version go1.20.2 darwin/arm64`），无外部依赖、
不需要联网或下载模块。

```bash
go test ./...            # 运行全部测试（题面要求的验收命令）
go test -v -count=1 ./... # 查看每个用例
go test -race ./...      # 竞态检测器（本库无并发，仍通过）
go test -cover ./...     # 覆盖率
go build ./...           # 编译库
gofmt -l .               # 格式检查（无输出即合规）
```

## 4. 验证范围与实测证据

全部输入均为本地构造的合成整数数据；未访问任何真实账户、设备或外部系统，
未联网、未安装依赖。测试文件内置了一个**独立 oracle**：用 DFS 枚举每条
源→目的路径（累积系数积与总延迟）并逐样本线性扫描权限窗，与库的拓扑 DP
路径聚合 + 二分窗口索引实现互相独立，所有关键断言同时对比
`Render`、分块渲染器与该 oracle。

最近一次实测（Go 1.20.2, darwin/arm64）：

- `go test ./... -count=1` → `ok refmix`，全部通过；
- `go test -race -count=1 ./...` → `ok refmix`；
- `go test -cover -count=1 ./...` → `coverage: 94.1% of statements`；
- `gofmt -l .` 无输出。

覆盖的题面场景与边界/交错情况：

| 测试 | 验证内容 |
| --- | --- |
| `TestDirectTapAndSilenceOutsideStream` | 整数抽头系数、源数组外补零 |
| `TestIntegerDelayTap` | 整数延迟对齐（`3*x[t-2]` 手工向量） |
| `TestMultiLevelAcyclicMixing` | 三级 DAG、混合节点求和、负系数、累计延迟的手工向量 |
| `TestParallelSourcesSumAtMixer` | 多路源在混音节点相加 |
| `TestOppositeCoefficientCancellation` | 等延迟相反系数经不同层级路径精确相消为全零；不等延迟相反系数保留移位残差 |
| `TestSameMicrophoneTwoPathsBlockWholeIdentical` | 同一物理麦克风经两条多电平路径（总延迟 1/2、系数 1/2）送入；`B=1,2,3,4,5,6,7,8,11,12,13,16,17` 及尾块，分块与整段 16 样本逐样本一致；含手工向量 `[0,7,11,-1,21,20,5,22,0,-10,13,15,21,-10,0,0]` |
| `TestDualTimePermissionChecks`（5 子用例） | 宽窗等同原始延迟混音；播放端边界切断晚到样本；采集端起始边界；**两段时间窗被延迟桥接的交错授权**；空窗全拒 |
| `TestMissingGrantDeniesSource` | 有 Access 无 Grant 一律静音 |
| `TestSameMicTwoPathsPermissionIsPathSensitive` | 同一麦克风两条不同延迟路径在同一权限窗下被双时刻检查分别门控（手工向量 `[0,0,3,4,5,9,0,0]`），6 种块大小一致 |
| `TestVenueExitTailRingsAcrossBlocks` | 会场仅 4 个样本后退出、延迟 3：尾部 `[0,0,0,10,20,30,40,0]` 跨 `B=1..4` 块逐样本保持；自动地平线长度 7 |
| `TestRevocationSegmentWithDualClock` | 权限段 `[0,4)` + 延迟 1 的撤销向量，钉住双时钟语义 |
| `TestConnectionSwitchAtBlockBoundary` | 块边界由直达切到延迟 2：新路径读到切换前历史，合并向量 `[1,2,3,4,3,4,5,6]`，与逐块切换 oracle 一致；切到空连接集后新块静音 |
| `TestProcessAllWithFinalPartialBlock` / `TestProcessAllAutoHorizon` | `Length` 非块长倍数的尾块；`Length=0` 自动地平线在多种块大小下与 `Render` 一致 |
| `TestMultipleDestinationsInterleavedInBlocks` | 两个目的端、两路源、不同权限窗在同一次分块交错输出中各自正确 |
| `TestRandomizedRenderMatchesBrute` | 300 个确定性随机 DAG（种子 20261206），`Render` 对独立 DFS oracle 全一致 |
| `TestRandomizedBlockMatchesWhole` | 300 个随机 DAG × 随机块大小/尾块，分块拼接同时等于 `Render` 与 brute |
| `TestRandomizedSwitchingMatchesSwitchedBrute` | 120 组随机块序列（每块独立随机连接集），逐块范围对切换 oracle 全一致，游标精确 |
| `TestValidationErrors`（7 类 × Render/Block 14 子用例） | 成环、负延迟、重复源、未知授权源、边指向源节点、空/反向窗口、负 Length 均返回 `ErrInvalidSpec`；`blockSize<=0`、`Process(0)`、未知目的端等 |
| `TestSwitchedInvalidGraphErrorsAndKeepsState` | 运行中切换到成环图报错且游标/活动图不变，后续块结果正确 |
| `TestConcatBlocksHelper`、`ExampleRender` | 拼接工具与文档示例输出 `[1 4 7 10 8 0]` |

测试代码中随机数均使用固定种子（`rand.New(rand.NewSource(...))`），结果可复现。

## 5. 设计说明与限制

- 路径展开采用拓扑排序 + 前向 DP，把多级无环混音线性化为
  `Σ Tap(S,δ,k)·x_S[t-δ]`；权限门控挂在每个展开抽头上，因此双时刻检查
  对“同一麦克风多条不同延迟路径”天然是逐路径敏感的。
- 分块器与整段渲染共用同一个样本核 `evalRange`，但分块的游标推进、
  跨块历史追加与块边界切换是独立代码路径；正确性另有独立 brute oracle
  与 720 组随机规格背书。
- 算术域为 `int64`：合成测试使用小整数；若真实输入的系数积/求和超过
  `int64` 范围会发生有符号溢出（库不做饱和），这是当前明确的接口限制。
- 本库只实现题面规定的防御性/功能性混音与权限判断，不包含任何攻击、
  利用、入侵或规避逻辑；所有验证均为本地离线合成功能测试。

## 6. 文件清单

- `go.mod` — 模块 `refmix`，`go 1.20`，无 require；
- `refmix.go` — 类型、规格校验、DAG 编译/路径聚合、权限窗索引、`Render`；
- `block.go` — `BlockRenderer` 分块状态机、边界切换、`ProcessAll`、`ConcatBlocks`；
- `refmix_test.go` — 全部单元/性质测试与独立 brute oracle；
- `example_test.go` — 可执行的文档示例；
- `README.md` — 本文件。
