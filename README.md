# 分布式静止检测（quiescence detection）

事件总线在一轮规则计算结束后，需要向调用方给出“全部派生工作都处理完”的回执。
本模块实现一个**增量式静止检测器**：只根据各节点已收到的事件和消息携带的元数据推进，
不查看未来投递记录；当某一轮内所有参与者空闲且因果链上不存在未归还的工作时，
才允许向发起者承诺静止。

## 模型

- **参与者（节点）** 通过工作消息协作。每条消息携带：`msg_id`、`round`（轮次）、
  `src`、`dst`、可选的 `parent`（处理哪条消息时派生出它）。
- 消息与确认**可乱序、可重送**。每份物理副本由 `(msg_id, copy)` 标识，
  同一副本的重复观测被去重。
- **确认可能先于某份重送副本抵达**：ack 一旦被观测即视为工作已归还，
  即使对应副本的投递事件尚未被观测到。
- 处理一条工作消息可**派生子消息**（`Send` 事件的 `parent` 指向被处理的消息），
  形成因果树。
- 节点可以**多次转为空闲又被在途消息唤醒**。
- **跨轮消息按轮次隔离**：状态、因果链、静止判定均按轮次维护，
  子消息的 `parent` 必须属于同一轮。

**静止条件**（某一轮）：所有参与者在该轮空闲，且该轮每条消息的每个已发送副本
都已被确认（因果树上没有未归还的工作）。二者缺一不可——所有节点一度都空闲、
但链路上尚有未确认工作时，检测器必须继续等待。

## 公开 API（`quiescence.py`）

### 事件类型（frozen dataclass）

| 类型 | 字段 | 含义 |
|---|---|---|
| `Send` | `msg_id, round, src, dst, parent=None, copy=0` | 某副本被发送（首发或重送） |
| `Deliver` | `msg_id, copy=0` | 某副本送达目的节点 |
| `Ack` | `msg_id, copy=0` | 某副本的确认被观测到 |
| `Idle` | `node, round` | 节点报告该轮本地无工作 |

### `QuiescenceDetector(participants, initiator)`

增量检测器，逐事件喂入：

- `apply(event)` — 推进一个事件；与已观测历史矛盾时抛 `TraceError`，
  重复副本观测被静默去重。
- `is_quiescent(round)` / `is_idle(node, round)` / `active_nodes(round)` —
  静止与空闲查询。
- `outstanding(round)` — 仍有未确认副本的消息 id。
- `outstanding_chains(round)` — 未归还工作的**因果链**（从根消息到未归还消息）。
- `has_activity(round)` — 该轮是否已观测到任何事件。

### 轨迹检查

- `first_quiescence_event(participants, initiator, events, round)`
  → `(index, event) | None`：首次能向发起者承诺静止的本地事件；
  判定只依赖已观测前缀。某轮至少有一个事件后才参与判定。
- `check_trace(participants, initiator, events, rounds=None)` → `TraceReport`：
  检查整条轨迹，收集非法事件（`errors`，跳过并继续），
  并报告每轮的首次静止事件、轨迹末尾的未归还因果链、仍唤醒的节点与静止状态。

### 偏序枚举

- `enumerate_delivery_orders(messages, dependencies=())`：对**最多 6 条**
  （`MAX_ENUMERATED_MESSAGES`）工作消息的偏序，枚举全部合法送达顺序
  （线性扩展）。`dependencies` 为 `(before, after)` 对；有环、超 6 条、
  引用未知消息时抛 `ValueError`。
- `parent_dependencies(pairs)`：由 `(msg_id, parent)` 对生成
  `(parent, child)` 依赖（父消息须先于派生子消息送达）。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

仅使用 Python 3.11 标准库，无第三方依赖。

## 验证范围（tests/test_quiescence.py，30 个用例）

- **正常场景**：单消息一轮到达静止；静止首次事件的位置正确。
- **派生工作**：所有节点一度空闲但子消息未确认时**不判静止**，
  未归还工作的因果链（含多级 `m1→m2→m3`）正确输出；
  子消息确认并空闲后才首次静止。
- **乱序与重送**：确认先于重送副本抵达仍计为已归还；迟到的重复副本
  重新唤醒节点、打破并再次恢复静止；重复 send/deliver/ack 去重；
  不同副本的乱序观测。
- **轮次隔离**：第 1 轮静止不受第 2 轮在途工作影响；跨轮 parent 被拒绝。
- **轨迹校验**：未知消息投递、未发送副本的 ack/投递、元数据冲突、
  未知参与者、未知 parent 均抛 `TraceError`；`check_trace`
  收集错误并继续扫描。
- **无未来窥探**：首次静止判定只依赖前缀，后续事件不影响已给出的承诺。
- **偏序枚举**：单约束、链、全独立（6 条 = 720 种）、菱形偏序；
  环、超过 6 条、重复 id、未知引用的拒绝。
