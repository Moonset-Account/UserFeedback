# 有状态服务轻量缩容控制器（statefulscaledown）

一个只依赖 Go 标准库的轻量缩容控制器，以**模拟的集群事件**作为输入，
每次调用 `Plan` 输出下一批可安全发起的卷迁移准备（`Prepare`）与副本删除
（`Delete`）动作。无网络、无时钟、无后台 goroutine，所有推进都由事件与
`Plan` 调用显式驱动，便于确定性测试。

## 解决的问题与安全不变量

控制器围绕以下题面规则设计，并逐条由测试锁定：

1. **预备阶段副本仍算现存**：副本进入 `Preparing` / `Prepared` /
   `DeletePending` 后，在删除确认（`DeleteAckEvent`）前始终计入现存副本，
   参与即时的机架分布统计。
2. **迁移回执只能对应原卷世代**：发起 `Prepare` 时快照该副本当时的
   `VolumeGeneration`；回执的世代、分区必须与快照完全一致，否则视为迟到/
   无效回执，拒绝并计入 `StaleReceipts`，不改变任何状态。
3. **跨机架重新调度即时重算可用分区**：`ReplicaRackMoveEvent` 更新机架后，
   下一次 `Plan` 与 `Status` 都按新机架核算每个卷分区的不同机架数；
   不满足安全约束的分区不再新增准备，**已在途动作不取消**。
4. **未确认动作计入预算**：`Preparing`（在途 Prepare）与 `DeletePending`
   （在途 Delete）共同占用并发预算；`Prepared` 没有在途动作，不占预算。
5. **目标回升保留已迁移卷**：回升时撤销未确认的在途准备、取消尚未发起的
   删除，但已确认迁移的卷进入保留池（`RetainedVolumes`），可通过
   `AttachVolumeEvent` 重新挂接到扩容出的新副本；在途删除无法撤回。
6. **主副切换推进卷世代**：切换使新主卷世代 +1，并作废该分区中所有旧世代
   的在途准备（候选撤销、预算释放）；旧世代的迟到回执随后被拒绝。

### 准入控制（安全核算）的关键语义

新增准备动作时，幸存者集合按「**所有在途移除全部完成后**」的收敛状态计算：
显式排除候选自身、已删除副本以及已在删除流水线中的副本，再校验

- 幸存副本数 ≥ `MinReplicasPerPartition`
- 幸存副本占用的不同机架数 ≥ `MinDistinctRacks`

这保证多个在途动作各自安全时，合起来也不会突破故障域下限
（避免「逐个看都安全、合起来击穿机架约束」的问题）。

## 公开 API

### 构造与配置

| 签名 | 说明 |
| --- | --- |
| `New(cfg Config, target, budget int) (*Controller, error)` | 创建控制器；`Config{MinDistinctRacks, MinReplicasPerPartition}` 为静态安全下限 |
| `(*Controller).AddReplica(r Replica) error` | 接入现存副本（初始搭建或回升扩容），新副本必须为 `Active` |

### 决策与事件

| 签名 | 说明 |
| --- | --- |
| `(*Controller).Plan() []Action` | 输出下一批可发起的动作并推进内部流水线；无新事件时幂等返回空 |
| `(*Controller).ApplyEvent(Event) error` | 应用一个模拟集群事件 |

`Action` 字段：`Kind`（`ActionPrepare`/`ActionDelete`）、`Replica`、
`Partition`、`VolumeGeneration`（准备动作快照的原卷世代）。

事件类型（均在 `events.go`）：

- `ScaleTargetEvent{Target}` — 变更期望现存副本总数
- `BudgetEvent{Budget}` — 变更并发动作预算
- `ProgressEvent{Replica, Progress}` — 卷压缩准备进度（0–100，仅观测，不替代回执）
- `SwitchoverEvent{Partition, NewPrimary}` — 主副切换，推进新主卷世代
- `MigrationReceiptEvent{Replica, Partition, VolumeGeneration}` — 卷迁移确认回执
- `DeleteAckEvent{Replica}` — 删除完成确认
- `ReplicaRackMoveEvent{Replica, NewRack}` — 跨机架重新调度
- `ReplicaAddedEvent{Replica}` — 新副本接入
- `AttachVolumeEvent{RetainedReplica, NewReplica}` — 保留卷重新挂接

### 状态观测

| 签名 | 说明 |
| --- | --- |
| `(*Controller).Status() Status` | 只读快照：现存数、流水线数、在途数、stale 计数、各分区机架/副本统计、保留卷 |
| `(*Controller).Replica(id) (Replica, bool)` / `Phase(id) (Phase, bool)` | 单副本查询 |
| `(*Controller).RetainedVolumes() []MigratedVolume` | 保留的已迁移卷 |
| `(*Controller).StaleReceipts() int` / `Target() int` / `Budget() int` | 计数器与配置访问器 |

副本阶段 `Phase`：`Active → Preparing → Prepared → DeletePending → Deleted`。

## 典型事件流（与测试对应）

```
AddReplica × N
Plan()                          → 输出 Prepare[]（受安全下限与预算约束）
ProgressEvent                   → 仅更新观测进度
ReplicaRackMoveEvent            → 即时重算分区机架，在途动作保留
MigrationReceiptEvent(世代匹配)  → Preparing 转 Prepared，卷入保留池
  └─ 世代不匹配/迟到             → 拒绝，StaleReceipts++
Plan()                          → 输出 Delete[]（预算内可与新 Prepare 同批）
DeleteAckEvent                  → Deleted，现存数下降
SwitchoverEvent                 → 新主世代 +1，旧世代在途准备作废
ScaleTargetEvent(回升)          → 撤销未确认准备，保留已迁移卷
ReplicaAddedEvent + AttachVolumeEvent → 保留卷挂接到新副本
```

## 运行方法

要求 Go 1.20.2（仅用标准库，无外部依赖，禁止联网安装依赖）：

```bash
go test ./...              # 运行全部测试
go test -race ./...        # 竞态检测
go test -cover ./...       # 覆盖率（当前 99.6%）
go test -v ./...           # 列出每个用例
go test -run TestInterleavedLateReceiptAndRackReallocation -v .
```

## 验证范围（本地合成数据，无真实目标）

全部输入均为测试内构造的合成集群：2 个卷分区、各 3 副本跨 3 机架
（`p1a/p1b/p1c`、`p2a/p2b/p2c`），初始卷世代 1。共 23 个测试用例：

- **核心交错场景** `TestInterleavedLateReceiptAndRackReallocation`：
  完整演示「回执迟到（含主副切换导致世代推进）× 机架重新分配」交错，
  断言最终安全收敛到目标、stale 回执被拒、回升后保留卷重新挂接、
  最终机架分布恢复 3 机架。
- **正常流程**：完整 准备→回执→删除→确认 链路与阶段计数。
- **预算边界**：预算 0 阻塞、在途动作占预算、预算动态调整、
  同批 Delete+Prepare 混合动作、删除阶段预算节流（break 不阻断准备阶段）。
- **机架/副本下限**：机架塌缩阻止新准备、机架恢复自动放行、
  在途候选不被当作幸存者、每分区最少副本数优先于缩容目标。
- **卷世代**：错误世代/未知副本/重复/分区不符回执全部拒绝计数；
  主副切换作废旧世代在途准备，世代 2 的重新准备与回执生效；
  回升撤销后的迟到回执仍被拒绝。
- **目标回升**：未确认准备撤销、Prepared 删除取消但卷保留、
  在途删除不可撤回、保留卷挂接与重复挂接报错。
- **输入校验与错误分支**：非法配置、未知副本、越界进度、非法切换/
  重调度/挂接等均返回错误且不污染状态。
- **确定性**：所有副本遍历按 ID 排序，无事件时重复 `Plan` 幂等。

## 明确不做的事

- 不发起任何真实网络调用、不读取凭据、不安装依赖。
- 不生成或执行任何利用/入侵/攻击/规避载荷；控制器只实现题面规定的
  防御性安全判断（机架故障域、副本下限、卷世代校验、预算约束）。
- 不内置时钟与重试调度：回执迟到、重调度等都由测试通过事件顺序显式模拟。
