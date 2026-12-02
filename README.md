# feedbackverify

发送侧 ECN 反馈核验库（Go 1.20.2，仅依赖标准库）。

传输层确认帧携带包号区间和接收端三类累计计数（ECT0 / ECT1 / CE）。本库依据
固定的逐包实际发送类型，按快照号回放反馈，判断**是否存在一份逐包标记解释同时
满足所有已封口反馈**，并在每段首次确定时给出新增拥塞数；发现矛盾时返回最早
矛盾，之后核验器保持失败状态。

## 语义模型

- `NotECT` 包不参与 ECN，任何 ECN 计数都不能覆盖它。
- `ECT0`、`ECT1` 是两种可标记包，途中可保持原类型或变为 CE。
- `CE` 包发送时已经拥塞，只能保持 CE，是 CE 计数的固定下限。
- 每份反馈有独立快照号；同一快照可分多段到达，`Fin=true` 的段封口。
- 快照计数是**累计**的：覆盖范围是该快照及更早快照已确认包的并集，区间
  重叠、同一包反复确认都按集合并去重，不重复记账。
- 按快照号（而非到达顺序）回放；晚到的旧快照封口后标记为 `Late`，但仍按
  快照号插入正确位置参与一致性判定。
- 封口后的快照不可变：完全相同的重复帧幂等返回并标记 `Duplicate`，任何
  变更都是协议矛盾。

可行性判定（对每个封口快照，按快照号顺序）：

1. 三计数非负，且和等于覆盖范围内 ECN 包总数；
2. `ECT0` / `ECT1` 计数不超过覆盖范围内对应发送类型的包数；
3. `CE` 计数不低于覆盖范围内发送即 CE 的固定包数；
4. 途中标记数 `m0 = ECT0发送数 - ECT0计数`、`m1` 同理，其增量只能落在该
   快照**新覆盖**的同类包上（`0 ≤ Δm ≤ 新覆盖同类包数`），标记数永不减少。

## 公开 API

| 标识符 | 说明 |
| --- | --- |
| `type PacketType int` | 发送类型：`NotECT` / `ECT0` / `ECT1` / `CE` |
| `type Counters struct{ ECT0, ECT1, CE int64 }` | 一份快照的三累计计数 |
| `type Range struct{ Lo, Hi int64 }` | 闭区间包号 |
| `type Frame struct` | 反馈段：`SnapshotID`、`Ranges`、`Counters`、`Fin` |
| `type MarkBreakdown struct` | 新覆盖同类包的分类：`ForcedMarked` / `ForcedUnmarked` / `Ambiguous` |
| `type SegmentResult struct` | 封口结果：快照号、`Late`、`Duplicate`、`NewCovered`、`NewCE`、`NewCongestion` 及两类 `MarkBreakdown` |
| `type ContradictionError struct` | 最早矛盾，含 `Code`、`SnapshotID`、`Detail` |
| `func New(packetTypes []PacketType) *Verifier` | 按逐包发送类型构建核验器 |
| `func (*Verifier) Process(Frame) ([]SegmentResult, error)` | 送入一段反馈；非 Fin 段返回空，封口时返回本次新确定的结果列表 |

矛盾码（`ContradictionError.Code`）：

`ErrUnknownPacket`、`ErrBadRange`、`ErrCounterMismatch`、`ErrSealedMutation`、
`ErrECT0Overflow`、`ErrECT1Overflow`、`ErrCEMinimumViolation`、`ErrCounterSum`、
`ErrMarkDelta`、`ErrVerifierFailed`。

`NewCongestion` 为途中新增拥塞数：`NewCE` 减去新覆盖包中发送即 CE 的数量
（即两类可标记包的标记增量之和）。

## 运行方法

```sh
go test ./...                 # 全部测试
go test -race ./...           # 竞态检测
go test -count=100 ./...      # 重复稳定性
go test -cover ./...          # 覆盖率（本地实测 100.0% 语句覆盖）
go test -v ./...              # 列出全部用例
```

无外部依赖，不需要联网，不需要安装任何模块。

## 验证范围（本地合成数据）

全部数据均为测试内构造，不访问任何真实目标：

- 正常多快照回放、逐段封口前不确定、封口时一次性核验；
- 区间重叠、同包反复确认、后续快照重复同一覆盖：去重且零增量；
- 旧快照晚到、快照段交错到达：按快照号回放并正确标记 `Late`；
- 完全重复帧幂等（`Duplicate`），封口后任何变更报 `ErrSealedMutation`；
- 全部矛盾码：未知包号、非法区间、段间计数漂移、ECT 溢出、CE 固定下限、
  计数和不符、无新包却增加标记、标记数回退、负数计数、失败粘性；
- 强制标记 / 强制未标记 / 歧义三分类，含单包批次与饱和批次；
- 确定性随机性质测试（固定种子）：200 包 × 25 快照的可行轨迹必然被接受，
  且全程 `NewCongestion` 之和等于实际标记的可标记包数；四类计数篡改必然
  被拒绝。

已实测：`go test ./...`、`-race`、`-count=100` 全部通过，语句覆盖 100%。
`go vet` 在本环境需要额外授权未运行；代码已通过 `gofmt`。
