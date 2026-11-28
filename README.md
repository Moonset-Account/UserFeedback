# recovery_adjudication — 账户恢复离线裁决模块

纯 Python 3.11 标准库实现，无第三方依赖。模块对一条**可能乱序到达**的恢复事件
日志做离线重放与裁决，回答两个问题：

1. 每张恢复单最早可办结的时刻；
2. 竞争同一共享认证器的恢复单之间，哪些组合可以同时办结。

## 规则与判定语义

所有时间区间采用**半开区间 `[start, end)`**：起点时刻被冻结覆盖，终点时刻不
覆盖。两个在边界相接的区间 `[a,b)`、`[b,c)` 不共享任何时刻，因此不会被合并。

### 1. 请求域校验（防御性）

冻结回执 `FreezeReceiptRecorded.issuer_domain` 必须等于恢复申请
`RecoveryRequested.request_domain`。域不匹配的回执记入异常
（`domain_mismatch`）且不计入冻结覆盖。此外以下回执同样被拒绝并记录异常：

| 异常 code | 含义 |
| --- | --- |
| `domain_mismatch` | 回执签发域与申请声明的请求域不一致 |
| `antedated_receipt` | 冻结区间早于开单时刻 |
| `malformed_receipt_interval` | 空区间或起止倒置 |
| `receipt_identity_out_of_scope` | 回执身份在冻结期内从未关联该账号 |
| `receipt_unknown_order` | 回执引用了不存在的恢复单 |

### 2. 冻结范围重放（账号迁移）

按 `(ts, seq)` 对原始事件重放（与投递顺序无关）。恢复单的冻结范围是其**开单
期间所有曾关联过的身份之并集**：

- 开单声明的身份作为初始范围；
- 开单期间的 `IdentityLinked` 扩大范围（账号迁移/重新绑定）；
- `IdentityUnlinked` 只把身份移出“当前关联集”，**不会**从并集范围中删除——
  它在冻结期内关联过，办结前仍须有冻结覆盖；
- 开单之前的关联事件不会进入该单范围；
- 同一时刻的事件按 `seq` 定序。

`replay_freeze_scopes(events)` 单独暴露该重放过程，返回每单范围、账号当前
关联集与变更轨迹 `trace`。

### 3. 共同冻结时间段

范围内每个身份都必须有**被接受的**回执；同一身份的多张回执先合并为覆盖并集，
再对所有身份的覆盖并集求交。交集为空（含仅在边界相接）→
`blocked / no_common_freeze_window`；存在身份无任何有效回执 →
`blocked / uncovered_identity`。交集允许是多段区间，最早时刻会跳过覆盖空洞
落到下一段。

### 4. 撤销的事件时间判定

撤销按**事件时间**而非处理时间判定，窗口为半开区间
`[opened_at, opened_at + revocable_period)`：

- `rev.ts < opened_at` → `stale_revocation`：**冻结前的撤销不能碰到后开的恢
  复单**，单据继续裁决；
- `rev.ts >= opened_at + period` → `expired_revocation`：可撤回期外，无效；
- 落在窗口内（含起点、不含终点）→ 单据状态为 `revoked`；
- 引用未知单据的撤销记 `revocation_unknown_order`，不影响其他单据。

`revocable_period` 可全局传入，也可在每张 `RecoveryRequested` 上单独覆盖。
时间类型只需支持排序与加法：整数/浮点时间戳、`datetime` + `timedelta` 均可。

### 5. 最早可办结时刻

```
not_before = opened_at + revocable_period
earliest   = 共同冻结区间中第一个 >= not_before 且 <= as_of 的时刻
```

- 落在覆盖空洞中的 `not_before` 会推进到下一段覆盖的起点；
- `as_of` 为裁决视界，显式给出时用于截断；缺省取“所有事件时间与所有冻结区间
  终点”的最大值（回执的事件时间是记录时间，可以早于它描述的冻结区间）；
- 视界内不存在满足条件的时刻 → `blocked / not_finalizable_by_as_of`。

### 6. 认证器竞争与同时办结组合

`SharedAuthenticator` 给出身份间共享的认证器。两张**可办结**恢复单的范围内
身份若触达同一认证器，则在竞争图上有一条边。所有**非空独立集**（集合内任意
两单都不竞争）都是可同时办结的组合：

- 组合的办结时刻 = 成员最早时刻的最大值；
- `is_maximal=True` 标记极大独立集（无法再加入任何其他可办结单据）；
- 被撤销/阻塞的单据不进入竞争图与组合；
- 独立集枚举对竞争单据数量呈指数级，仅适用于离线小规模裁决。

## 公开 API

```python
from recovery_adjudication import (
    # 事件与关系
    RecoveryRequested, FreezeReceiptRecorded, RecoveryRevoked,
    IdentityLinked, IdentityUnlinked, SharedAuthenticator,
    # 裁决入口与结果
    adjudicate, AdjudicationResult, OrderDecision, CompletionCombo,
    # 单独的冻结范围重放
    replay_freeze_scopes, ScopeReplay,
    # 状态常量
    FINALIZABLE, REVOKED, BLOCKED,
)
```

### `adjudicate(events, shared_authenticators=(), revocable_period=None, as_of=None)`

- 入参：事件日志（任意投递顺序）、共享认证器关系列表、可撤回期、可选视界；
- 返回 `AdjudicationResult`：
  - `decisions`：每单 `OrderDecision`（状态、最早时刻、冻结范围、共同窗口、
    阻塞原因、关联异常）；
  - `combos`：所有可同时办结组合 `CompletionCombo`，按
    `(集合大小, 单号元组)` 排序；
  - `competition_edges`：竞争边 `(单号a, 单号b)`；
  - `anomalies`：全部防御性检查发现；
  - `freeze_scopes`：重放得到的每单冻结范围。
- 空事件日志抛 `ValueError`；非法输入产生异常记录而不是中断裁决。

### `replay_freeze_scopes(events, anomalies=None) -> ScopeReplay`

从原始事件重放账号关联状态，返回 `scopes`（每单身份并集）、
`current_links`（账号当前关联集）、`open_orders` 与 `trace`。

## 目录结构

```
recovery_adjudication/
├── __init__.py        # 公开导出
├── events.py          # 事件/关系/结果 dataclass
├── intervals.py       # 半开区间合并、并集交集、最早覆盖时刻
├── replay.py          # 冻结范围事件重放
└── adjudicator.py     # 校验、撤销窗口、共同窗口、竞争组合枚举
tests/
├── test_intervals.py
├── test_replay.py
├── test_adjudication.py
├── test_competition.py
├── test_datetime_semantics.py
└── test_end_to_end.py
```

## 运行方法

无需安装依赖。在工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（忽略环境变量与用户站点包，推荐用于处理不可信数据的环境）：

```bash
python3 -I -m unittest discover -s tests -v
```

测试文件头部自带工作区根目录的路径引导，因此 `-I` 模式下也无需设置
`PYTHONPATH`。

## 验证范围（本地合成数据，共 40 个用例）

全部用例均使用本地构造的合成事件，无网络访问、无外部服务、无利用性载荷。

- **区间语义（7）**：非法区间归一化、重叠合并且相邻半开区间不合并、多段并集
  交集、覆盖空洞、边界相接为空、视界截断；
- **冻结范围重放（6）**：乱序投递按 `(ts, seq)` 重放、迁移扩大范围、unlink
  不缩小并集、开单前关联不入范围、同刻按 `seq` 定序、重复开单与幽灵 unlink
  异常；
- **核心裁决（16）**：正常路径最早时刻、等待可撤回期、域不匹配拒绝、陈旧/
  窗口内/过期撤销（含窗口起点与终点两个半开边界）、缺回执、无共同窗口、多段
  窗口跳过空洞、早到与畸形回执、`as_of` 截断、单据级可撤回期覆盖、未知单据
  引用、空日志；
- **竞争组合（6）**：路径图的全部独立集与极大标记、组合时刻取最大值、阻塞单
  据被排除、无竞争时的成对组合、迁移身份带入认证器竞争、unlink 身份仍需覆盖；
- **datetime 语义（3）**：`datetime`/`timedelta` 时间类型、默认视界延伸到
  冻结区间终点、负数可撤回期拒绝；
- **端到端交错场景（2）**：跨服务乱序、迁移后 unlink、陈旧撤销、伪造域回执、
  撤销单与正常单混合的完整日志；半开边界端到端复核。

## 设计取舍与边界

- 模块只实现题面要求的**防御性判断**：不生成、不执行任何利用或规避载荷；
  伪造域/畸形输入被记录为 `Anomaly` 并隔离，不参与裁决。
- 事件时间模型要求同一时间体系内可比较；混用不兼容时间类型属于调用方错误。
- “办结前须已确认冻结的各身份覆盖同一时间段”实现为所有范围内身份覆盖并集的
  非空交集；迁移期间短暂关联过的身份也在范围内，防止迁移被用来缩小冻结面。
- 组合枚举输出全部非空独立集（而非仅极大集），代价是指数级复杂度，适合离线
  裁决；竞争图通过 `competition_edges` 同时暴露，便于上游自行做近似选择。
