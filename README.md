# authsync — 时钟偏离令牌的重新校时准入状态机

纯 Python 3.11 标准库实现，无第三方依赖、无网络、无 I/O，不做任何密码学运算。
合成验证器的匹配结果由调用方提供，本模块只负责“证据 → 准入判定”。

## 运行

```bash
python3 -m unittest discover -s tests -v
```

（开发与验证环境：Python 3.11.6，macOS。全部用例为本地合成数据，无外部目标。）

## 模型

- 令牌按固定 `period` 秒计数格；认证台单调钟读数为 `(restart_seq, mono)`。
  认证台估计的计数格为 `mono // period`。
- 令牌相对估计值存在偏移；`OffsetInterval(low, high)` 是允许偏移区间（含端点，单位=格）。
- 合成验证器对每个被检查的计数格返回是否匹配（`VerifierReport`），
  一次“本人确认的采样” = `Sample(mono, restart_seq, report)`。
- 一次校时事务恰好收集**两个**采样。第一个读数可以对应多个候选格/偏移；
  第二个读数必须与**同一条偏移轨迹**相容，两读数之间偏移最多变化
  `max_drift` 格（默认 1）。存活末态 = 第二个读数上可通过至少一条相容轨迹到达的偏移。

## 公开 API

`authsync` 顶层导出：

| 名称 | 说明 |
| --- | --- |
| `OffsetInterval(low, high)` | 允许偏移区间，含端点；越界/空区间报错。支持 `x in interval`、`.as_tuple()`。 |
| `VerifierReport(matches)` | `{cell: bool}` 只读映射；`.matched_cells` 返回所有匹配为真的格。 |
| `Sample(mono, restart_seq=0, *, report)` | 一次本人确认采样；校验非负、类型；`.clock_key == (restart_seq, mono)`。 |
| `ResyncTransaction` | 事务证据：`txn_id`、`generation`、`allowed`、`period`、`max_drift`、`state`、`samples`、`trajectories`、`remaining_offsets`、`matched_cells`；含 `to_dict/to_json/from_dict/from_json`。 |
| `ResyncEngine(period=30, allowed=(-1,1), generation=1, consumed_cells=(), high_water=None, max_drift=1)` | 认证台状态：参数、已消费格集合、单调钟高水位。 |
| `AdmissionResult` | 每次操作的结果：`status`、`detail`、`remaining_offsets`、`trajectories`、`consumed_cells`、`newly_consumed_cells`、`matched_cells`、`transaction_state`、`generation`。 |
| `Status` | `RECORDED / READY / ADMIT / PENDING_REVIEW / REJECT_NO_MATCH / REJECT_ROLLBACK / REJECT_REPLAY / REJECT_GENERATION / REJECT_STATE`。 |
| `TransactionState` | `COLLECTING / READY / PENDING_REVIEW / ADMITTED / ABORTED`。 |
| `base_cell(mono, period)` | 认证台在 `mono` 处估计的计数格。 |
| `candidate_offsets(sample, period, allowed)` | 该采样在窗口内匹配到的偏移集合。 |
| `matched_window_cells(sample, period, allowed)` | 窗口内的匹配格。 |
| `presented_cells(sample)` | 验证器匹配到的全部格（不论是否在窗口内）。 |
| `compatible_trajectories(first, second, max_drift=1)` | 所有相容的 `(首读偏移, 二读偏移)` 轨迹。 |

### 引擎方法

- `begin() -> ResyncTransaction`：开新事务，绑定当前 `generation / allowed / period / max_drift`。
- `submit(txn, sample) -> AdmissionResult`：记录一个采样。
- `confirm(txn, *, generation=None) -> AdmissionResult`：校验令牌世代后，唯一末态则消费计数格并准入。
- `restore(payload, *, generation=None) -> (ResyncTransaction, AdmissionResult)`：
  从 `to_dict()` 或 JSON 文本恢复，先校验世代与参数，再由原始证据重算所有派生字段。

### 判定规则

1. **单末态 → 准入**：两个读数后只剩一个偏移，事务进入 `READY`，`confirm` 返回 `ADMIT`，
   消费两次读数中验证器匹配到的**全部**格（匹配即代表该口令对该格有效，无论是否落在当前窗口；
   否则后续时钟回拨可能把未消费的格重新纳入窗口）。
2. **多末态 → 保留待核**：证据指向多个末态时进入 `PENDING_REVIEW`，不消费任何格，
   `confirm` 继续返回 `PENDING_REVIEW`，需人工处理。
3. **无相容轨迹 → `REJECT_NO_MATCH`**：越界读数不记录，用户可重新采样。
4. **时钟回拨 → `REJECT_ROLLBACK`**：采样时刻必须严格递增于 `(restart_seq, mono)`，
   否则拒绝且不推进高水位；初始 `high_water` 亦可注入。
5. **已消费格 → `REJECT_REPLAY`**：`submit` 阶段发现匹配到已消费格立即拒绝；`confirm` 阶段
   再检查一次（覆盖 READY 后其他事务抢先消费的交错情形）。服务器单调钟重启并重放旧区间也无法再次放行。
6. **令牌世代 → `REJECT_GENERATION`**：`submit`、`confirm`、`restore` 均校验事务绑定的世代；
   世代变化后事务置为 `ABORTED` 且不消费任何格。`restore` 在允许确认前完成该校验。
7. **持久化证据完整性**：`restore` 依据原始采样重算偏移、轨迹、匹配格与状态，
   与载荷不一致则 `REJECT_STATE`；同 id 已准入/已中止的事务不可复活，同 id 不同证据不可覆盖，
   同 id 相同证据重复恢复返回同一活动对象（便于持有句柄的调用方继续 `confirm`）。

## 验证范围

`tests/test_state.py`（57 个用例，全部通过）覆盖：

- **正常路径**：单末态准入、首读多候选 → 二读解歧、消费集合与结果字段。
- **边界**：漂移 ±1 允许 / ±2 拒绝、窗口端点、零/负参数、空验证器结果、
  越界匹配仍被消费、单调钟相等/倒退、`restart_seq` 升/降、注入初始高水位。
- **交错**：多个事务交替提交互不影响、一事务确认后阻塞另一事务、回拨失败不推进全局高水位、
  READY 后与其他事务消费同一格的竞争。
- **待核**：多末态保持 `PENDING_REVIEW` 且不消费、跨 `restore` 仍待核。
- **回拨重放**：重启序号递增 + 单调钟重放旧格 → `REJECT_REPLAY`。
- **世代**：采集中换代、确认换代、显式传入世代、跨进程恢复时世代已变。
- **恢复完整性**：合法恢复可继续确认、改偏移/改状态/乱序样本被拒、
  恢复抬高高水位、同 id 异证据被拒、JSON 往返与畸形载荷。

未覆盖 / 不在范围内的内容（如实说明）：未做真实密码学校验、未接入真实时钟或网络、
未实现持久化存储本身（仅序列化结构）、未做并发线程安全保证。
