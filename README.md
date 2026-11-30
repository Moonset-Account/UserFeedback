# 单线程邮箱互调调度模型

本地调度模型：服务之间通过各自的单线程邮箱互调，同步调用等待期间，只允许
"能归入当前等待帧且方法获准"的回调携带原调用链凭据重新进入；取消外层帧后，
迟到的内层返回只归档到原帧。纯标准库实现（Python 3.11.6），全部为本地合成
数据，不访问任何外部服务。

## 模型语义

- **邮箱与到达顺序**：每个服务一个 FIFO 邮箱，消息按到达顺序（`seq`）入队。
  服务空闲时只处理队首消息（普通请求按到达顺序处理）。
- **同步调用**：消息模板可声明 `invokes`（处理时发出的调用）与 `waits_for`
  （同步阻塞等待的调用，必须是 `invokes` 之一）。处理器阻塞时，对应帧压入
  该服务的真实调用栈，服务进入等待。
- **重入规则**：服务等待期间，只有满足两个条件的回调可以越过队首：
  1. 携带的调用链凭据等于当前栈顶等待帧的链（能归入当前等待帧）；
  2. 方法名在该服务声明的 `reentrant_methods` 集合内（方法获准）。
  回调帧压栈执行，回调内部仍可继续同步等待（嵌套等待）。等待帧所等的
  返回消息（`reply_to` 匹配）始终可被分发以恢复该帧。
- **超时与取消**：`add_timeout(at_step, call_id)` 在该步开始时取消等待
  `call_id` 的帧及其上方的所有帧。迟到的内层返回到达时不再被处理，只
  归档到原（已取消）帧的 `archived_returns`；找不到任何帧的返回记为孤儿。
- **步进**：每步先触发超时，再对所有服务快照式计算可运行消息（每服务至多
  一条），统一下发；本步内新发出的消息下一步才可见，因此 `runnable()` 的
  输出与当步实际下发的消息一致。
- **停住与最小闭环**：所有邮箱都无法推进时，根据各等待帧构造等待边
  （等待方 → 被等服务），报告等待边集合与互相阻塞的最小闭环（边数最少，
  并列时按字典序）。

## 公开 API

### `mailbox_scheduler.Workload`（输入描述）

| 方法 | 说明 |
| --- | --- |
| `add_service(name, reentrant_methods=())` | 注册服务及其获准重入的方法名集合 |
| `add_message(id, kind, target, method, *, chain=None, invokes=(), waits_for=None, initial=False)` | 声明消息模板；`kind` 为 `"call"`/`"callback"`；`chain=None` 表示发送时继承当前处理器的链凭据；`initial=True` 表示 t=0 投入邮箱（必须显式声明 `chain`） |
| `add_timeout(at_step, call_id)` | 在 `at_step` 步开始时取消等待 `call_id` 的帧 |

### `mailbox_scheduler.Scheduler`（调度器）

| 方法 | 说明 |
| --- | --- |
| `Scheduler(workload)` | 构造（会先 `validate()` 工作负载） |
| `runnable()` | 下一步可运行的消息，返回 `Candidate(service, msg_id, via)`；`via ∈ {"head","reentrant","return","archive"}` |
| `step()` | 执行一轮调度，返回 `StepRecord`（含当步触发的超时、下发的 `Dispatch`、事后各服务真实调用栈快照）；无可运行消息且无未决超时时返回 `None` |
| `run(max_steps=1000)` | 步进至静止，返回 `RunResult` |
| `call_stack(service)` | 服务当前真实调用栈（`FrameView`，自底向顶） |

### `RunResult`（终态核对）

`status`（`"completed"`/`"stuck"`）、`steps`、`results`（已完成的根消息）、
`deadlock`（`DeadlockReport`：`waiting_edges`、`minimal_cycle`、`waiting`、
`queued`）、`stacks`、`mailboxes`、`cancelled`、`archived_returns`、`orphans`。

## 运行方法

```bash
# 测试（从工作区根目录）
python3 -m unittest discover -s tests -v

# 演示：打印两条链与超时场景的完整调度轨迹
python3 demo.py
```

## 文件

- `mailbox_scheduler.py` — 调度模型实现（唯一模块，仅标准库）
- `scenarios.py` — 合成工作负载（双链场景、嵌套回调、超时场景）
- `demo.py` — 轨迹打印演示
- `tests/test_mailbox_scheduler.py` — 13 个单元测试

## 验证范围（均已实际执行断言）

- **正常场景**：普通请求严格按到达顺序处理；同步调用/返回使调用方阻塞并
  被返回恢复。
- **题面要求的双链核对**（`TestTwoChainsSharedServices`）：两条链经过同一组
  服务 alpha/beta。chain-1 的回调 `probe` 携带 chain-1 凭据且方法获准，合法
  重入解开等待，`m1` 完成；chain-2 的回调 `cb2` 方法同名（`probe`）但携带
  无关身份（chain-1 而非等待帧的 chain-2），不得重入、滞留邮箱，终态为
  alpha↔beta 互相阻塞，最小闭环 `("alpha","beta")`，`m2` 未完成。同时逐步
  核对了每步可运行消息与真实调用栈。
- **重入边界**：回调越过排在队首的普通请求；回调内部继续同步等待（栈深 2）；
  链匹配但方法未获准的回调不能重入（死锁）。
- **超时/取消**：外层帧被取消后服务继续处理后续请求；迟到的内层返回
  `ret:s1` 仅以 `via="archive"` 归档到原帧 `g1`，不恢复任何帧；已完成调用
  上的超时为空操作。
- **死锁检测**：自调用构成长度 1 闭环；2-环与 3-环并存时报告最小闭环
  （2-环），等待边集合完整。

## 限制

- 每个消息模板只能被发出一次（重复发出会抛错）；返回消息由调度器生成，
  不能在输入中声明。
- 步进是离散的：处理与下发不占步内时间，超时按步号触发。
