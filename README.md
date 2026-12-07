# 签认凭据汇总库（`signoff`）

一份需本人签认的文书在**手机**与**自助屏**上接续阅读，两端分页、缩放、换行不同。
本库把“稳定的段落版本 + 字符区间”“设备每次真正可见的内容”“遮挡时段”“本人确认时间”
汇总为可核验、可重放的**签认凭据**，并在签字前给出**缺读区间**与**能重放的有效观察片段**。

- 语言：Python 3.11（开发与实测版本 **3.11.6**）
- 依赖：**仅标准库**（`dataclasses` / `json` / `hashlib` / `difflib` / `unittest`），无需安装任何第三方包
- 数据：全部验证均使用本地合成数据；不联网、不接触真实账户/设备、不读取凭据

---

## 1. 题面规则到实现的对应

| 题面要求 | 实现位置与语义 |
| --- | --- |
| 稳定的段落版本及字符区间 | `ParagraphVersion(paragraph_id, version, text)`；`CharRange(paragraph_id, version, start, end)` 为 Unicode 码点半开区间 `[start,end)`；`Clause` 把关键条款绑定到具体版本与区间和规定时长 `required_seconds` |
| 设备上每次真正可见的内容 | `VisibilityReport(observation_id, session_id, start, end, ranges=[CharRange...])`：一条上报表示 `[start,end)` 内所列字符窗口确实可见（曝光语义，不是页面加载） |
| 遮挡时段 | `Occlusion(occlusion_id, start, end, session_id?, ranges?, reason?)`；`ranges=None` 为全屏遮挡，否则只切指定字符区间；`session_id=None` 对所有设备生效 |
| 本人确认的时间 | `CredentialLedger.build_signing_report(confirmed_at=...)` 或 `ledger.confirm(t)`；确认时间是评估右边界，之后的可见时间被裁剪 |
| 同一**已认证**阅读会话内连续可见达到规定时长才算已读 | 引擎只采纳 `Session.authenticated=True` 的会话；未认证/未知会话证据不计入（报告归因 `unauthenticated_only`） |
| 允许滚动重叠区接续 | 同一 session 内，两个可见原子时间相交/相邻且字符窗口有**正长度重叠**时连通；并查集把整条滚动轨道聚成一个 `Episode`，其字符并集覆盖整条条款、时间并集长度 ≥ `required_seconds`（边界等号成立）即达标 |
| 换设备不得拼接两段停留时间 | 连通只发生在同一 `session_id` 内；手机段 + 自助屏段即使时间/字符互相重叠也不会合并。逐会话给出 `SessionEvaluation.best_dwell_seconds` |
| 已完成的条款可以继承 | 达标片段签发确定性 `ReadCredential`；凭据随汇总库保留，跨会话/跨设备进入签字报告；条款修订后内容逐字未变（哪怕偏移因别处编辑平移）时，旧凭据以 `provenance="inherited"` 继承到新绑定 |
| 条款修订仅作废受影响内容的凭据 | `revise_paragraph(...)` 用 `difflib` 求旧坐标改动区间（也可显式传 `changed_ranges`）；仅当改动与条款区间相交（纯插入点落在条款内部也算）时作废该绑定的有效凭据，其余保留并可继承 |
| 签字前给出缺读区间 | `SigningReport.missing: list[MissingRead]`：原因枚举、`never_visible_ranges`（任何已认证会话都没显示过的字符区间）、逐会话努力值、`shortfall_seconds` |
| 能重放的有效观察片段 | `ReplayFragment`（自包含段落/条款/会话/观察/遮挡 + 期望 Episode + sha256 指纹）与 `ReplayBundle`（有序操作日志）；`replay_fragment()` / `replay_bundle()` 离线复算并逐字段核对，篡改指纹即报错 |

---

## 2. 运行方法

在本工作区根目录（含 `signoff/` 与 `tests/`）执行：

```bash
# 题面指定的验证命令
python3 -m unittest discover -s tests -v

# 内置合成场景自检（打印摘要，内含整包重放与全部片段重放结果）
python3 -m signoff

# 输出完整签字报告 JSON（含凭据、缺读、片段、操作日志包）
python3 -m signoff --json

# 运行单个测试模块
python3 -m unittest tests.test_ledger -v
```

无需 `pip install`。若环境要求隔离解释器，直接使用 Python 3.11.6 的 `python3` 即可。

---

## 3. 30 秒快速开始（合成数据）

```python
from signoff import (
    CredentialLedger, ParagraphVersion, Clause, Session,
    VisibilityReport, CharRange,
)

text = "协议标题\n关键条款：本人已阅读并理解全部责任，连续阅读须满三秒。\n结尾"
clause_text = "关键条款：本人已阅读并理解全部责任，连续阅读须满三秒。"
s = text.index(clause_text)
e = s + len(clause_text)

ledger = CredentialLedger()
ledger.register_paragraph(ParagraphVersion("p1", "v1", text))
ledger.register_session(Session("s-phone", "phone-1", authenticated=True))
ledger.register_clause(Clause("c1", "p1", "v1", s, e, required_seconds=3.0))

# 手机端滚动：两个相邻曝光窗口在 [s+14, s+18) 重叠，接续成一条 7 秒轨道
ledger.add_observation(VisibilityReport(
    "obs-1", "s-phone", 0.0, 3.0, [CharRange("p1", "v1", s, s + 18)]))
ledger.add_observation(VisibilityReport(
    "obs-2", "s-phone", 3.0, 7.0, [CharRange("p1", "v1", s + 14, e)]))

report = ledger.build_signing_report(confirmed_at=10.0)
print(report.all_satisfied)          # True
print(report.credentials[0].dwell_seconds)   # 7.0
print(report.to_json())             # 完整可审计 JSON
```

更多端到端样例见 `signoff/demo.py`（手机滚动 + 自助屏 + 遮挡打断 + 修订作废/继承）。

---

## 4. 公开 API

### 4.1 数据模型（`signoff.model`，均可用 `to_dict()` / `from_dict()` 序列化）

- `CharRange(paragraph_id, version, start, end)`：半开码点字符区间；`overlap()` 求正交集。
- `ParagraphVersion(paragraph_id, version, text)`：稳定段落版本；`content_hash`、`slice()`。
- `Clause(clause_id, paragraph_id, version, start, end, required_seconds, label="")`：关键条款绑定；`binding_key()` 为 `(clause_id, paragraph_id, version, start, end)`。
- `Session(session_id, device_id, authenticated=True, note="")`：已认证阅读会话与设备。
- `VisibilityReport(observation_id, session_id, start, end, ranges, note="")`：一次真正可见的持续片段。
- `Occlusion(occlusion_id, start, end, session_id=None, ranges=None, reason="")`：遮挡时段。
- `ReadCredential`：凭据（确定性 `credential_id`），字段含绑定坐标、`session_id/device_id`、
  `episode_id`、`observation_ids`、`dwell_seconds`、`achieved_at`、`status`（`valid`/`voided`）、
  `provenance`（`direct`/`inherited`）、`inherited_from`、`status_note`。
- `Episode` / `SessionEvaluation` / `ClauseEvaluation`：引擎判定明细（轨道、覆盖区间、停留时长）。
- `MissingRead`：缺读说明；`ClauseReport`：单条款结论；`SigningReport`：汇总报告。
- `ReplayFragment` / `ReplayBundle`：重放片段与操作日志包。
- `LedgerError(ValueError)`：契约违规（未知会话/段落、重复 ID、区间越界、时间倒置、指纹篡改等）。

### 4.2 `CredentialLedger`（`signoff.ledger`）

录入与管理：

- `register_paragraph(p)` / `register_session(s)` / `register_clause(c) -> list[ReadCredential]`
  （同一 `clause_id` 换绑新版本时，内容切片一致的有效旧凭据自动继承，返回新凭据）
- `add_observation(report)` / `add_occlusion(occlusion)`（严格校验会话、段落版本与偏移边界、ID 唯一）
- `confirm(at)`：记录本人确认时间
- `revise_paragraph(paragraph_id, new_version, new_text, changed_ranges=None, at=None) -> RevisionResult`
  （自动 diff 或使用显式旧坐标改动区间；即时作废受影响凭据；返回
  `affected_clause_ids / unaffected_clause_ids / voided_credential_ids / changed_ranges_old`）

评估与出报告：

- `reconcile(confirmed_at=None) -> dict[binding_key, ClauseEvaluation]`：评估**全部历史绑定**，
  幂等 upsert 确定性凭据，应用修订作废与继承传播；重复运行不产生重复凭据。
- `build_signing_report(confirmed_at=None) -> SigningReport`：核心签字前产物，含
  `all_satisfied`、`credentials`（当前绑定下有效凭据，按 ID 排序）、`clauses`、`missing`、
  `fragments`（全部历史轨道，按片段 ID 排序）、`bundle`（操作日志包）、`report_digest`。
- `export_ops() -> list[dict]` / `CredentialLedger.from_ops(ops)` / `apply_op(op)`：事件日志重放。

### 4.3 重放（`signoff.replay`）

- `replay_bundle(bundle: ReplayBundle | dict | str) -> SigningReport`：按操作日志重建账本并复算报告；
  同一输入下 `report_digest` 与核心字段逐字段一致（测试已断言）。
- `replay_fragment(fragment: ReplayFragment | dict) -> dict`：先校验 sha256 指纹，再用片段内嵌数据
  重建最小账本复算 Episode，返回 `{"ok", "checks", "replayed_episode", ...}`；指纹不符抛 `LedgerError`。
- `build_report_from_ops(ops, confirmed_at=None)`：直接从日志出报告。

### 4.4 报告原因码

- 条款结论 `ClauseReport.reason`：
  `read_within_authenticated_session`（本绑定会话达标）、
  `inherited_completed_clause`（仅靠跨版本继承）、
  `certified_with_inheritance`（直接 + 继承并存）。
- 缺读 `MissingRead.reason`：
  `no_observation`（无任何相关上报）、
  `unauthenticated_only`（只有未认证会话证据）、
  `insufficient_duration`（有单会话完整覆盖轨道但时长不足，附 `shortfall_seconds`）、
  `device_switch_split`（字符在多设备上的并集已全覆盖，但没有任何单会话轨道读完整条）、
  `broken_continuity`（滚动跳变/时间空档/遮挡导致轨道断裂或覆盖不全，附 `never_visible_ranges`）、
  `voided_by_revision`（凭据因修订受影响被作废且当前绑定无有效证据）。
- 片段 `ReplayFragment.kind`：`qualifying`（达标且凭据有效）、`effort`（未达标轨道的有效观察）、
  `voided_qualifying`（曾达标但凭据已被修订作废，保留审计重放）。

---

## 5. 判定算法（精确语义）

1. **证据原子化**：每条 `VisibilityReport` 的每个 `CharRange` 与时间区间构成
   `(t0,t1) × (w0,w1)` 矩形；字符窗口先与条款区间 `[start,end)` 求交。
2. **遮挡扣除**：遮挡也是矩形（全屏遮挡字符维无限；区间遮挡为有限字符矩形）。
   用轴对齐矩形差集把可见矩形切成至多 4 块；时间遮挡切时间、字符遮挡切字符，
   多条遮挡顺序扣除。遮挡按 `session_id` 过滤，区间遮挡按段落版本锚点过滤。
3. **确认截止**：`confirmed_at` 把所有原子时间右裁剪到确认时刻。
4. **会话隔离与接续图**：仅同一 `session_id` 的原子参与；两原子连边当且仅当
   时间区间相交或相邻（允许 `gap_tolerance` 秒上报抖动，默认 `0.0` 严格）**且**
   字符窗口交集长度 `> 0`（仅端点相接不算重叠）。并查集连通分量 = 一条连续阅读轨道 `Episode`。
5. **达标判定**：轨道字符区间并集完整覆盖条款 `[start,end)`，且成员时间区间并集长度
   （重叠上报不重复计）`+ 1e-9 >= required_seconds`。边界恰好等于规定时长算达标。
6. **凭据与指纹**：`episode_id = sha1(排序后 atom_id)` 前 12 位；
   `credential_id = "cred-" + sha256([binding_key, episode_id])` 前 16 位；
   片段与报告摘要均为确定性 sha256。无随机数、无系统时钟调用，重放结果稳定。
7. **修订影响**：`difflib.SequenceMatcher` 码点级 opcode；`replace/delete` 取旧坐标正区间，
   `insert` 取插入点 `[p,p]`。条款区间与改动正交集相交，或插入点严格位于条款内部 => 受影响。
   作废只作用于该条款绑定的凭据；内容切片相等的新绑定通过继承衔接。

---

## 6. 验证范围与实测证据

### 6.1 自动化测试（题面命令）

命令：`python3 -m unittest discover -s tests -v`（Python 3.11.6，macOS）

实测结果：**Ran 49 tests … OK**（0 失败、0 错误）。测试文件与覆盖：

| 测试文件 | 用例数 | 覆盖的题面场景 / 边界 / 交错 |
| --- | --- | --- |
| `tests/test_engine.py` | 20 | 区间合并/补集；时间并集去重；矩形差集；全屏/区间遮挡切分；单窗口达标；**时长边界 3.0 达标 / 2.999 不达标**；滚动正重叠接续；时间重叠不重复计时；**仅端点相接视为跳变**；时间空档断链与 tolerance 衔接；遮挡把 10 秒切成 3+3 且低于 5 秒阈值；区间遮挡删字符；他会话遮挡不生效；**两设备不拼接**；**跨设备时间+字符双重叠的交错假达标**；未认证排除；确认时间裁剪；异版本区间忽略；并查集分组 |
| `tests/test_ledger.py` | 17 | 正常单设备签发凭据并可重放；账本级时长边界与 shortfall；滚动链凭据保留两条观察 ID；**换设备 6+6≠10**；**手机完成后自助屏片段不影响已继承结论**；跨设备交错分流（`device_switch_split`）；同会话交错重叠续成 9 秒轨道；遮挡断链与缺读短差；缺读字符区间可直接指引重显；`no_observation` / `unauthenticated_only`；确认时间 cutoff（4 秒不达标、5 秒达标、`confirm()` 路径）；**修订只作废 D、A 保留**；diff 只命中改动段；**前置插入导致偏移平移但文本不变时凭据继承**；未知会话/重复 ID/越界/非法区间报错 |
| `tests/test_replay.py` | 8 | 操作日志 JSON 往返后 `report_digest` 与全部核心字段（凭据/条款/缺读/片段）逐字段相等；`ReplayBundle` JSON/dict/字符串三种重放入口；重放后继承谱系一致；**报告全部片段逐一 `replay_fragment` 通过**；篡改期望时长 / 篡改观察内容均被指纹拒绝；片段 dict 往返；报告 JSON 含必需章节且中文不转义 |
| `tests/test_demo.py` | 4 | 内置合成场景 `signoff.demo.demo_summary()` 回归：整包重放摘要一致、8 个片段全部可重放；cA/cB 继承满足、cC 遮挡断链、cD 修订作废；凭据谱系与停留时长正确；缺读归因正确 |

### 6.2 内置合成场景实测

`python3 -m signoff` 实测摘要（本次开发环境真实执行）：

- `replay_digest_match = true`，`fragments_replay_ok = true`，`fragment_count = 8`，`operation_count = 27`
- 条款结论：`cA`（手机滚动重叠 7s，修订后继承 v2）、`cB`（自助屏 4s，修订后继承）满足；
  `cC` 被遮挡切成两条 2.5s 轨道 -> `broken_continuity`；`cD` 修订改动落入条款 -> `voided_by_revision`
- `python3 -m signoff --json` 输出可被标准 `json` 解析，含全部 8 个片段与 27 条操作日志。
- `python3 -m compileall -q signoff tests` 通过。

### 6.3 验证边界（如实说明）

- 以上全部为**本地合成数据与离线功能测试**，未接入任何真实设备、账户、网络或真实文书；
  本库只实现题面规定的防御性凭证汇总与判定，不包含、也不会生成任何采集、攻击、绕过或利用载荷。
- 测试证明的是**本仓库实现的语义与上述规则一致且可确定性重放**；未在真实手机/自助屏 SDK
  上报格式上做联调——真实接入时只需把设备曝光回调映射为 `VisibilityReport`、把遮罩/弹窗事件
  映射为 `Occlusion`（必要时用 `gap_tolerance` 适配上报抖动）。

---

## 7. 目录结构

```
workspace/
├── README.md                 # 本文件：公开 API、运行方法、验证范围
├── .gitignore
├── signoff/                  # 库包（仅标准库）
│   ├── __init__.py           # 公开 API 导出
│   ├── model.py              # 领域模型、序列化、指纹
│   ├── engine.py             # 矩形裁剪 / 遮挡 / 重叠接续 / 逐会话评估（纯函数）
│   ├── ledger.py             # CredentialLedger：录入、修订作废、继承、报告、操作日志
│   ├── replay.py             # 整包 / 单片段重放与指纹校验
│   ├── demo.py               # 本地合成场景（被 tests/test_demo.py 与 CLI 复用）
│   ├── cli.py                # `python3 -m signoff` 入口
│   └── __main__.py
└── tests/
    ├── test_engine.py        # 引擎几何与连续性边界（20）
    ├── test_ledger.py        # 账本工作流 / 交错 / 修订 / 校验（17）
    ├── test_replay.py        # 序列化与重放 / 防篡改（8）
    └── test_demo.py          # 合成演示场景回归（4）
```

## 8. 设计假设与可调项

1. 字符偏移为 Python `str` 的 Unicode 码点下标；若设备侧给出 UTF-16 码元或像素坐标，
   需在适配层转换为码点区间后再录入。
2. 时间为调用方提供的同一单调时钟秒值（`int`/`float`）；库不读取墙钟，保证测试与重放确定。
3. 默认 `gap_tolerance=0.0`（严格连续）；设备上报存在固定抖动时可在构造账本或评估时放宽，
   但重叠字符要求始终为**正长度**。
4. 修订改动区间默认由 `difflib` 码点比对生成；若修订系统能提供权威变更范围，
   优先通过 `changed_ranges` 显式传入（旧坐标；纯插入用 `[p, p]` 点区间）。
5. 库是纯离线判定与凭证管理组件，不负责身份认证本身——会话的 `authenticated` 状态由
   上游已认证阅读会话（登录/设备证书/会话令牌校验）保证后如实登记。
