# 配置中心：快照与变更

给一批服务从旧应用组搬迁到新命名空间的场景准备的配置中心核心模块。
支持三层配置（全局 / 命名空间 / 服务）的覆盖与回落、显式屏蔽标记、
一次提交内的多次搬迁、稳定组身份，以及带出处（provider）的连续订阅差量回放。

- Python 3.11.6
- 只依赖标准库，不联网、不写文件、不读凭据
- 代码：`config_center/`；测试：`tests/`；示例：`examples/`；辅助脚本：`tools/`

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

只跑部分：

```bash
python3 -m unittest discover -s tests -p 'test_migration_scenarios.py' -v
python3 examples/migration_demo.py
```

## 数据模型

| 概念 | 类型 | 说明 |
| --- | --- | --- |
| 应用组身份 | `GroupId` | 稳定身份，改名不变。指向“哪个组” |
| 组名字 | 命名空间名 | 组当前占用的命名空间；改名即迁移到新命名空间 |
| 三层名字 | `Ident` | `Ident.global_()` / `Ident.namespace(ns)` / `Ident.service(ns, svc)` |
| 屏蔽目标 | `MaskTarget` | `for_namespace(ns)`（隐藏全局层）/ `for_service(ns, svc)`（隐藏命名空间层与全局层） |
| 生效值 | `ResolvedValue` | `key`、`value`，以及提供者的 `tier` / `namespace` / `service` |
| 差量 | `Change` | 一个 `seq` 上的 `updates: key -> ResolvedValue \| None` |

解析优先级：**服务层 > 命名空间层 > 全局层**。屏蔽只隔离比自身低的层，
本层显式覆盖仍保留。

## 公开 API

### 提交（事务）

```python
center = ConfigCenter()

center.commit(commit_id, operations) -> CommitResult
```

`operations` 可包含任意多条以下操作，包括一次提交内多次搬迁：

| 操作 | 作用 |
| --- | --- |
| `CreateGroup(name, group_id=None)` | 新建应用组，占用命名空间名 |
| `RenameGroup(group_id, old_name, new_name)`（别名 `RenameOp`） | 搬迁一个组 |
| `SetOverride(ident, key, value)` | 设置某层覆盖 |
| `RemoveOverride(ident, key)` | 删除某层覆盖，按层回落 |
| `AddMask(target)` | 加显式屏蔽标记（幂等） |
| `RemoveMask(target)` | 移除屏蔽标记 |

- `commit_id` 必须是非空字符串，`CommitResult.seq` 从 1 递增。
- 提交是原子的：任何校验失败都抛 `ConfigCenterError` 子类，且**不推进序号、
  不改动任何组 / 覆盖 / 屏蔽**，自动分配的组身份也不留痕。
- 值允许 `str / int / float / bool / None`；拒绝 NaN 和其它类型（bool 与 int 在
  比较时按不同类型对待）。

### 改名语义

- 组身份保持不变；所有按组身份存储的覆盖和屏蔽随组一起到新路径。
- **提交内的路径引用仍写原组身份**（旧名字）：`SetOverride(Ident.service("old", "svc"), ...)`
  会落在该组的新路径上。反过来，在提交内引用搬迁的**目标**路径会被拒绝
  （`UnresolvedGroupReference`）。
- 新路径如果提交前已有组，则**拒绝整个提交**（`NewNameAlreadyExists`）。
  即使占用者也在本提交迁走（例如 `a->b, b->a` 互换）也一样拒绝。
- `old_name` 必须匹配组的当前名字，否则 `RenameNameMismatch`。

### 删除覆盖 vs 屏蔽

- `RemoveOverride(Ident.service(ns, svc), key)`：删掉服务层覆盖，按键回落到命名空间层、
  再回落到全局层。
- `AddMask(MaskTarget.for_service(ns, svc))`：该服务不再继承命名空间层与全局默认值。
  本层显式覆盖仍然可见。
- 两者可以同时存在：删除服务覆盖后如果屏蔽还在，该 key 会直接**消失**
  （而不是回落到默认值）——差量里表现为 `updates[key] is None`。

### 直接读取（快照）

| 方法 | 返回 |
| --- | --- |
| `resolve(namespace, service)` | `dict[key, ResolvedValue]`，按键排序 |
| `get(namespace, service, key)` | `ResolvedValue \| None` |
| `resolve_namespace(namespace)` | 命名空间层 + 全局层 |
| `resolve_global()` | 全局层 |
| `groups()` | `dict[GroupId, GroupState]` |
| `group_id(namespace)` | 当前名字对应的 `GroupId` |
| `masks()` | 当前 `MaskTarget` 元组 |
| `snapshot(group_id, service)` | 按组身份读取（改名后仍可用） |
| `snapshot_at(seq, group_id, service)` | 历史某 `seq` 处的读取 |
| `full_snapshot(seq=None)` | `Snapshot`（全局 / 各命名空间 / 各服务 / 组 / 屏蔽） |

### 订阅与差量

```python
sub   = center.subscribe(namespace, service, subscription_id=None)  # Subscription
res   = center.poll(subscription_id, cursor=None)                   # PollResult
res2  = center.resume(group_id, service, cursor)                    # 无状态重连
```

- 订阅绑定 **组身份 + 服务名**，组改名后订阅自动跟随新路径。
- `poll` 的 `cursor` 是调用方上次收到的 `seq`。返回按 `seq` 升序、只含真实变化的
  `Change` 序列，以及最新 `values` 快照。
- 差量比较同时看**值（含类型）与提供者**：数值没变但提供者从全局层 / 命名空间层 /
  服务层换到别处，或组改名导致 `namespace` 变化，都会作为差量出现。
- `updates[key] is None` 表示该 key 在该提交后不存在。
- `resume(group_id, service, cursor)` 不需要已登记的订阅 id，只凭组身份 + 服务 + 旧游标
  就能拿到完全相同的差量序列，适合进程重启后的重连。
- `changes_between(group_id, service, from_seq, to_seq=None)` 返回区间差量。

核心不变式（已由测试覆盖）：

```python
apply_changes(游标处快照, poll.changes) == 直接读取(poll 之后的状态)
```

`apply_change` / `apply_changes` 是配套工具函数，把 `Change` 应用到值映射上。

### 异常

全部继承 `ConfigCenterError`（同时是 `ValueError`）。主要类型：

| 异常 | 触发 |
| --- | --- |
| `InvalidCommitId` / `InvalidSubscriptionId` | 空或非字符串 id |
| `InvalidNamespaceName` / `InvalidServiceName` / `InvalidGroupName` | 名字不合法 |
| `InvalidValueType` | 值类型不在白名单 / 为 NaN |
| `InvalidOverrideTarget` / `InvalidMaskTarget` / `InvalidRenameTarget` | 操作参数组合非法 |
| `InvalidOperation` | 提交里出现不支持的对象 |
| `UnknownGroup` | 引用不存在的组 / 命名空间 |
| `RenameNameMismatch` | `old_name` 与组当前名字不符 |
| `UnresolvedGroupReference` | 提交内引用搬迁的目标路径 |
| `NewNameAlreadyExists` / `GroupNameOccupied` | 新名字 / 新建名字已被占用 |
| `DuplicateLegacyIdentity` / `DuplicateGroupRename` | 同提交重复搬迁组 / 重复目标 |
| `DuplicateCreateName` / `LegacyIdentityAlreadyExists` | 重复新建 / 复用已有组身份 |
| `UnknownSubscription` / `DuplicateSubscriptionId` | 订阅 id 未登记 / 已存在 |
| `StaleCursor` | 游标越界或非整数 |

## 验证范围

`tests/` 共 121 个用例，全部为本地合成数据，无网络、无外部依赖：

- `test_config_center.py`：三层优先级与出处、删除回落、屏蔽隔离、改名、原子性、
  快照 API、订阅差量与提供者变化。
- `test_migration_scenarios.py`：题面主场景——两个组连续搬迁、批量搬迁、
  订阅者旧游标重连、搬迁与写覆盖 / 加屏蔽交错、`bool` 与 `0` 区分、
  数值不变但提供者变化。
- `test_validation.py`：名字 / 值 / `Ident` / `MaskTarget` / `RenameGroup` 校验、
  各类拒绝路径、失败提交无副作用、异常层级。
- `test_randomized_invariants.py`：固定种子（`20261130` / `424242`）随机提交序列。
  用一个**独立参考模型**（不复用被测解析代码）逐提交核对直接读取，并在每个提交后
  校验 `poll` 与 `resume` 的差量回放都等于直接读取。

`tools/coverage_probe.py` 统计随机测试实际覆盖到的形态（最近一次运行：133 次提交，
其中 70 次含搬迁、16 次单提交多次搬迁）。

### 明确未验证

- 持久化 / 崩溃恢复：历史只保存在进程内存中（`ConfigCenter` 实例）。
- 跨进程订阅与并发：没有加锁，也不假设多线程安全。
- 与真实配置中心服务端的协议兼容性。
- 名字长度上限 128 与字符集（不含空白 / 控制字符）是本实现的约定，题面未规定。
