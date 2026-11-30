# normstats — 同步归一化统计

`normstats.py` 是协调器侧的同步归一化统计模块，用 Python 3.11.6 标准库实现，
无第三方依赖。它把一个逻辑训练步在多个工作者上拆成微批（最后一份可能带填充）
上报的按通道摘要，折叠成：

* 该逻辑步全部**有效样本**的**总体方差**（归一化用）；
* 持久运行的**无偏样本方差**，**每个逻辑步只更新一次**，有效样本总数不足二时
  方差保持原值；
* 协调器的改派 / 整步取消语义，晚到的旧尝试会被识别为过期；
* 追加式提交日志，崩溃后从日志恢复，且**不会**重复应用动量式的步更新。

## 运行测试

```sh
python3 -m unittest discover -s tests -v
```

## 公开 API（`normstats`）

### 输入记录

| 名称 | 说明 |
| --- | --- |
| `ChannelSummary(count, total, sum_sq, mask_groups=...)` | 某通道在一个微批里的充分统计。`count` 是**有效**样本数；填充样本不计入 `total`/`sum_sq`。`mask_groups` 记录各掩码分组的样本数（含填充），累加性是跨微批相加。保留组名 `"valid"` 若出现必须等于 `count`。全填充通道写作 `count == 0`（`total`、`sum_sq` 必须为 0）。 |
| `Attempt(logical_step, slot, attempt_no, channels)` | 一个工作者对一个微批槽位的一次尝试。`channels` 是 `{通道名: ChannelSummary}`。 |
| `channel_summary(valid, padding=0, **groups)` | 便捷构造：由原始有效样本 + 填充数生成 `ChannelSummary`。 |
| `summarize(values)` | 由有效样本返回 `(count, total, sum_sq)`。 |

### 协调器 `Normalizer(log_path=None)`

| 方法 | 说明 |
| --- | --- |
| `announce(step, micro_batches)` | 声明逻辑步的微批槽位。`micro_batches` 可为槽位数（自动编号 `1..n`）或显式槽位 id 序列。重复声明同一集合是幂等的；不同集合报 `StepStateError`。 |
| `submit(attempt) -> SubmitResult` | 提交一个微批报告。`status` ∈ `accepted / replaced / duplicate / stale`，过期时的 `reason` ∈ `unknown_step / step_cancelled / step_committed / unknown_slot / superseded`。 |
| `reassign(step, slot) -> int` | 改派一个微批，返回**新尝试号**；`<=` 该号的尝试从此过期，该槽位已接受的旧尝试被丢弃。 |
| `cancel(step)` | 取消整步。被取消步的样本永不进入运行统计；`commit` 会报错，晚到报告为 `step_cancelled`。幂等。 |
| `tick(decisions, reports)` | 一拍内按**先决策、后报告**的固定顺序处理。决策为 `(REASSIGN, step, slot)` 或 `(CANCEL, step)`。这实现“改派与旧尝试报告同拍到达”的语义：旧报告在本拍内即为过期。 |
| `commit(step) -> CommitResult` | 收齐后关闸并折叠进运行统计。**幂等**：已提交再次调用返回原结果、不重复折叠。未收齐、已取消、或早于更早的未关闭步时报 `StepStateError`。 |
| `stats(step) -> StepStats` | 该步当前（未收齐时为部分）统计。 |
| `sibling_stats(step, slot) -> StepStats` | 仅**其他**槽位贡献的统计；配合 `combine(...)` 让工作者先归一再折叠自身。读的是各槽位当前接受的尝试，被改派的旧尝试自动失效。 |
| `running(channel) -> RunningState` | 该通道持久运行统计。 |
| `running_variance` 见 `running(channel).variance` | 无偏样本方差。 |
| `step_status / is_cancelled / closed_steps / steps / slots / current_attempt` | 只读查询。 |
| `snapshot()` | 当前状态的纯数据副本（诊断/测试用）。 |

### 输出

* `ChannelStepStats(channel, count, total, sum_sq, mean, population_variance, mask_groups)`
  —— 该步某通道的归一化统计。有效数为 0 时 `mean`/`population_variance` 为 `None`。
* `StepStats(logical_step, channels)` —— 可按通道下标访问、`in` 判断。
* `RunningState(channel, count, mean, m2, variance)` —— `variance` 为无偏样本方差。
* `CommitResult(logical_step, stats, running, updated_channels, skipped_channels, held_channels)`
  —— `skipped_channels` 记录**本步完全无有效样本**（全填充）的通道（`"all_padding"`）；
  `held_channels` 记录本步已折叠、但累计有效数仍不足二、因而**方差保持原值**的通道
  （`"fewer_than_two_running"`）。

### 辅助

* `combine(*parts: StepStats) -> StepStats` —— 用并行合并公式合并若干步统计。
* 常量：状态 `OPEN / COMMITTED / CANCELLED`，提交状态 `ACCEPTED / REPLACED / DUPLICATE / STALE`，
  决策 `REASSIGN / CANCEL`。
* 异常：`StatsError`（基类）、`ValidationError`、`StepStateError`、`ConflictError`、
  `CorruptLogError`、`IncompleteSiblings`。

## 语义约定

### 归一化（每步）

一步的归一化用该步**全部有效样本**的总体方差：

```
mean = total / count
population_variance = sum_sq / count - mean^2
```

这是把该步所有被接受微批的有效样本集中到单进程后算出的同一数值（测试以此对照）。
填充样本不计入；某个通道在某步全为填充时该步无归一化统计（`None`）。

### 持久运行方差（跨步）

运行方差是无偏样本方差（`m2 / (count - 1)`），**每个逻辑步只折叠一次**。
折叠用 Welford 并行合并：

```
delta  = mean_b - mean_a
m2     = m2_a + m2_b + delta^2 * n_a * n_b / (n_a + n_b)
count  = n_a + n_b
mean   = mean_a + delta * n_b / (n_a + n_b)
variance = m2 / (count - 1)        # count >= 2 才有定义
```

* 每步只折叠一次：`commit` 幂等；过期/重复报告不进运行统计；日志回放只回放提交记录
  且带绝对快照校验。
* **有效数不足二时保持原值**：若折叠后的累计 `count < 2`，`variance` 保持折叠前的值，
  但 `count`/`mean`/`m2` 仍累积，使之后任一步再次折叠时，等价于把所有样本一次性折叠
  （因此最终运行方差与单进程参照一致）。全填充通道（`count == 0`）完全不折叠。

### 改派、取消与过期

* 每个微批槽位有单调递增的尝试号；`reassign` 发放下一个尝试号并使 `<=` 它的旧尝试过期。
* 报告过期条件：未知步 / 已取消 / 已提交 / 未知槽位 / 尝试号低于当前最小值。
* 同一尝试号重复、内容相同 → `duplicate`（不计数）；内容不同 → `ConflictError`。
* `tick` 中决策先于报告，故“改派与旧尝试报告同拍”时旧报告本拍即过期。

### 崩溃恢复

* 所有变更（`announce / accept / reassign / cancel / commit`）追加到 JSON-lines 提交日志，
  每行带 CRC32 校验、序列号严格递增，写入后 `fsync`。
* 重启时按顺序回放。提交记录本身携带该步折叠后的**绝对运行快照**及该步统计，
  回放据此校验一次且仅一次应用——重复的提交记录被幂等跳过，**不会重复应用**。
* 尾部未换行的残缺记录视为未落盘，被丢弃并从日志中截断，避免与后续追加粘连；
  中间损坏记录报 `CorruptLogError`。
* 关闭顺序强制按声明先后：早于未关闭步提交会报错，保证跨步折叠顺序确定、可回放。

## 验证范围

`tests/` 下全部为本地合成数据，不联网、不读凭据、无第三方依赖。

* `test_barrier.py` —— 不等大微批、多通道、部分统计、幂等提交、按声明顺序关闭、
  `combine` 与屏障统计一致；运行方差的无偏性、逐步性与“不足二保持原值”。
  与单进程参照（`tests/reference.py`）对照。
* `test_coordination.py` —— 乱序报告、过期识别、连续改派、重复与冲突、取消、
  同拍改派/取消/报告。
* `test_masks.py` —— 填充排除、某通道全填充、全填充保持运行值、缺通道、
  单有效样本、空步，以及输入校验边界。
* `test_recovery.py` —— 重启恢复运行状态、恢复后提交不重复应用、开步跨崩溃存活、
  取消粘性、尾部残缺忽略并截断、中段损坏报错；以及**不平等微批 + 全填充通道 +
  同拍改派**三类交错轨迹与单进程结果对照，和交错中途崩溃后与未崩溃运行逐值一致。
* `test_differential.py` —— 多个固定种子驱动的随机轨迹（步 ≥ 6，含改派与取消），
  逐步归一化统计、最终运行方差均与单进程参照对照，并验证恢复后状态逐值相等。

以上断言均由实际执行通过；未做真实分布式/网络或真实训练框架的端到端验证。
