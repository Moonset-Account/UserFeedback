# 联合登出协调器（Federated Logout Coordinator）

一个纯 Python 3.11 标准库实现的联合登出编排器。它把“一次单点登录打开的若干业务系统、
各系统接受的通知途径（直连回信道 / 上游代理 / 浏览器前台通道）、以及陆续到达的回执事件”
统一结算，并严格保证：

- **每个实际会话单独结算**：结算键是 `sso_session_id + leaf_session_id`（可选 `user_id`
  防御性交叉校验）。同一用户的另一次登录、同一登录下的兄弟叶会话，都不能被这条回执结束。
- **前台确认与后台签收分层**：要求浏览器前台确认的支路（`FRONTCHANNEL_BROWSER`）只接受
  `FOREGROUND_CONFIRM`；后台 `DELIVERY_ACK`（签收）至多把跳转到 `NOTIFIED`，只表示通知已送达。
- **双代理同叶互为冗余、不跨叶作证**：同一叶会话可配置两条代理跳，任一条“完整且有效”的
  结算级回执即可满足该叶；先满足后另一条代理跳标记为 `SUPERSEDED`。任何叶的回执都不会
  用于另一个叶。
- **部分超时 + 缺项重试 + 精确等待报告**：`advance(now)` 扫截止时间，`retry_missing(now)`
  只为仍有尝试预算的超时/失败跳开新尝试；`report()` / `waiting()` 返回
  `WaitingItem(hop_id, channel, via_proxy, awaiting, state, attempt, ...)`，
  明确回答“仍在等待哪一跳的哪种确认”。

协调器本身**不发起任何网络 I/O**：通知以 `Dispatch` 意图对象返回，回执由调用方（或测试
替身）喂入。这样所有验证都可以在本地用合成数据离线完成。

## 目录结构

```
workspace/
├── federated_logout/          # 实现包（仅依赖 Python 标准库）
│   ├── __init__.py            # 公开 API 导出
│   ├── enums.py               # 通道 / 确认类型 / 回执类型 / 跳状态 / 结果枚举
│   ├── model.py               # 输入 DTO、Receipt、Dispatch、各类报告
│   ├── spec.py                # 参与关系 + 通道策略 -> LogoutSpec 的解析与校验
│   ├── validation.py          # 回执结构性/有效性防御判断 + 可注入 verifier
│   ├── clock.py               # ManualClock 确定性时钟
│   ├── errors.py              # ConfigurationError / UnknownCampaignError
│   └── coordinator.py         # LogoutCoordinator 状态机
├── tests/                     # unittest 测试套件（52 个用例，8 个文件）
│   ├── test_spec_resolution.py
│   ├── test_basic_flow.py
│   ├── test_session_isolation.py
│   ├── test_foreground_background.py
│   ├── test_dual_proxy.py
│   ├── test_timeout_retry.py
│   ├── test_receipt_validation.py
│   └── test_end_to_end_scenario.py
├── examples/
│   └── synthetic_scenario.py   # 可运行的全剧情合成演示（打印完整等待报告轨迹）
└── README.md
```

## 运行方法

环境：Python **3.11.6**（`python3 --version` 实测），无需安装任何依赖。

在工作区根目录执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

实测结果（本工作区执行）：

```
Ran 52 tests in 0.006s

OK
```

不带 `-v` 的等价命令同样通过（52 个点全部通过，退出码 0）：

```bash
python3 -m unittest discover -s tests
```

运行全剧情合成演示（离线、纯内存数据）：

```bash
python3 examples/synthetic_scenario.py
```

语法编译检查：

```bash
python3 -m compileall -q federated_logout tests examples
# 输出 COMPILE_OK（命令无错误输出即通过）
```

## 公开 API

### 1. 构造输入

```python
from federated_logout import (
    LogoutCoordinator, ManualClock,
    LoginParticipation, LeafParticipation, SystemChannelPolicy,
    ChannelKind, ConfirmationKind, ReceiptKind,
)

clock = ManualClock(0.0)          # 也可传入任意返回 float 的时钟；默认 time.monotonic
coord = LogoutCoordinator(clock=clock, verifier=None)
# verifier: 可选 Callable[[Receipt], bool]，模拟传输层验签；返回 False 按 REJECTED_INVALID 处理

participation = LoginParticipation(
    sso_session_id="sso-u7-01",   # 一次 SSO 登录实例（活动键）
    user_id="u-7",                # 同一用户可有多次登录；仅作防御性交叉校验
    opened_at=0.0,
    leaves=[
        LeafParticipation("sess-crm-0001", "crm"),   # 实际业务会话（结算键）
        LeafParticipation("sess-hr-0001", "hr"),
        LeafParticipation("sess-wiki-0001", "wiki"),
    ],
)

policies = [
    # 直连后台回信道：完整有效回执即可结算
    SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL],
                        timeout_seconds=30, max_retries=2),
    # 仅能经自有上游代理通知；两个代理 -> 同一叶的两条冗余跳
    SystemChannelPolicy("hr", [ChannelKind.PROXY_BACKCHANNEL],
                        upstream_proxies=("proxy-hr-east", "proxy-hr-west"),
                        timeout_seconds=10, max_retries=2),
    # 浏览器前台通道：该支路要求 FOREGROUND_CONFIRMATION
    SystemChannelPolicy("wiki", [ChannelKind.FRONTCHANNEL_BROWSER],
                        timeout_seconds=10, max_retries=2),
]
```

通道到确认要求的默认映射（`RouteSpec.create` / `build_logout_spec`）：

| 通道 | 派生确认要求 | 可结算的回执种类 |
| --- | --- | --- |
| `DIRECT_BACKCHANNEL` | `COMPLETE_RECEIPT` | `COMPLETE_RECEIPT`、`FOREGROUND_CONFIRM` |
| `PROXY_BACKCHANNEL`（每个 `upstream_proxies` 一项） | `COMPLETE_RECEIPT` | 同上；任一代理跳满足即可 |
| `FRONTCHANNEL_BROWSER` | `FOREGROUND_CONFIRMATION` | **仅** `FOREGROUND_CONFIRM` |

`DELIVERY_ACK`（后台签收）对任何支路都不是结算证据；`LOGOUT_FAILURE` 记录失败并可重试。

也可以绕过策略解析，直接用 `RouteSpec.create(...)` + `ParticipantSpec` +
`LogoutSpec(...)` 调 `coord.start_spec(spec)`。`build_logout_spec(participation, policies)`
与 `validate_spec(spec)` 是公开的纯函数。

### 2. 启动与派发

```python
report = coord.start(participation, policies)   # 注册活动，返回初始 CampaignReport
dispatches = coord.dispatch_pending("sso-u7-01") # 为所有 PENDING 跳发出 attempt 1
```

`Dispatch` 字段：`dispatch_id`、`campaign_id`、`hop_id`、`leaf_session_id`、
`system_id`、`channel`、`requirement`、`via_proxy`、`attempt`、`issued_at`、
`deadline_at`、`timeout_seconds`、`notification_ref`。真实传输层负责投递该通知；
本包不含任何网络代码。

### 3. 喂入回执

```python
from federated_logout import Receipt, ReceiptKind

result = coord.apply_receipt(Receipt(
    receipt_id="hr-east-ok",          # 事件唯一 id；重复投递幂等返回 DUPLICATE
    sso_session_id="sso-u7-01",       # 必须命中已注册活动
    leaf_session_id="sess-hr-0001",  # 必须属于该活动（精确叶会话）
    kind=ReceiptKind.COMPLETE_RECEIPT,
    received_at=4.0,
    user_id="u-7",                    # 可选；提供时必须与活动用户一致
    hop_id="sess-hr-0001:proxy_backchannel:proxy-hr-east",  # 或 via_proxy="proxy-hr-east"
    valid=True, complete=True,         # 传输层有效性 + 载荷完整性
    proof={"session_terminated": True},
))
```

`ReceiptResult.outcome` 取值：

- 接受并结算：`ACCEPTED_SETTLED`（本叶首次满足）、`ALREADY_SETTLED`（叶已由另一跳满足）；
- 仅记录弱证据：`ACCEPTED_NOTIFIED`（后台签收 / 证据强度不足）；
- 失败回执：`ACCEPTED_FAILURE`；
- 幂等：`DUPLICATE`；
- 防御性拒绝（不改动任何结算状态）：
  `REJECTED_UNKNOWN_CAMPAIGN`、`REJECTED_UNKNOWN_LEAF`、`REJECTED_USER_MISMATCH`、
  `REJECTED_UNKNOWN_HOP`、`REJECTED_ROUTE_MISMATCH`、`REJECTED_INVALID`、
  `REJECTED_INCOMPLETE`、`REJECTED_CORRELATION`。

回执定位规则：优先 `hop_id`（必须是该叶名下的跳）；否则 `via_proxy`
（必须匹配该叶的某条代理跳）；都缺省时按“证据种类与要求匹配 + 未结算优先”确定性选跳。

### 4. 超时、重试与等待报告

```python
timeout_report = coord.advance("sso-u7-01")   # 用注入时钟；也可传 now=10.0
# timeout_report.newly_timed_out: 本次新截止的 WaitingItem 元组
# timeout_report.report:          全量 CampaignReport

retry_result = coord.retry_missing("sso-u7-01")
# retry_result.dispatches: 新 attempt 的 Dispatch（attempt 递增、新 deadline）
# retry_result.retried_hop_ids
# retry_result.exhausted: 已用尽 max_retries 的跳（状态 EXHAUSTED）

report = coord.report("sso-u7-01")
report.is_complete                 # 所有叶都已结算
report.settled_leaf_ids            # 已结算叶会话 id（按参与顺序）
report.waiting                     # tuple[WaitingItem, ...]，排除 SETTLED/SUPERSEDED
coord.waiting("sso-u7-01")         # 只取 waiting
```

`WaitingItem` 关键字段（即“仍在等待哪一跳的哪种确认”的答案）：

```text
hop_id, leaf_session_id, system_id, channel, via_proxy,
awaiting            # ConfirmationKind: complete_receipt | foreground_confirmation
state               # pending|in_flight|notified|timed_out|failed|exhausted|superseded|settled
attempt, max_attempts, retryable, retries_exhausted, deadline_at,
notification_delivered, last_receipt_kind, last_receipt_id, detail
```

时间参数：所有方法接受可选 `now: float`；缺省使用构造时注入的时钟，默认
`time.monotonic`。测试统一使用 `ManualClock`（`advance(seconds)` / `set(value)`）。

### 5. 异常

仅本地配置错误抛异常：`ConfigurationError`（参与关系/策略/手建规格非法、重复活动等）、
`UnknownCampaignError`（查询不存在的活动）。回执事件本身的所有问题都走
`ReceiptResult`，不会中断交错事件流的处理。

## 题面要求 ↔ 验证覆盖

| 题面要求 | 实现位置 | 覆盖测试 |
| --- | --- | --- |
| 输入登录时确认的参与关系、系统接受的通知途径、回执事件 | `spec.build_logout_spec`、`model.*`、`coordinator.apply_receipt` | `test_spec_resolution.py` 全部；`test_end_to_end_scenario.py` |
| 每个实际会话单独结算；同一用户另一次登录不被这次回执结束 | `sso_session_id + leaf_session_id` 精确匹配、`user_id` 交叉校验、活动隔离注册表 | `test_session_isolation.py`（4 例，含跨登录错配、交错、二次登录超时重试） |
| 前台确认支路：后台签收只代表已收到通知 | 需求矩阵 `_is_sufficient`；`DELIVERY_ACK → NOTIFIED` | `test_foreground_background.py`（4 例，含纯前台支路、强度不足矩阵、混合通道） |
| 同一叶从两条代理到达：任一完整有效回执满足该叶 | 一叶多 `RouteSpec`；首满足后兄弟跳 `SUPERSEDED`；迟到第二代理回执幂等接受 | `test_dual_proxy.py`（7 例，含跨叶不作证、交错顺序、未知代理/跳拒绝） |
| 不能替另一叶作证 | 叶级相关性字典 + 事件必须带本叶 `leaf_session_id` | `test_dual_proxy.test_receipt_for_one_leaf_does_not_testify_for_other`、`test_session_isolation` 跨叶用例 |
| 部分超时后重试缺项 | `advance` / `retry_missing` / attempt 与预算 / `EXHAUSTED` | `test_timeout_retry.py`（7 例，含截止边界、仅重试缺项、ack 不延长截止、耗尽后迟到回执仍可结算、失败重试） |
| 返回仍在等待哪一跳的哪种确认 | `WaitingItem.awaiting` + `WaitingItem` 全字段；`TimeoutReport`/`RetryResult` | `test_timeout_retry.test_partial_timeout_names_exact_hops_and_confirmation_kinds`、`test_end_to_end_scenario.test_waiting_report_shape_after_partial_events` |
| 完整、有效回执的防御判断 | `validation.validate_receipt` + 可注入 verifier + 结果枚举 | `test_receipt_validation.py`（7 例）、`test_basic_flow.py` 中无效/不完整/verifier 异常/重复 id |
| 正常场景 | 直连/代理/前台三类通道完整结算 | `test_basic_flow.py`（10 例） |
| 全剧情交错 | 双登录、双代理、前后台、超时重试、重复、错配的单条时间线 | `test_end_to_end_scenario.py::test_full_interleaved_logout_narrative`；`examples/synthetic_scenario.py` 实测输出 |

## 实测验证范围与证据

- 执行环境：macOS（Darwin 27.0.0），`python3` = Python 3.11.6（`/usr/local/bin/python3`）。
- 测试命令 `python3 -m unittest discover -s tests -v`：**52 个用例全部通过（OK）**，
  覆盖上表全部边界与交错情形；测试运行时间约 0.006s，全部为内存合成数据。
- `python3 -m compileall -q federated_logout tests examples`：通过。
- `python3 examples/synthetic_scenario.py`：按时间线输出每步 `ReceiptOutcome` 与
  `WaitingItem` 报告；关键实测轨迹：
  - t=3 前台支路收到后台签收后：`state=notified awaiting=foreground_confirmation ... delivered`；
  - t=4 东代理完整回执后 HR 叶 `accepted_settled`，西代理跳被 `superseded`，等待列表只剩 Wiki；
  - t=8 跨登录错配回执：`rejected_unknown_leaf`，SSO-2 的 PENDING 跳不变；
  - t=10 截止扫描：`newly timed out: sess-wiki-0001:frontchannel_browser awaiting=foreground_confirmation`；
  - t=10 重试生成 `...::a2 deadline=20.0`；t=15 前台确认 `accepted_settled`，SSO-1 完成；
  - t=16 西代理迟到回执 `already_settled`；t=21 SSO-2 自己的叶回执 `accepted_settled`，
    两个活动最终均 `complete=True` 且结算叶 id 互不相交。
- 未做、也不在本任务范围：不连接任何真实账户/设备/外部系统；不实现真实 SAML/OIDC
  协议栈、签名验签或网络投递（仅保留 `verifier` 注入点与 `Dispatch` 意图边界）；
  不生成任何攻击、利用或绕过载荷。所有“恶意/错配”输入仅作为**防御性拒绝**用例。

## 设计备注

- 结算以“实际会话实例”为粒度，而不是用户或系统：`user_id` 只做一致性交叉校验，
  绝不作为结算键；这是“同一用户另一次登录不能被这次回执结束”的根本保证。
- 前台要求按**跳的需求类型**判定，而不是按回执字面量猜测：通道策略在解析期确定
  `requirement`，处理回执时只做“证据种类是否满足该跳要求”的纯判断，规则可测试、可审计。
- 超时以 attempt 为单位：每次派发产生独立 `_Attempt` 与截止时间；弱签收不延长截止；
  重试受 `max_retries` 预算约束，但预算耗尽后到达的合法有效回执仍会被接受（停止的是
  自动重试，不是证据结算），与“协调器只做防御性判断”的定位一致。
