# 存储配额隔离模块（storage quota isolation）

实验设备归还公用池后，下一位租户可以查询自己“在最坏合法业务请求序列下能保证
完成多少轮整页写入”。本模块在同一台设备的若干个**可能的剩余擦写次数向量（设备
状态）**上分别计算这个保证轮数，再给所有状态签发**同一个公开配额**，使公开数字
不会泄露上一份机密作业造成的写入分布。

全部逻辑只处理本地合成输入，不访问任何真实设备、账户或外部系统，也不包含任何
利用、入侵或规避代码；这是一个纯粹的防御性配额/隔离判断模块。

## 形式化模型

设备由若干**物理单元**（physical units）和若干**逻辑页**（logical pages）组成。

- `Life[p]`：物理单元 `p` 的剩余擦写/写入寿命。一轮内对该单元的每一次目标写入
  消耗 1 点寿命。
- `Map[l]`：逻辑页 `l` 当前所在的物理单元。映射始终保持**单射**（一个单元至多
  承载一个逻辑页）。
- `Allowed[l]`：逻辑页 `l` 允许映射到的物理单元集合，当前单元必须在其中。
- `MaxMigration`：每轮允许的**纯迁移**页数上限——即没有被请求更新、只是换单元的
  逻辑页数量。

一轮业务请求给出本轮**必须更新**的逻辑页集合（非空）。控制器在下列规则下生成可行
的写入/迁移计划：

1. 每个被请求页都必须写入；它可以原地写，也可以重映射到别的允许单元。更新同时
   重映射属于**合并写**，不占用迁移预算。
2. 未被请求的页可以原地不动，或迁移到别的允许单元；纯迁移数量不超过
   `MaxMigration`。
3. 轮末映射仍须单射。为支持“迁移和更新可合并”，枚举时先安排可迁移的非更新页
   腾位，再安排更新页占用其腾出的单元。
4. 每个被写入的单元当前寿命必须为正。
5. 同一轮里多个操作落到同一目标单元时，该单元**只消耗一次**寿命（合并写）。

### 保证轮数（最坏序列极小化极大）

对状态 `s` 定义保证轮数

```
value(s) = min over 合法请求 r of (
             0                              （r 无可行计划）
             1 + max over 可行计划 p of value(apply(s, p))
           )
```

租户（对抗方）选择请求以最小化可完成轮数；控制器选择可行计划以最大化它。每次
状态迁移至少消耗一点寿命，因此状态图是 DAG，使用记忆化递归即可终止。

支持两种合法请求族（`RequestKind`）：

- `AllRequests`：逻辑页的任意非空子集都是合法请求（最严格、最对抗的口径，默认）。
- `SingletonRequests`：仅单页请求 `{l}` 合法，对应小设备回放中“自由选择下一次
  更新哪一页”的租户。

### 统一公开配额

对同一设备形状（单元/页数量、allow-list、迁移上限均相同，仅寿命向量与当前映射
可不同）的若干可能状态，分别求保证轮数，取**最小值**作为对所有状态签发的相同
公开配额 `PublicRounds`。所有租户在完成该轮数后被统一停止，对外可观察行为一致，
从而无法据此反推真实状态。

## 公开 API

包名 `quotaiso`，无第三方依赖，仅用 Go 标准库。

| 符号 | 作用 |
| --- | --- |
| `type State` | 一个可能的设备状态：`Life []int`、`Map []int`、`Allowed [][]int`、`MaxMigration int` |
| `func NewState(life, currentMap []int, allowed [][]int, maxMigration int) (*State, error)` | 校验并规范化（去重、排序 allow-list）、深拷贝构造状态 |
| `func (s *State) EnumeratePlans(request map[int]bool) ([]Plan, error)` | 枚举一轮请求的全部可行计划，顺序确定 |
| `type Plan` | 一轮计划：`UpdateTarget`（更新页→目标单元）、`MigrationTarget`（纯迁移页→新单元）、`Written`（本轮被写单元，去重排序） |
| `type RequestKind` | `AllRequests` / `SingletonRequests` |
| `func GuaranteedRounds(initial *State, kind RequestKind) (int, error)` | 单个状态的最坏情况保证轮数 |
| `func IssueQuota(states []*State, kind RequestKind) (*Quota, error)` | 为同形状的多个状态签发统一公开配额 |
| `type Quota` | `PublicRounds int`（对外统一值）；`PerStateGuarantees()` 仅供诊断 |
| `func NewManager(state *State, quota *Quota) (*Manager, error)` | 把一个具体状态与统一配额绑定，回放租户 |
| `func (m *Manager) Deduct(request map[int]bool) (Plan, error)` | 服务一轮，返回该轮计划并推进状态；失败返回带轮次的 `*RoundError` |
| `func (m *Manager) PublicRounds() int` | 统一公开配额 |
| `func (m *Manager) CompletedRounds() int` | 已完成轮数 |
| `func (m *Manager) Plans() []Plan` | 已完成各轮计划的独立深拷贝 |
| `func (m *Manager) Snapshot() *State` | 当前设备状态的独立深拷贝 |
| `func (m *Manager) Stopped() bool` | 是否因公开配额耗尽而停止 |
| `type RoundError` | 拒绝定位：`Round int`（1 基）、`Kind RejectKind` |
| `type RejectKind` | `RejectInvalidRequest`（非法请求）、`RejectNoPlan`（合法但无可行计划）、`RejectQuotaExhausted`（公开配额耗尽，统一停止） |

`Deduct` 选择的是“使后继状态保证轮数最大”的最优可行计划（而不是贪心取第一个），
这保证在公开配额内、面对任意合法请求序列都不会中途无计划。返回的 `Plan` 与
`Plans()`、`Snapshot()` 均为独立深拷贝，调用方无法污染管理器内部状态。

## 典型用法

```go
// 同一设备的两个可能寿命状态，形状一致（2 单元、2 页、全允许、每轮最多迁移 1）。
a, _ := NewState([]int{2, 2}, []int{0, 1}, allowed, 1)
b, _ := NewState([]int{1, 1}, []int{0, 1}, allowed, 1)

quota, _ := IssueQuota([]*State{a, b}, AllRequests)
fmt.Println(quota.PublicRounds) // 1 —— 两个状态对外拿到同一个数字

mgr, _ := NewManager(a, quota)
for r := 1; r <= quota.PublicRounds; r++ {
    plan, err := mgr.Deduct(map[int]bool{0: true}) // 租户自由选择更新页
    if err != nil {
        var re *RoundError
        errors.As(err, &re)
        log.Fatalf("refused at round %d, kind=%d", re.Round, re.Kind)
    }
    _ = plan // plan.Written 中每个单元本轮只耗一次寿命
}
// 再请求会得到 RejectQuotaExhausted，且 Round 精确指向被拒轮次。
```

## 运行方法

需要 Go 1.20.2（`go.mod` 声明 `go 1.20`），无需联网、无需安装任何依赖。

```bash
go test ./...                 # 运行全部测试
go test -race ./...           # 竞态检测
go test -cover ./...          # 语句覆盖率（当前 100.0%）
go vet ./...                  # 静态检查
gofmt -l .                    # 格式检查（无输出即已规范）
```

## 验证范围（全部基于本地合成数据）

测试文件：`quota_test.go`、`property_test.go`、`errors_test.go`。

正常与边界场景：

- 单单元单页：寿命 `k` 恰能服务 `k` 轮，逐轮断言被写单元与轮次计数，下一轮在
  正确轮次触发统一停止。
- 损耗均衡：单页 + 两个不等寿命单元，利用更新时合并重映射耗尽全部 `1+3=4` 次写入，
  且不产生纯迁移记录。
- 寿命为 0 的边界：保证轮数为 0、公开配额为 0，首次调用即在第 1 轮得到统一停止。
- allow-list 限制：页被钉在寿命 1 的单元上，即使有健康备用单元保证也只有 1。
- 合并写只耗一次：更新页与迁移页在同一轮涉及同一单元时，`Written` 去重，寿命只
  减 1，并校验迁移后的映射与各单元寿命。
- 迁移预算机制：`MaxMigration=0` 时任何计划都不含纯迁移；预算为 1 时可迁到备用单元。
- 构造校验：空单元/空页、负寿命、单元重复映射、当前单元不在允许集、单元越界、负
  迁移上限、allow-list 长度/内容不一致等均被拒绝并返回错误。

题面要求的交错与隔离：

- `TestCommonQuotaIsMin` / `TestNoStateLeakageAcrossPossibleStates`：多个可能状态
  对外得到相同 `PublicRounds`，同一条请求序列在各管理器上的接受/拒绝结果与轮次
  完全一致，内部寿命向量保持独立。
- `TestInterleavedTenants`：两个不同状态的管理器交错执行，公开配额与停止轮次相同，
  私有状态互不影响。
- 拒绝定位：`TestRoundLocatorNoPlan` 分别覆盖第 1 轮的合法但无计划拒绝，以及成功
  服务一轮后在第 2 轮出现的中途拒绝，均通过 `RoundError.Round` / `Kind` 精确定位；
  非法请求（空、越界、值为 false）定位为 `RejectInvalidRequest`。

独立交叉验证（实测断言，非纸面推导）：

- `property_test.go` 中 `refValue` 是与生产求解器**独立**的暴力极小化极大参考实现，
  在 40+ 个小设备配置、两种请求族下与 `GuaranteedRounds` 逐一相等。
- `TestGuaranteeIsActuallyProvable`：对保证轮数内的**每一条**合法请求序列做穷举
  回放，断言没有任何序列在配额内被拒绝，且任何单元寿命都不会变负。
- `TestDeterministicPlans`：相同状态 + 相同请求在独立管理器上产生完全相同的计划。

实测结果：`go test ./...` 与 `go test -race ./...` 全部通过，语句覆盖率 100.0%。
