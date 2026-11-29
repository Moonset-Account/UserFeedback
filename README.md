# 档案副本签认 · 纯事件核查接口

柜台办理档案副本时，签认模块按访客版本念出待确认字段，访客可回退更正
其中一项。本包实现一个**纯事件核查接口**：接收待确认字段组、生效版本、
合成终端读回回执、访客确认回执（以及更正与代理更换事件），输出每个字段
组仍缺的签认与可复核的读回证据，覆盖确认和编辑在不同终端交错到达的记录。

- 纯 Python 3.11.6，零第三方依赖，无网络、无文件 I/O、无全局状态；
- 纯函数：不修改任何入参，相同输入恒得相同输出；
- 业务顺序只看事件时间 `observed_at`，与事件在输入列表中的位置无关。

## 目录结构

```
attestation/
  __init__.py    公开 API 汇总
  events.py      字段组与四类不可变事件模型、再确认策略协议
  policies.py    开箱即用的再确认策略
  engine.py      纯函数核查引擎 verify / verify_events 与输出结构
tests/
  test_attestation.py   31 个 unittest 用例（全部使用本地合成数据）
```

## 公开 API

### 输入模型（`attestation.events`）

| 类型 | 含义 |
| --- | --- |
| `FieldSpec(field_id, label, expected_value)` | 待确认字段声明及其期望值 |
| `FieldGroup(group_id, fields, principal_id=None)` | 字段组；`principal_id` 缺省回退为 `group_id`，用于识别"本人" |
| `ReadbackReceipt(receipt_id, group_id, field_id, version, readback_value, observed_at, terminal_id, arrival_index=0)` | 合成终端按某版本念出的读回回执 |
| `ConfirmationReceipt(receipt_id, bound_readback_id, principal, observed_at, terminal_id, arrival_index=0)` | 访客确认回执，绑定且仅绑定一张读回 |
| `FieldCorrection(group_id, field_id, new_value, observed_at, terminal_id, arrival_index=0)` | 回退更正某组中的一个字段 |
| `AgentChange(new_agent, observed_at, terminal_id, arrival_index=0)` | 代理更换事件 |
| `ReconfirmationPolicy` | 协议：`requires_principal_reconfirmation(group_id, change) -> bool` |

### 再确认策略（`attestation.policies`）

| 策略 | 行为 |
| --- | --- |
| `AllGroupsReconfirmation()` | 代理更换后所有组都需本人重新确认 |
| `NoReconfirmation()`（默认） | 代理更换不触发重新确认 |
| `ConfiguredGroupsReconfirmation({"g1", ...})` | 仅配置的组需本人重新确认 |
| `CallableReconfirmationPolicy(fn)` | 把普通函数 `(group_id, change) -> bool` 包装成策略；`verify` 也直接接受同签名函数 |

### 入口（`attestation.engine`，并从 `attestation` 顶层导出）

- `verify(groups, effective_versions, readbacks=(), confirmations=(), corrections=(), agent_changes=(), reconfirmation_policy=None) -> VerificationReport`
  - `effective_versions` 可传整数（各组共用）或 `{group_id: version}` 映射；映射缺组抛 `KeyError`。
- `verify_events(groups, effective_versions, events, reconfirmation_policy=None) -> VerificationReport`
  - 混合事件流入口，内部按类型拆分后等价调用 `verify`；遇到未知事件类型抛 `TypeError`。

### 输出结构

- `VerificationReport.groups: Mapping[str, GroupVerification]`
  - `GroupVerification.missing_attestations`：该组仍缺有效签认的字段 id 元组（空元组即整组完成，`is_complete`）。
  - `GroupVerification.evidence: tuple[ReadbackEvidence, ...]`：每张读回证据的状态与挂在其上的确认结论。
  - `GroupVerification.corrections`、`principal_required_since`（代理更换门槛时间，无则 `None`）、`anomalies`。
- `VerificationReport.orphan_confirmations`：绑定了不存在读回的确认（状态 `orphan`）。
- `VerificationReport.anomalies`：不阻断核查但需暴露的异常（重复 id、未知组/字段、孤儿绑定等）。

读回证据状态常量：`EVIDENCE_CURRENT`、`EVIDENCE_SUPERSEDED_BY_CORRECTION`、
`EVIDENCE_STALE_VERSION`、`EVIDENCE_CONTENT_MISMATCH`、`EVIDENCE_UNKNOWN_GROUP`、
`EVIDENCE_UNKNOWN_FIELD`。

确认状态常量：`CONFIRMATION_VALID` / `CONFIRMATION_VOID` / `CONFIRMATION_ORPHAN`。
失效原因（可叠加）：`REASON_CORRECTION`、`REASON_STALE_VERSION`、
`REASON_CONTENT_MISMATCH`、`REASON_NOT_PRINCIPAL`、`REASON_BOUND_EVIDENCE_UNUSABLE`、
`REASON_ORPHAN_READBACK`、`REASON_CONFIRMATION_BEFORE_READBACK`。

## 核查规则（设计约定）

1. **一次确认只确认其绑定的读回内容**，即该读回承载的单个字段；同组其他
   字段不被覆盖。
2. **更正作废范围**：同组内、引用同一字段且读回发生在更正之前（含同刻，
   同刻按"读回先于更正"决胜）的旧确认一律作废；其他字段与不相关字段组的
   确认保留。更正后的新读回 + 新确认可重新补齐签认。
3. **生效版本**：读回 `version` 与组的生效版本不一致时，证据标记
   `stale_version`，其上确认作废。
4. **内容一致**：读回值与字段 `expected_value` 不符时标记 `content_mismatch`，
   其上确认作废。证据主状态按 已被更正取代 > 旧版本 > 内容不符 的从严优先级。
5. **代理更换由输入策略决定**：策略命中的组记录门槛
   `principal_required_since`（取最近一次适用更换的时间）。门槛之后只有本人
   （`ConfirmationReceipt.principal == FieldGroup.principal_id`）的确认有效；
   代办人确认以 `not_principal_after_agent_change` 作废。门槛之前的确认不受
   影响。
6. **交错与乱序**：事件按 `(observed_at, 类型次序, arrival_index)` 排序重放，
   类型次序为 读回 < 更正 < 代理更换 < 确认。确认时间早于其绑定读回时以
   `confirmation_before_readback` 作废。输入列表顺序不影响结果。
7. **异常不阻断**：孤儿确认、重复 id、未知组/字段引用均收入 `anomalies` 并
   给出明确状态，引擎不抛业务异常（除版本映射缺组、未知事件类型这类用法
   错误外）。

## 运行方法

```bash
# 标准运行（题面指定命令）
python3 -m unittest discover -s tests -v

# 隔离模式同样通过（测试文件会自行把工作区加入 sys.path）
python3 -I -m unittest discover -s tests -v
```

最小用法示例：

```python
from attestation import (
    FieldGroup, FieldSpec, ReadbackReceipt, ConfirmationReceipt, verify,
)

group = FieldGroup("g1", [FieldSpec("name", "姓名", "张三")])
readback = ReadbackReceipt("rb1", "g1", "name", 1, "张三", 10, "T-A")
confirmation = ConfirmationReceipt("c1", "rb1", "g1", 11, "T-B")

report = verify([group], effective_versions=1,
                readbacks=[readback], confirmations=[confirmation])
print(report.group("g1").missing_attestations)  # ()
```

## 验证范围（实测）

测试套件共 31 个用例，分 6 组，全部基于本地合成数据：

- **正常流程（5）**：整组完成、部分确认只覆盖绑定字段、同字段多张读回、
  输入顺序无关、按组生效版本、版本映射缺组报错。
- **更正作废（4）**：同组旧确认作废而同组他字段保留、不相关组保留、更正
  后重新签认补齐、更正早于读回不误伤。
- **版本与内容（3）**：旧版本作废、内容不符作废、多种失效原因叠加与证据
  状态优先级。
- **代理更换策略（6）**：默认无策略、全组策略下本人/代办人区别、配置组
  策略、普通函数策略、多次更换取最近门槛、门槛前后确认的效力。
- **异常（4）**：孤儿确认、重复读回/确认 id、未知组与未知字段、混合入口
  拒绝未知事件类型。
- **交错与纯函数性质（9）**：确认先于读回乱序、四终端完整生命周期、同刻
  更正/读回决胜、同刻代理更换/确认决胜、两个入口等价、入参不被修改、重复
  调用确定性、空组与无事件。

实测证据：在 Python 3.11.6 下 `python3 -m unittest discover -s tests -v`
与 `python3 -I -m unittest discover -s tests -v` 均输出 `Ran 31 tests ... OK`。
