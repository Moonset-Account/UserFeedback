# 急诊审批席位回执核对模块（合成事件）

急诊诊室共用一个审批席位，交班时可能存在等待前一班读回确认的回执。
本模块**只处理本地合成事件**：输入席位的交接版本时间线、请求签发时间、
代班/补班区间与回执引用的版本，输出每个请求可采纳的签认及其版本依据。
不读取任何凭据，不联网，不包含任何攻击性或利用性代码。

## 领域规则

时间统一使用整数合成时钟（可视为分钟刻度）。

1. **当班判定**：当班区间为半开区间 `[start, end)`，左含右不含。回执
   发出时刻身份必须当班；临时代班可在 `revoked_at` 中途撤销，撤销时刻
   起（含）发出的回执按 `substitute_revoked_mid_shift` 驳回。
2. **版本有效性**：回执引用的版本必须存在（否则 `unknown_version`），
   且在回执发出时刻已经生效（否则 `version_not_effective_yet`）。
3. **新旧版本以读回到达时刻为准**：交班时回执可能尚未读回，因此回执
   发出时引用的是当时版本，到达时可能已被新交接取代。
   - 到达时引用版本仍是当前版本 → 采纳，依据 `current_version`；
   - 引用版本已被取代 → 属于"旧回执"，进入宽限期判定。
4. **宽限期**：旧回执读回延迟 `arrival_at - 取代交接时刻` 不超过
   `grace_period`（边界含等于）时，可结束**原请求**，依据记为其引用的
   旧版本 `stale_within_grace`；超出宽限按 `stale_grace_expired` 驳回。
5. **重新发起隔离**：旧回执不能用于取代交接之后（请求签发时刻
   `>= 取代交接时刻`）重新发起的请求，按 `stale_used_for_reissued_request`
   驳回；该判定优先于宽限期判定。
6. **两人确认**：`requires_two=True` 的请求需要两个**不同当班身份**的
   采纳签认；同一身份的后续有效回执按 `duplicate_identity` 驳回，
   不计入独立身份。
7. **逆序抵达无关性**：聚合按回执发出时间（及回执标识）稳定排序处理，
   读回到达的先后不改变结论。
8. **补班重叠**：补班与正班重叠时，两个独立当班身份可共同满足两人事项。
9. 引用未知请求的回执进入孤儿清单 `orphan_receipts`；无回执的请求仍
   出现在结果中并标记为未满足。

## 公开 API

包名 `receipt_audit`，无第三方依赖，Python 3.11 标准库实现。

| 名称 | 说明 |
| --- | --- |
| `Handover(version, at)` | 交接版本，`at` 时刻（含）起生效；构造时校验版本连续、时刻唯一 |
| `Duty(identity, start, end, kind, revoked_at=None)` | 当班区间；`kind` 取 `DUTY_REGULAR` / `DUTY_SUBSTITUTE` / `DUTY_MAKEUP` |
| `Request(request_id, issued_at, requires_two=False, generation=1, superseded_at=None)` | 待签认请求；重发请求用新 `request_id` 与递增 `generation` |
| `Receipt(receipt_id, request_id, identity, issued_at, ref_version, arrival_at=None)` | 回执；`arrival_at` 缺省等于 `issued_at`（即时读回），不得早于发出时间 |
| `SeatContext(handovers, duties, grace_period)` | 席位上下文，提供 `version_at(t)`、`active_identities(t)`、`inspect_receipt(...)` |
| `audit_receipts(context, requests, receipts) -> AuditResult` | 核对入口，按请求输出采纳/驳回结论 |
| `AuditResult.request_audits` / `orphan_receipts` / `for_request(id)` / `summary()` | 结果访问 |
| `RequestAudit.adopted` / `.rejected` / `.satisfied` / `.basis_versions` | 单请求结论与版本依据 |
| `Adoption(receipt_id, identity, basis, ref_version, basis_version)` | 采纳项，`basis` 为 `current_version` 或 `stale_within_grace` |
| `Rejection(receipt_id, identity, reason, ref_version, detail)` | 驳回项，`reason` 见 `REASON_*` 常量 |

最小示例：

```python
from receipt_audit import (
    Duty, Handover, Receipt, Request, SeatContext, audit_receipts,
)

ctx = SeatContext(
    handovers=[Handover(0, 0), Handover(1, 100)],
    duties=[Duty("A", 0, 100), Duty("B", 100, 200)],
    grace_period=30,
)
req = Request("R1", issued_at=50)
receipt = Receipt("r1", "R1", "A", issued_at=90, ref_version=0, arrival_at=110)
result = audit_receipts(ctx, [req], [receipt])
print(result.summary())
# 请求 R1（需 1 人）-> 已满足
#   采纳 r1 身份=A 依据=stale_within_grace 引用版本=0 版本依据=0
```

## 运行方法

```bash
# 单元测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 四类交错场景的端到端合成演示
python3 -I demo_scenarios.py
```

## 验证范围

`tests/test_receipt_audit.py` 共 20 个用例，全部基于本地构造的合成数据：

- 正常场景：单人当前版本采纳（T1）、两人独立身份确认（T2）、
  同身份重复签认不计独立身份（T3）。
- 宽限期与旧回执：宽限内旧回执结束原请求（T4）、宽限边界含等于且
  超出 1 单位即驳回（T5）、旧回执禁用于重发请求（T6）、重发判定
  优先于超期判定（T7）、零宽限期语义（T20）。
- 代班撤销：撤销前有效（T8）、撤销时刻（含）起驳回（T9）。
- 逆序抵达：打乱读回顺序结论完全一致且采纳顺序按发出时间稳定（T10）、
  逆序不影响超期驳回（T11）。
- 补班重叠：重叠区间提供第二独立身份（T12）、半开区间右边界下班（T13）。
- 边界与异常：未知版本/未来版本（T14）、交接时刻版本切换（T15）、
  非当班与未登记身份（T16）、孤儿回执与空请求（T17）、构造期
  输入校验（T18）、到达早于发出拒绝构造（T19）。

实测证据：`python3 -m unittest discover -s tests -v` 结果为
`Ran 20 tests ... OK`；`python3 -I demo_scenarios.py` 输出四个场景的
采纳/驳回明细，与规则逐条对应。

## 目录结构

```
receipt_audit/
  __init__.py   # 公开 API 导出
  model.py      # 合成事件 dataclass、依据与原因常量、构造校验
  seat.py       # SeatContext：版本时间线、当班判定、单回执核对
  audit.py      # 聚合：独立身份计数、重复签认、孤儿回执、文本汇总
tests/
  test_receipt_audit.py
demo_scenarios.py
```
