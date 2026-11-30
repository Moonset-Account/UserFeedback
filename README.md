# progress_tracker

基于**二维乘积序时钟**的流式算子图进度跟踪模块。引擎把时间记作
`(batch, iteration)` 批次号/迭代号对；`a` 只有在**两个坐标都不大于** `b`
时才在 `b` 之前。互不可比的时间（例如 `(0, 5)` 与 `(5, 0)`）称为不一致（inconsistent）。

模块读取：

1. 一个小型算子图（算子节点 + 每条边的时间变换）；
2. 仍未处理的消息（未送达的 in-flight 消息）；
3. 各算子仍持有的发送能力（capability）。

并回答三个问题：

- 对某个输出端，**未来仍可能到达的最小时间反链**是什么？
- 一组已产生的结果能否**最终封存**？若不能，哪些可以先行释放（部分封存）？
- 一条消息能否与其**派生工作原子地**一并结算？

---

## 公开 API

从 `progress_tracker` 顶层导入全部公开符号。

### 时间与值对象（`progress_tracker/model.py`）

| 符号 | 说明 |
| --- | --- |
| `Time(batch, iteration)` | 二维时间。`leq` / `lt` / `inconsistent` / `join` / `meet` / `step`。`order=True` 仅用于**展示排序**，不是发生先于关系。 |
| `FUTURE` | 下界 `Time(0, 0)`，`<=` 任何时间。 |
| `TimeBounds(lower, upper)` | 有限二维上界盒。`contains(t)`、`clamps(t)`（仅查上界）。 |
| `Edge(source, target, delta=(0,0), feedback=False)` | 带时间变换的边。`delta` 为 `(1,0)` 递增批次、`(0,1)` 递增迭代、`(0,0)` 保持原值；允许单轴大步长如 `(2,0)`，**禁止**两坐标同时递增。 |
| `Message(source, target, time)` | 未处理消息。 |
| `Capability(operator, time, clamp, status=..., parent=None)` | 发送能力，可发送 `[time, clamp]` 内的时刻。`degrade(time=?, clamp=?)` 只能收缩区间；`split(n)` 派生同区间子能力；`release()` 变为不可发送。`permits(t)` 是唯一放行判据。 |
| `Antichain(times)` | 规范化的**极小反链**（未来最小时间集合）。`times`、`covers(t)`、`elements_below(t)`、`is_consistent(t)`、`greatest()`、`add`/`add_all`/`union`/`drop`。 |
| `ProductOrder(times)` | 可变前沿助手，`advance_to(t)` 推进并返回被取代的旧前沿点。 |

### 引擎（`progress_tracker/tracker.py`）

| 符号 | 说明 |
| --- | --- |
| `ProgressTracker(bounds; max_states=...)` | `bounds` 可为 `TimeBounds` 或上界 `Time`。 |
| `add_operator(name)` / `add_edge(edge)` / `declare_output(name)` | 构图。`feedback=True` 的边必须闭合已有环；普通边不得闭合成环。 |
| `add_message(msg, out_of_bounds="discard")` | 读入未处理消息；越界消息丢弃并返回 `None`（`"raise"` 则抛 `OutOfBoundsError`）。返回消息 id。 |
| `add_capability(id, cap)` / `capabilities(op)` / `capability(id, op)` | 读入/查询能力。 |
| `degrade_capability(id, op, time=?, clamp=?)` / `split_capability(id, op, n)` / `release_capability(id, op)` | 降级 / 拆分 / 释放。 |
| `unprocessed()` / `remove_message(id)` | 查询、取消未处理消息（用于删除滞留点）。 |
| `pending(output)` | **未来仍可能到达的最小时间反链**（`Antichain`）。 |
| `settle(message_id)` | 原子结算：送达消息 + 产生结果 + 派生后续消息同属一个事件。返回 `Settlement`。 |
| `results(output)` | 已产生结果（`Result` 元组）。 |
| `seal(output, bound, *, pending=None, results=None)` | 判断能否封存；返回 `SealReport`。 |
| `can_seal(...)` | `seal(...).sealed` 的便捷形式。 |

返回的 dataclass：

- `Result(output, time, message_id)`
- `Settlement(message_id, delivered, results, derived, dropped)`
- `SealReport(output, bound, pending, sealed, released, withheld, blocking, reasons)`，
  另有 `partial`、`released_times`、`withheld_times`、`reason_for(result)`。

### 异常（`progress_tracker/errors.py`）

`ProgressTrackerError` 为基类；`GraphError`（`UnknownOperator` / `DuplicateEdge` /
`FeedbackError`）、`OutOfBoundsError`、`TrackerStateError`（`UnknownMessage` /
`UnknownCapability`）、`CapabilityViolation`、`ProjectionLimitError`。

---

## 语义要点

- **时间序**：`t1` 在 `t2` 之前，当且仅当两坐标均 `<=` 且二者不等。`(0,5)` 与
  `(5,0)` 互不可比，二者都在“未来”。
- **边的时间变换**：每条边独立地把时间推进一个坐标或保持原值；越界（超过有限上界）
  的派生时间被**丢弃**，不产生消息。
- **能力约束**：算子只能发送其能力区间内的时间。降级/拆分/释放只会**收缩**权利，
  绝不扩张；派生能力不得宽于父能力。`permits(t)` 统一判定。
- **原子结算**：`settle` 中送达、结果、派生消息要么全部提交，要么全部不提交；任何派生
  时间无能力担保即整事件回滚（`CapabilityViolation`，状态不变）。
- **最小时间反链**：`pending(output)` 从所有未处理消息出发，沿各算子有权发送的边做
  前向投影，丢弃越界时间，返回到达集合的**极小反链**。空反链表示该输出不会再收到消息。
- **封存**：结果 `r` 可**释放**，当且仅当未来反链中没有 `m <= r.time` 的到达，且
  `r.time <= bound`。仅当未来反链为空且全部结果可释放时才算**封存**。若有多个互不可比
  的滞留点，删除其中一个只释放**部分**结果（`SealReport.partial == True`）。
- **删除滞留点**：`remove_message(id)` 物理取消消息（其派生工作随之消失）；`Antichain.drop(t)`
  在给定投影上裁掉一个前沿点，用于假设分析。二者都会让剩余的不一致滞留点继续阻塞其余结果。

---

## 运行方法

无需安装第三方依赖，仅需 Python 3.11。

```bash
python3 -m unittest discover -s tests -v
```

包本身可这样使用：

```python
from progress_tracker import (
    Capability, Edge, Message, ProgressTracker, Time, TimeBounds,
)

tracker = ProgressTracker(TimeBounds(Time(0, 0), Time(8, 8)))
tracker.add_edge(Edge("A", "O", (1, 0)))
tracker.add_edge(Edge("O", "A", (1, 0), feedback=True))
tracker.declare_output("O")
tracker.add_capability("a", Capability("A", Time(0, 0), Time(8, 8)))
tracker.add_capability("o", Capability("O", Time(0, 0), Time(8, 8)))

# 两个互不可比的滞留输入，尚未处理
tracker.add_message(Message("A", "O", Time(0, 5)))
tracker.add_message(Message("A", "O", Time(5, 0)))
print(tracker.pending("O").times)   # (Time(0, 5), Time(5, 0))

# 产生两个互不可比的结果
tracker.settle(tracker.add_message(Message("A", "O", Time(2, 6))))
tracker.settle(tracker.add_message(Message("A", "O", Time(7, 1))))

full = tracker.seal("O", Time(8, 8))
print(full.sealed, full.released_times, full.withheld_times)
# False () (Time(2, 6), Time(7, 1))     —— 两个滞留点都还在

# 在投影上删掉滞留点 (0, 5)：只能释放部分结果
part = tracker.seal("O", Time(8, 8), pending=tracker.pending("O").drop(Time(0, 5)))
print(part.sealed, part.partial, part.released_times, part.withheld_times)
# False True (Time(2, 6),) (Time(7, 1),)  —— (5, 0) 仍挡住 (7, 1)
```

---

## 验证范围

`tests/` 共 107 个用例，全部通过（`OK`）。覆盖：

- **时间模型**（`test_model.py`）：`leq`/`lt`/不可比判定、`meet`/`join`/`step`、类型与
  负值校验、`TimeBounds`、反链规范化/`covers`/`add` 驱逐/`union`/`drop`、`ProductOrder`
  前沿推进、边变换与非法 delta。
- **能力**（`test_capabilities.py`）：区间放行、降级只能收缩、拆分不扩张、释放后不可发送、
  父能力宽度约束、跟踪器内降级/拆分/释放的持久化、无权利时结算被拒且状态不变。
- **图与输入**（`test_graph.py`）：构图、逐边变换、重复边、未标记环、反馈边必须闭环、
  越界消息丢弃/抛错、消息 id 稳定性、`remove_message`、能力归属校验。
- **投影/结算/封存**（`test_tracker.py`）：多跳变换、`(0,0)` 保持时间、反馈环中极小前沿、
  越界时间丢弃、能力对投影的裁剪、投影状态预算、原子派生、越界派生丢弃、结果与派生同提交、
  结算失败回滚、封存/释放/超界扣留。
- **复核场景**（`test_tracker.py: CheckpointScenarioTests`）：一条反馈边 + 两个互不可比的
  滞留时间 `(0,5)`、`(5,0)`；删除一个滞留点后 `seal` 只能释放**部分**结果——删 `(0,5)`
  释放 `(2,6)` 扣留 `(7,1)`，删 `(5,0)` 则相反，两者都删才完全封存。另有以真实
  `remove_message` 删除输入、验证 `(4,6)` 仍来自已结算结果的合法反馈工作而非复活点。
- **边界/交错**（`test_edge_cases.py`）：一次结算派生多条出边、多消息合并进反链、多输出独立、
  `(0,0)` 反馈环靠已访问集合终止、单轴反馈环有限、自环反馈、降级/拆分/释放切换未来，
  以及在上界处结算全部派生被丢弃。

### 实测记录

在 Python 3.11.6 上实际执行：

```
$ python3 -m unittest discover -s tests -v
Ran 107 tests in 0.006s
OK
```

以上断言均来自实际运行结果；未使用网络、外部依赖或真实目标数据，测试数据全部为本地合成。
