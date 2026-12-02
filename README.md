# 有界队列调用录像的历史检查库

判断消息中间件的调用录像能否被解释为**逐次原子执行**（线性化），支持最多
18 次调用。可行时给出满足全部观测的执行顺序与逐步队列内容；不可行时定位
**最早无法解释的记录前缀**。

## 操作语义

| 操作 | 成功 | 失败返回 | 失败时副作用 |
| --- | --- | --- | --- |
| `enqueue(q, m)` | `True`，消息进队尾 | 队列满 → `"full"` | 无 |
| `dequeue(q)` | 队首消息的**值** | 队列空 → `"empty"` | 无 |
| `transfer(src, dst)` | `True`，src 队首原子移到 dst 队尾 | src 空 → `"empty"`；dst 满 → `"full"` | 两边都不变 |

- 队列是有界 FIFO；初始队列允许出现**值相同但身份不同**的消息
  （`Message(identity, value)`）。
- 观测只约束消息**值**；库内部按身份追踪消息移动。

## 时序模型与线性化约束

一次调用有调用位置 `call_position` 与返回位置 `return_position`，二者位于
同一条全局事件时间轴（非负整数，全局唯一；无需连续）。
`return_position=None` 表示记录结束时该调用**尚未返回**。

- 若调用 A 的返回位置严格小于调用 B 的调用位置（A 已返回之后 B 才发起），
  则 A 必须排在 B 前面；
- 调用期重叠的调用之间没有先后约束，可任意重排；
- 已返回的调用必须全部纳入线性化且结果与观测一致；
- 未返回调用可以**忽略**，也可以纳入线性化（即可能已经生效并影响稍后返回
  的调用的观测）。

## 公开 API

```python
from history_checker import (
    Message, QueueSpec, Operation, Recording,
    Explainable, Unexplainable, Step,
    check_recording, SearchBudgetExceeded,
)
```

- `Message(identity, value)`：消息；`value` 必须可哈希。
- `QueueSpec(name, capacity, initial=())`：有界队列，`initial` 为
  `Message` 元组，队首在前。
- `Operation(op_id, op_kind, call_position, return_position, observed, ...)`：
  - `op_kind="enqueue"`：提供 `queue`、`message`，观测为 `True`/`"full"`；
  - `op_kind="dequeue"`：提供 `queue`，观测为消息值/`"empty"`；
  - `op_kind="transfer"`：提供 `source`、`destination`，
    观测为 `True`/`"empty"`/`"full"`；
  - 未返回调用 `return_position=None` 且 `observed=None`。
- `Recording(queues, operations)`：构造时完成全部输入校验，非法输入抛
  `ValueError`/`TypeError`。
- `check_recording(recording, budget=2_000_000)`：
  - 返回 `Explainable`：字段 `linearization`（op_id 顺序）、
    `steps`（逐步 `Step`，含 `result` 与 `queues_after` 值快照）、
    `ignored_pending`（被忽略的未返回调用）、`prefix_size`；
  - 返回 `Unexplainable`：字段 `prefix_size`、`failed_at_event_position`、
    `failed_op_id`、`reason`、`checked_events`；
  - 搜索状态数超过 `budget` 抛 `SearchBudgetExceeded`（不猜测结论）。

## 算法

记忆化 DFS 在 `(已执行集合, 已忽略集合, 队列状态)` 空间搜索：

1. 预计算每个调用的前驱位掩码（所有“先返回”的调用），前驱未全部执行时
   该调用不可排到当前位置；
2. 每个就绪调用可原子执行，结果与观测不符则剪枝；未返回调用另有“忽略”
   分支；
3. 队列状态按**值序列**规范化后做记忆化键：值相同、身份不同的消息在搜索
   中等价，不丢失可行解，同时显著压缩状态空间；找到计划后再从具体初始
   状态独立重放，恢复真实身份移动并复核全部观测；
4. 沿事件时间轴每遇到一个返回事件就对当前前缀完整求解一次，第一个失败
   前缀即最早不可解释点。

## 运行方法

需要 Python 3.11（开发与验证版本 3.11.6），仅用标准库，无需安装依赖。

```bash
python3 -m unittest discover -s tests -v
```

隔离模式同样可用（`tests/_bootstrap.py` 负责把工作区根加入 `sys.path`）：

```bash
python3 -I -m unittest discover -s tests -v
```

## 验证范围

30 个测试全部通过，覆盖：

- **基础语义（6）**：FIFO 入队/取队首、入队满失败且队列不变、空队取队首
  失败、transfer 成功与 `full`/`empty` 两个失败分支及失败不变性、初始同值
  不同身份消息、dequeue 观测与队首矛盾；
- **次序与前缀（6）**：重叠调用重排、硬实时偏序不可违反、最早坏前缀优先于
  更晚矛盾被报告、双队列 transfer 交错线性化、跨时间间隔的强制顺序、
  前缀从可行到不可行的转折点；
- **未返回调用（5）**：pending 入队被忽略、pending 调用已生效并被已返回
  观测证明、pending transfer 已移动消息、pending 不能绕过硬偏序、
  全程未返回的录像平凡可解释；
- **输入校验（10）**：容量、初始长度、队列重名、未知队列、自转移、
  返回早于调用、事件位置冲突、pending 携带观测、非法观测标记、op_id 重复；
- **合成数据性质（3）**：
  - 20 个固定随机种子、每个 18 次调用、3 个有界队列的可行录像
    （真实线性化 + 调用/返回事件随机拓扑交织 + 随机 pending），结果均由
    独立重放器逐条复核实时偏序、观测与快照；
  - 18 个完全重叠入队的状态规范化性能用例（限时 10 秒）；
  - 随机篡改一个已返回观测，必然得到不晚于该调用返回位置的
    `Unexplainable`。

`tests/helpers.py` 中的 `verify_plan` 是**独立于求解器**的第二套实现，
用于交叉校验输出计划的合法性。
