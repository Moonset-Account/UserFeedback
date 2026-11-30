# 共享卷双字节锁服务模型

纯 Python 3.11（无第三方依赖）实现的确定性模型，同时模拟共享卷上的两种字节锁：

| 族 | 常量 | 所有者 | 生命周期 |
| --- | --- | --- | --- |
| 进程锁（`fcntl`/POSIX 风格） | `PROC` | 进程 pid | 进程关闭**该文件任一**描述符即释放该进程在该文件上的全部进程锁；进程退出释放其全部进程锁 |
| 开放描述锁（`flock` 风格） | `DESC` | 打开文件描述（open file description） | `dup` 出的描述符、`fork` 继承的描述符共享同一描述；只有该描述的**最后一个引用**关闭（或最后一个持有进程退出）才释放 |

锁区间左闭右开 `[start, end)`，`end` 可以是整数，也可以是 `INF`（符号化的“未来文件末尾”，随文件增长，永远覆盖之后的字节）。两类锁按**实际所有者**互相冲突，局部解锁会把记录拆成两段。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无网络、无外部依赖、不触碰真实文件系统；所有状态都在内存里，事件脚本可重复执行且结果逐字节一致。

## 公开 API（`locksvc`）

### 常量与异常

- `INF`：未来文件末尾（`float('inf')`）；`render_end(INF)` 返回字符串 `"EOF"`。
- `PROC` / `DESC`：锁族。`RD` / `WR`：读锁 / 写锁。
- `ConflictError`：非阻塞请求被冲突拒绝，或队列非空时非阻塞请求被拒绝。
- `OpError`：操作与当前状态不符（未知 pid、未知描述、未知 fd、关闭他人的 fd 等）。
- `InvalidArgument`：区间、类型等参数非法。

### 进程与描述符

| 方法 | 说明 |
| --- | --- |
| `open(pid, file) -> fd` | 在 `pid` 中打开文件，创建**新的**打开文件描述 |
| `dup(pid, fd) -> fd` | 复制描述符；副本共享同一描述 |
| `spawn(parent) -> pid` / `spawn_with_fds(parent) -> (pid, {parent_fd: child_fd})` | 派生进程，继承并共享父进程全部描述符的副本 |
| `close(pid, fd)` | 关闭一个描述符（两族语义见上表） |
| `exit(pid)` | 进程退出：关闭其全部描述符，并释放其全部进程锁 |
| `fd_info(pid, fd) -> (file, desc_id)` | 查询描述符背后的文件与描述 id |
| `fd_view(pid) -> {fd: (file, desc_id)}` | 某进程的全部描述符 |
| `desc_users(desc_id) -> set[pid]` | 当前引用该描述的所有进程（实际所有者集合） |

根进程 `0` 初始存在，也可以 `exit(0)`；退出后视为未知进程。

### 锁请求

| 方法 | 说明 |
| --- | --- |
| `hold(pid, file, start, end, type, block=True, convert=False)` | 进程族请求 |
| `hold_desc(desc_id, file, start, end, type, block=True, convert=False)` | 描述族请求（按描述 id） |
| `hold_desc_fd(pid, fd, ...)` | 描述族请求（按 fd） |
| `release(pid, file, start, end)` | 进程族局部解锁 |
| `release_desc(desc_id, file, start, end)` / `release_desc_fd(pid, fd, start, end)` | 描述族局部解锁 |

请求返回内部的 `_Request`：`waiting` 为假表示当场授予（含“已完全覆盖、无操作”的情形），为真表示已按输入序号排队。

规则：

1. **无操作请求**：请求区间已被该所有者同类型记录完全覆盖时立即视为授予，不入队、不阻塞。
2. **立即可授予**：无冲突且该文件队列为空时当场应用。
3. **排队**：`block=False` 抛 `ConflictError`（区分“冲突”和“队列非空”两种原因）；`block=True` 按输入序号入队。同一文件上的等待者**严格按输入序号**授予，所以后面的请求不可能越过前面还在等待的请求，哪怕区间并不冲突。
4. **阻塞的转换**：`convert=True` 且所有者已有该文件记录时，请求标记 `conversion=True`；因为只有授予时才应用，等待期间旧读锁保留不变。
5. **唤醒**：每次状态变化后，对每个文件从队首扫描，授予“最大可授予前缀”，在第一个仍冲突的请求处停止；授予后立即应用并记录到唤醒审计 `drain_grants()`。
6. **所有者消失**：进程退出会撤销其排队中的进程族请求；描述最后一个引用关闭会撤销该描述的排队请求。

### 冲突判定（按实际所有者）

冲突当且仅当：同一文件、区间相交、至少一方为写锁，且两记录的实际所有者集合**不相交**。

- 进程族记录的集合是 `{pid}`；
- 描述族记录的集合是 `desc_users(desc)`，即 `dup` 与 `fork` 后所有仍持有该描述的进程。

由此：

- 同一描述经 `dup`/`fork` 的多个副本是**同一实际所有者**，`flock` 语义下彼此不冲突；
- 同一进程里两次独立 `open` 得到两个描述，是两个不同所有者，彼此按读写规则冲突；
- 同一进程的进程锁与它自己持有的描述锁不冲突（同属该进程），而对无关进程则按读写规则互相阻塞。这正是共享卷上两种锁混用时需要建模的“按实际所有者”行为。

### 规范化与快照

| 方法 | 返回 |
| --- | --- |
| `locks(file=None)` | 全部 `HeldLock`，按 `(file, 族, id, start, end)` 排序 |
| `canonical(file)` | `{(族, id): [[start, end, type], ...]}`：每个所有者按区间排序，相邻同类型记录合并，被局部解锁拆开的记录显示为两段 |
| `segments(file)` | `[[start, end, [(族, id, type), ...]], ...]`：在每条记录边界切分，相邻且持有者集合相同的片合并，得到整文件的规范化覆盖 |
| `render(file)` | `segments` 的文本形式，如 `"[0, 40): proc#0=wr"`、`"[20, EOF): desc#1=rd"` |
| `snapshot(file)` | 上述三者加 `pending` 的字典 |
| `pending(file=None)` | 按输入序号排列的等待请求（`file/kind/owner/seq/start/end/type/conversion`） |
| `drain_grants()` | 取出并清空“自上次取出以来被唤醒的请求” |
| `dump()` | 进程、描述符、描述（含引用数与用户集合）、每个文件的快照 |
| `check_invariants()` | 自检：fd/描述引用计数一致、无悬空所有者、持有记录两两不冲突、队列按输入序号且队首确实仍冲突 |
| `deferred()` | 上下文管理器：同拍批量——块内只应用状态变化、不唤醒，退出时统一唤醒一次 |

### 事件脚本

`run_events(events) -> list[step]` 按顺序执行事件并返回逐步轨迹，每步含规范化快照与唤醒信息：

| `kind` | 字段 |
| --- | --- |
| `open` | `pid, file, as` |
| `dup` | `pid, fd, as` |
| `fork` | `parent, as`（子进程自动继承 `as` 别名） |
| `close` | `pid, fd` |
| `exit` | `pid`（可用子进程别名） |
| `hold` | `pid, fd, start, end?, type, block?, convert?` — 进程族 |
| `hdesc` | `pid, fd, start, end?, type, block?, convert?` — 描述族 |
| `release` | `pid, fd, start, end?` — 进程族 |
| `rdesc` | `pid, fd, start, end?` — 描述族 |
| `readfile` | `file` — 输出 `canonical` / `segments` / `rendered` / `pending` |
| `tick` | `events: [...]` — 同一拍内的原子批量，退出批量后统一唤醒 |

`pid` 既可以是整数，也可以是 `fork` 的 `as` 别名。每步的 `queued` 是该步请求等待时的序号，`woken` 是该步唤醒的请求；`tick` 步在 `steps` 中保留子步骤轨迹。

## 验证范围

`tests/` 共 54 个用例，全部通过；覆盖：

- **区间基础**：读写记录、相邻同类型合并、相邻不同类型不合并、局部解锁拆段、前缀/后缀裁剪、空洞解锁无操作、写覆盖读、延伸到 `INF` 的记录、`INF` 起始/空区间/负偏移/非法类型被拒。
- **进程族**：关闭同一文件任一描述符即释放该文件上该进程的全部进程锁；其他文件的进程锁不受影响；退出释放进程锁；未知 pid/fd、关闭他人 fd 被拒。
- **描述族**：`dup` 共享描述、关闭一个副本锁仍在、`fork` 后子进程保留复制句柄、副本全关才释放、两次独立 `open` 是不同所有者、描述族局部解锁拆段。
- **跨族**：描述写锁阻塞无关进程读、进程写锁阻塞无关描述读、两族读读共存、同一进程通过自身描述不自我冲突、共享描述的所有者集合包含子进程。
- **阻塞与唤醒**：阻塞转换保留旧读锁、按输入序号授予最大可授予前缀、被阻塞队首截断前缀、转换排在更早请求之后、非阻塞请求不留队列、已覆盖请求不入队、区间不冲突的请求也必须排在队尾。
- **进程退出 / 子进程保留复制句柄 / 局部降级同拍发生**：`SameTickTest` 与事件脚本用例验证 `deferred()` 下批量应用后一次性唤醒的结果。
- **队列与不变量**：退出撤销排队请求、描述最后关闭撤销其排队请求、`check_invariants()` 在混合脚本后成立、两次相同脚本轨迹完全一致。
- **随机交叉验证**（`test_reference.py`）：随机生成 open/dup/fork/close/exit/hold/hdesc/release/rdesc 序列，对随机冲突探测与独立的逐字节参照实现比对；并在每个随机步骤后检查不变量与“队首必须仍冲突”。

测试只使用本地合成事件，不访问任何真实文件、路径或网络资源。

## 目录

```
locksvc/__init__.py   公开导出
locksvc/model.py      模型实现（区间、锁表、队列、事件脚本、自检）
tests/test_model.py   语义、边界、跨族、阻塞、同拍
tests/test_queues_and_invariants.py  队列撤销、不变量、确定性、覆盖切分
tests/test_reference.py  随机序列与逐字节参照模型交叉验证
```
