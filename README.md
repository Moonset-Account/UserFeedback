# 柜台读卡器调拨绑定模块（device_binding）

一个柜台读卡器可在班组之间调拨。一次调拨需要**两类相互独立的确认**：

1. **释放回执（RELEASE）** —— 调出方（原班组）确认已释放设备；
2. **验收回执（ACCEPTANCE）** —— 新班组操作员在设备本机上确认。

本模块从一条**乱序、可重送**的事件流中还原：
某一时刻设备绑定在哪个班组、哪一代允许开始会话，以及
**某个晚到的旧确认为什么没有激活新班组**。

实现为纯 Python 3.11，无第三方依赖。

---

## 运行方式

```bash
# 在仓库根目录
python3 -m unittest discover -s tests -v
```

（题目要求的最小运行命令即为此；测试使用本地合成数据，不联网、无外部依赖。）

---

## 核心模型

### 事件流

事件 `DeviceEvent` 是不可变事实，字段要点：

| 字段 | 含义 |
| --- | --- |
| `seq` | **逻辑顺序**，从 0 连续递增。到达顺序无关紧要 |
| `event_id` | 事件身份，用于重送去重 |
| `kind` | `register` / `request` / `confirm` / `cancel` / `reopen` |
| `device_id` + `generation` | 设备身份 = 设备号 + **登记代数** |
| `receipt` | `confirm` 事件携带的、**已单独验签**的回执结果 |

引擎只在历史的**连续前缀**上推进；`seq` 有缺口时，缺口之后的事件会被缓存，
不会拿不完整的历史去判定任何事。补洞后自动按序应用。

### 两类确认（`ReceiptKind`）

- `ReceiptKind.RELEASE`：调出方释放回执
- `ReceiptKind.ACCEPTANCE`：新班组操作员机上加签

回执结果由事件携带（`ReceiptResult.verified` 是已完成的单次验签结论），
本模块**不重新验签**，只做归属与代数一致性判断并记录判定。

### 一条核心不变量

> **旧绑定一直可用到“释放生效”为止。此后直到同一申请、同一登记代数的
> 两类回执齐全，都拒绝会话。**

“释放生效”= 一条 `verified=True`、属于当前生效绑定班组、且代数一致的
RELEASE 回执被计入；此刻旧绑定被撤销，设备处于“无人持有”的空档，
会话一律拒绝，直到 ACCEPTANCE 也到齐，绑定转给新班组。

---

## 公开 API

```python
from device_binding import (
    BindingEngine, EventBuilder,
    DeviceEvent, DeviceRegistration, ReceiptResult,
    ReceiptKind, TransferState, EventKind, DenialReason,
    Binding, EvaluateResult, BindingStatus,
    ReceiptVerdict, SubmitResult,
    EventRejected, IncompleteHistory, UnknownDevice,
)
```

### `BindingEngine`

| 方法 | 说明 |
| --- | --- |
| `submit(event) -> SubmitResult` | 提交一个事件；缓存/应用/去重/回执判定结果都在返回值里 |
| `submit_all(events) -> list[SubmitResult]` | 批量提交 |
| `evaluate_session(device_id, at_seq=None) -> EvaluateResult` | 能否开会话、归属班组、允许的会话代数 |
| `snapshot(device_id, at_seq=None) -> BindingStatus` | 还原某时刻的绑定视图 |
| `binding(device_id, at_seq=None) -> Binding \| None` | 当前生效绑定 |
| `request_status(device_id, request_id, at_seq=None) -> TransferState` | 某申请的当前状态 |
| `explain_receipt(receipt_id, at_seq=None) -> list[ReceiptVerdict]` | **每次**投递该回执的判定（含未计入的原因） |
| `request_attempts(device_id, request_id, at_seq=None) -> dict` | 某申请上按类别的全部回执尝试 |
| `applied_seqs` / `buffered_seqs` / `missing_seqs` | 已应用 / 因缺口缓存 / 从未收到的 seq |

`at_seq` 为该时刻的**逻辑 seq**；缺省为当前全部历史。
若该 seq 尚未收到或落在缺口之后，抛 `IncompleteHistory`（携带缺失 seq）。

### `EvaluateResult`

```python
allowed: bool
reason: DenialReason | None
team: str | None
era_generation: int | None
```

`era_generation` 即“允许的会话代数”——当前绑定所处的登记代数。

### `ReceiptVerdict`（定位“晚到旧确认”的关键）

每次投递一条回执都会留下一份判定：

```python
counted: bool       # 是否计入该申请
activated: bool     # 是否因本回执而使两类确认齐全、完成激活
reason: DenialReason | None
detail: str         # 中文说明
seq / device_id / generation / epoch
```

典型回答“为什么没激活新班组”：

```python
v = engine.explain_receipt("a1-old")[0]
# v.counted   == False
# v.activated == False
# v.reason    == DenialReason.REGISTRATION_MISMATCH
# v.detail    == "设备已重新登记为代数 1，属于代数 0 的旧回执不能计入当前申请"
```

### 拒绝原因 `DenialReason`

| 值 | 含义 |
| --- | --- |
| `NO_ACTIVE_REQUEST` | 该登记代数下没有调拨申请 |
| `TRANSFER_CANCELLED` | 唯一申请已取消 |
| `REGISTRATION_MISMATCH` | 申请/绑定属于别的登记代数 |
| `RECEIPT_REGISTRATION_MISMATCH` | 回执登记代数与申请/设备不一致 |
| `RECEIPT_UNVERIFIED` | 回执单独验签未通过 |
| `MISSING_RECEIPT` | 还缺一类回执 |
| `BINDING_CONFLICT` | 释放方与当前持有班组不符 |
| `ALREADY_COMPLETED` | 已完成却无绑定（不一致状态，拒绝而非猜测） |
| `DUPLICATE_EVENT` | 事件重送，已忽略 |
| `UNKNOWN_REQUEST` | 回执指向不存在的申请 |
| `REQUEST_CANCELLED` / `REQUEST_COMPLETED` | 回执迟到于取消/完成之后 |
| `DUPLICATE_RECEIPT` / `SUPERSEDED_RECEIPT` | 同类确认已计入，后续不再改变结果 |

---

## 语义细则

### 状态机（单个申请）

```
            request
               │
               ▼
            ┌─────┐   cancel(未生效前)   ┌───────────┐   reopen   ┌──────────┐
            │ OPEN│ ───────────────────▶ │ CANCELLED │ ─────────▶ │ REOPENED │
            └─────┘                       └───────────┘             └──────────┘
               │ 两类回执齐全且代数一致                                  │
               ▼                                                        │
          ┌───────────┐ ◀──────────────────────────────────────────────┘
          │ COMPLETED │        两类回执齐全且代数一致
          └───────────┘
```

- **取消**：仅当释放尚未生效时才生效。释放一旦生效（设备已离手），取消是空操作
  ——否则可借取消把设备“复活”回原班组。
- **撤回后重开**：`reopen` 清空该申请已计入的回执（`epoch += 1`），
  重开前的验收/释放都不能复用，必须重新提供**新鲜**的两类确认。
- 同一 `request_id` 的重复定义按逻辑顺序**取第一条**，后到者忽略。
- 同一类回执已计入后，再来一条同类（不同 `receipt_id`）不改变结果，
  记为 `SUPERSEDED_RECEIPT`。

### 设备身份与代数

- 设备身份 = `(device_id, generation)`。
- `register` 只在代数**严格增大**时改变身份；旧代数的迟到注册被忽略（幂等）。
- **生效中的绑定不因重新登记而消失**：原班组一直持有到释放生效。
- 旧代数的回执永远不能与新代数的申请合并；每条被拒回执都有可读原因。

### 乱序与重送

- 到达顺序无关，状态只由**按 seq 排序后的连续前缀**决定。
- 同 `event_id` 的重送返回 `duplicate=True`，不重复应用。
- 同一 `seq` 上出现不同 `event_id` 视为矛盾，抛 `EventRejected`。
- 同一 `receipt_id` 换 `event_id` 再投递：不会被重复计入。

---

## 测试与验证范围（`tests/`）

全部使用本地合成数据，共 39 个用例，`python3 -m unittest discover -s tests -v` 实测通过。

| 文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `test_transfer.py` | 8 | 正常全程调拨；绑定在释放前持续可用；释放即时撤销会话；验收先到/释放先到两种顺序；未验签回执不计入 |
| `test_ordering.py` | 6 | 逆序到达；缺口缓存与补齐；`missing_seqs` 报告；`event_id` 重送去重；换 id 重投同一回执；乱序与顺序结果一致 |
| `test_reregistration.py` | 4 | 重新登记后旧回执不激活；新代数需新申请+新回执；旧代数释放无法拆掉新绑定；重复注册幂等 |
| `test_cancel_reopen.py` | 7 | 取消保留绑定；释放后取消不可回滚；取消后回执失效；重开需全新回执；未知/未取消申请的 reopen 空操作；完成后取消空操作 |
| `test_snapshot.py` | 6 | 逐时间点快照（bound/requested/released/activated）；后续事件不改变旧快照；代数随登记变化；跨缺口快照抛 `IncompleteHistory`；未知设备；连续多次调拨 |
| `test_conflicts.py` | 8 | 同设备并发两申请；未知申请的释放；非持有班组的释放被拒；同类回执被取代；回执内设备不符；重复申请定义取首条；`seq` 冲突抛错；以及一条端到端的“晚到旧确认”取证路径 |
| `support.py` | — | 测试脚手架（统一 seq 游标、引导绑定、断言助手） |

### 已验证的行为

上述用例**实测断言**通过，包括：
正常调拨、两类确认任一先到、乱序+缺口+重送、跨登记代数的旧回执失效、
取消与撤回后重开、任意时间点快照与代际重建，以及晚到旧回执的逐条取证。

### 未覆盖 / 明确不做

- **不做密码学验签**：题面说明“每类确认单独验签后的结果已随事件给出”，
  本模块只消费 `verified` 结论，不实现签名算法。
- 不做持久化、并发线程安全、网络接入——均为纯内存事件重放。
- 不实现设备端固件或真实读卡逻辑；`EventBuilder` 仅用于构测试数据。
- 同一设备号下的多条独立申请若同时“两类齐全”，按“先到先达且当前无持有者”
  决定归属；题面未给出该竞争下的业务裁决，模块选择保守地只让首个成立者激活，
  并可用 `request_attempts` 观察其余申请为何停留在未完成。

---

## 快速上手

```python
from device_binding import BindingEngine, EventBuilder, ReceiptKind

engine = BindingEngine()
b = EventBuilder("reader-01", generation=0)

# 初始：供应商 → 班组 A
b.register()
b.request("boot", "vendor", "A")
b.confirm("boot-r", ReceiptKind.RELEASE, "boot", "op-vendor")
b.confirm("boot-a", ReceiptKind.ACCEPTANCE, "boot", "op-A")

# 调拨：A → B
b.request("t1", "A", "B")
b.confirm("t1-r", ReceiptKind.RELEASE, "t1", "op-A")
b.confirm("t1-a", ReceiptKind.ACCEPTANCE, "t1", "op-B")

for ev in reversed(b.events):        # 故意逆序投递
    engine.submit(ev)

print(engine.evaluate_session("reader-01"))
# EvaluateResult(allowed=True, reason=None, team='B', era_generation=0)

print(engine.snapshot("reader-01", at_seq=5))
# 还原“已释放、尚未激活”的空档时刻
```
