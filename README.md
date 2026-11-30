# delayq — 多租户延迟队列（按业务日历派发）

纯 Go 标准库实现，无任何外部依赖，可完全离线运行。模块路径 `feedback.studio/delayq`，
代码位于 `delayq` 包。所有时间处理自给自足：本地挂钟读数（`LocalClock`）通过显式
构造的合成时区（`Zone`）解析为 UTC 绝对时刻，测试不依赖宿主机 tzdata，结果确定可复现。

## 领域模型与关键语义

### 1. 消息三要素与本地时刻

每条 `Message` 永久携带：

- `OriginalLocal LocalClock`：业务方给出的**原始本地时刻**（日期 + 时分秒 + 纳秒 + `Fold`）；
- `MaxLate time.Duration`：可接受的迟到范围，以**本地挂钟坐标**度量；
- `CalendarVersion int`：当前排期所依据的日历版本。

`LocalClock.Fold` 用于夏令时回拨产生的重复时段：`Fold=0` 取第一次（较早、夏令时偏移）
出现，`Fold=1` 取第二次（较晚、冬令时偏移）出现。

### 2. 合成时区与 DST 空缺/重复

`Zone` 由若干 `Transition{At, OffsetBefore, OffsetAfter}` 构成。`Zone.Instant` 把本地
读数解析为绝对时刻，返回 `Resolve{Kind, Instant, ChosenOff, GapAdjusted}`：

- `ResolveNormal`：读数唯一存在；
- `ResolveGap`：读数因春令时前跳而**不存在**，按策略前推到第一个合法时刻并置
  `GapAdjusted=true`；
- `ResolveRepeated`：读数因秋令时回拨而**存在两次**，由 `Fold` 选择具体哪一次。

测试用的 `testZone()`（仅测试代码）把春令时跳变安排在周一本地 02:00→03:00、
秋令时回拨安排在周一本地 02:00→01:00，使空缺与重复时段都落在工作日，便于与日历
窗口组合验证。

### 3. 业务日历与重算策略

`Calendar` 是某租户某版本的不可变日历：`Zone` + 每日值班 `Window`（支持跨夜，结束
时刻早于开始即归属次日）+ 节假日集合。`Calendar.Schedule` 的规则：

1. 本地读数先经时区解析（gap 前推、重复按 Fold）；
2. 节假日与周末整体跳过到下一工作日；
3. 早于窗口起点则等到起点；落在窗口内保持原时刻；到达或晚于窗口结束（结束为排他
   边界）则滚到下一工作日窗口；跨夜窗口在凌晨会先检查“前一工作日开启、仍在开放”
   的窗口；
4. 迟到量 = 调度后本地读数与**原始本地读数**的挂钟差；超过 `MaxLate` 返回
   `ErrExpired`，消息进入终态 `expired`。用本地坐标度量可避免 DST gap 下把跳掉的
   偏移重复计入迟到。

`Queue.PublishCalendar` 发布新版本时：

- **仅重算 `queued` 消息**；已经 `leased`（交给消费端但未确认）的消息保持其**初次
  派发身份**与租约，直到被确认、退回或租约过期；
- 版本号必须严格递增，且不允许更换时区身份（本地时刻需保持可比），否则返回
  `ErrCalendarConflict`；
- 重算后超出迟到范围的消息直接进入 `expired`，并在返回的 `PublishResult` 中计数。

### 4. 尝试身份与幂等

- 入队按 `(租户, 幂等键)` 幂等：重复入队返回既有记录，不产生第二个 `enqueued` 事件。
- 尝试身份由幂等键与单调尝试号确定性派生：`AttemptID = "tenant:key#attempt"`，首次
  派发恒为 `#1`。
- 消息被 `Nack` / `Preempt` / 租约过期回收后，从**同一幂等键**派生明确的新尝试
  （`#2`、`#3`……）再按当前日历排期；旧尝试身份此后永久不可结算。

### 5. 工作者抢占租约与版本发布并发

每次派发都授予一个 `Lease{Attempt, Fence, Worker, GrantedAt, ExpiresAt}`，其中
`Fence` 是队列内全局单调递增的**围栏令牌**。结算（`Ack`/`Nack`/`Preempt`）必须通过
`AttemptRef` 同时匹配尝试身份、围栏令牌、工作者与有效期，校验顺序为：

存在性 → 尝试身份 → 生命周期状态 → 围栏/工作者 → 租约过期。

因此**过期工作者无法结算新尝试**：租约过期后其引用先因 `ErrLeaseExpired` 被拒；
回收并重新派发后，旧引用再提交会因尝试号/令牌不匹配（`ErrAttemptMismatch` /
`ErrFenceMismatch`）被拒。`ReclaimExpired` 负责扫描并回收过期租约，回收即派生新
尝试并按当前日历重排。

### 6. 可恢复事件序列

每次状态迁移都向只追加日志写入一条 `Event`（带全局单调 `Seq`）。`Replay(events)`
重放重建终态并审计**遗漏与重复**，检测：

- 序列号重复 / 非严格递增；
- 孤儿事件（无前置 `enqueued` 的结算/排期事件）；
- 同一 `(租户,键)` 重复入队；
- 引用了尚未派生的尝试号（nack/reclaim 链缺失 = 遗漏）；
- 同一尝试身份在未退回时被重复派发；
- 生命周期非法转移（终态后再派发、非租约态结算等）；
- 结算围栏令牌与授予令牌不一致。

发现异常时返回部分重建结果 **和** 聚合错误（`errors.Join`），两者都可检查。

## 公开 API 速览

| 类型/函数 | 作用 |
| --- | --- |
| `NewQueue(clock Clock) *Queue` | 建队；生产用 `SystemClock{}`，测试用 `*VirtualClock` |
| `(*Queue).PublishCalendar(*Calendar) (PublishResult, error)` | 发布日历新版本并重算在队消息 |
| `(*Queue).Enqueue(tenant, key, payload, original, maxLate)` | 幂等入队并立即排期 |
| `(*Queue).Dispatch(worker, ttl) (*Lease, *Message, error)` | 取最早到期的一条并授予租约 |
| `(*Queue).DispatchN(worker, ttl, max)` | 批量派发 |
| `(*Queue).Ack/Nack/Preempt(AttemptRef) error` | 结算 / 退回 / 抢占，均受围栏保护 |
| `(*Queue).ReclaimExpired(limit int) ReclaimReport` | 回收过期租约并派生新尝试 |
| `(*Queue).Events() []Event` / `Snapshot() []*Message` / `Message(...)` / `Stats()` | 只读观测（均为防御性拷贝） |
| `NewCalendar(...)` / `(*Calendar).Schedule(LocalClock, maxLate)` | 日历构造与排期计算 |
| `NewZone(...)` / `(*Zone).Instant(LocalClock)` / `(*Zone).Local(time.Time)` | 合成时区与本地↔绝对转换 |
| `Replay([]Event) (*ReplayResult, error)` | 事件重放与遗漏/重复审计 |
| 哨兵错误 | `ErrNotFound` `ErrWrongState` `ErrLeaseExpired` `ErrFenceMismatch` `ErrAttemptMismatch` `ErrNoCalendar` `ErrCalendarConflict` `ErrExpired` `ErrNoReadyMessage` |

## 运行方法

```bash
# 常规测试（题目要求）
go test ./...

# 竞态检测
go test -race ./...

# 覆盖率
go test -cover ./...

# 格式化检查（应无输出）
gofmt -l .
```

仅使用 Go 1.20 标准库，`go.mod` 无 require 项，无需联网、无需安装依赖。

## 验证范围（本地合成数据）

测试共 **50 个测试函数**，全部通过；`go test -race` 通过，并发用例在竞态检测下
连跑 5 轮无数据竞争；语句覆盖率约 **97%**，剩余未覆盖为正常输入不可达的防御分支
（排期不收敛、内部构造错误的 panic 等）。覆盖维度：

- **时区/DST**：普通唯一时刻、春令时 gap 前推与标记、秋令时重复时段两种 Fold 的
  绝对时刻与偏移、转换边界前后的偏移取值、本地↔绝对往返；
- **日历排期边界**：窗口内保持、早于窗口移到起点、窗口结束排他滚次日、周末跳周一、
  节假日跳过、节假日取消后重算、跨夜窗口（命中前一工作日窗口 / 错过后归属当日新
  窗口）、迟到上限过期、gap 与 Fold 与窗口的组合；
- **队列生命周期**：幂等入队、到期前不可派发、最早时刻优先、批量派发、ack/nack/
  preempt、过期租约拒付、回收派生新尝试、重派发令牌严格递增、多租户隔离与身份
  不碰撞；
- **日历并发重算**：发布新版本只动 `queued`、`leased` 保持初次身份且旧租约仍可结算、
  延长值班窗口把派发时刻提前、新增节假日导致超迟到范围而过期、版本回退/换时区被拒；
- **围栏与交错**：错误令牌/错误工作者/错误尝试号分别命中对应哨兵错误、过期工作者
  在回收与重派发后均无法结算新尝试；
- **事件重放审计**：干净流往返、截断流恢复为 leased、孤儿事件、重复派发、序列号
  重复/乱序、尝试派生链缺失（遗漏）、围栏不符、重复入队、终态后再派发、未知事件；
- **真实 goroutine 交错**：8 个工作者派发/结算、持续发布日历新版本、定时回收过期
  租约并发运行 200 条消息，断言全部进入终态、每个围栏令牌全局唯一、每个尝试身份
  恰好派发一次、完整事件日志通过 `Replay` 审计无异常。

## 边界与取舍说明

- 进程内内存实现，事件日志与消息不持久化到磁盘；`Replay` 面向“从中途恢复的事件
  序列”这一抽象，输入可以是任何 `[]Event`（测试中即通过构造残缺/被篡改序列验证）。
- 时区为显式合成模型而非系统 tzdata，目的是让 DST gap/重复在离线环境下确定可控；
  生产接入时可在适配层把 IANA 时区转换为等价 `Transition` 序列。
- 迟到量按本地挂钟坐标计算，语义是“业务方感知的本地延迟”，避免 DST 跳变被重复
  计入；若业务需要绝对时长语义，可在适配层调整 `bounded` 的比较基准。
