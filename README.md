# 可重放签认模块（replayable-signoff）

同一个终端上支持 **本人操作 / 代办人代填 / 本人复核** 三类事件的可重放签认（sign-off）模块。
输入为**有版本的表单字段**、**字段间依赖图**、**当前操作人**以及**本人实际看过的内容摘要**；
每次复核确认只覆盖「当时看过的字段 + 其全部依赖值」的版本快照。签发时给出仍需本人复核的
**最小字段集合**，并逐项解释「是哪个人的哪次确认」导致某字段必须重新展示。

零第三方依赖，仅使用 Node.js 内置能力（`node:crypto`、`node:test`）。全部验证使用本地合成数据，
不访问网络、不接触真实账户或外部系统。

- 运行环境：Node.js `>= 24`（开发与实测版本 **v24.15.0**，macOS Darwin）
- 实测日期：2026-12-08

---

## 1. 题面要求与实现映射

| 题面要求 | 实现 |
| --- | --- |
| 有版本的表单字段 | 字段带单调递增 `version` 与值摘要 `digest`；每次提交式改写产生新修订并写入 `history`（`src/signoff.mjs` `applyEvent`） |
| 字段间依赖 | `dependencies: { 字段id: [直接上游id...] }`，构造时校验未知引用与环；自动求传递闭包 `dependencyClosure` |
| 当前操作人 | 每个事件携带 `actor = { id, name, role }`，`role ∈ 'self' \| 'agent'`；角色与事件类型强制匹配 |
| 本人实际看过的内容摘要 | `recordReview({ viewed: [{ fieldId, summary, digest? }] })`；`summary` 为看过内容摘要，可选 `digest` 供完整性校验 |
| 确认只覆盖当时看过的字段及其依赖值 | 确认的 `coverageFieldIds` = 看过字段 ∪ 传递依赖；`bindings` 快照每个节点确认时刻的 `{ version, digest }` |
| 改写上游再改回原值，其间有外部效力确认 → 旧确认不可复用 | `judgeConfirmation` 的 `intervening-external-confirmation` 判定：定位「改写→改回」事件区间，查找区间内覆盖漂移字段的 `external:true` 确认，污染否决并产出归因 |
| 纯草稿撤销允许沿用 | `draft.edit` 只写 `draft` 工作区、不推进权威版本；`undoDraft` 清空草稿；确认绑定版本始终精确命中（`exact-version`） |
| 签发列出最小复核集合 + 人/确认归因 | `issue()` / `evaluate()` 返回 `minimalRereviewFields` 与每个字段的 `rootCause`（含 `person`、`confirmationId`、`eventId`、`externalRef`、区间） |
| 可重放 | 事件溯源：所有状态由事件日志归约；`snapshot()` 导出纯 JSON，`restoreSnapshot()` / `replaySignoff()` 完整重放；签发决策本身也作为 `issuance` 事件入日志 |

---

## 2. 目录结构

```
.
├── package.json              # type: module；npm test / npm run demo 脚本（无依赖）
├── index.mjs                 # 公开桶入口（re-export src/signoff.mjs）
├── src/
│   └── signoff.mjs           # 核心：模型、事件归约、复用判定、签发评估、引擎、重放/快照
├── tests/
│   ├── helpers.mjs           # 合成人物/字段/依赖与题面交错场景编排（非 *.test.mjs，不会被直接执行）
│   ├── core.test.mjs         # 装载、闭包、覆盖快照、角色守卫、校验、摘要、证据不自洽、重复 id
│   ├── roundtrip.test.mjs    # 题面主场景：外部污染 vs 草稿撤销、策略矩阵、区间/覆盖边界
│   ├── issuance.test.mjs      # 最小集合、多确认胜出、级联依赖、依赖方向、范围、操作人归因
│   ├── replay.test.mjs       # 快照往返、确定性重放、裸日志重放、重放角色守卫、序号秩序
│   └── entrypoint.test.mjs   # 包入口 index.mjs 公开导出与端到端/快照恢复冒烟
├── examples/
│   └── roundtrip-demo.mjs    # 两个分支的可运行合成演示，打印签发集合与归因
└── README.md
```

---

## 3. 运行方法

```bash
# 运行全部测试（题面指定命令；shell 展开 tests/*.test.mjs）
node --test tests/*.test.mjs

# 或
npm test

# 运行题面核心交错场景的离线演示（两个分支 + 归因报告）
node examples/roundtrip-demo.mjs
```

不需要 `npm install`（没有任何依赖）。测试与演示均为本地合成输入，不发起任何网络请求。

---

## 4. 快速上手

```js
import { createSignoffEngine } from './index.mjs';
// 或：import { createSignoffEngine } from './src/signoff.mjs';

const SELF  = { id: 'P-001', name: '林自清', role: 'self' };   // 本人
const AGENT = { id: 'A-007', name: '王代办', role: 'agent' };  // 代办人

const engine = createSignoffEngine({
  fields: [
    { id: 'basis',  label: '申报基数', value: '1000', version: 1 },
    { id: 'amount', label: '应缴金额', value: '100',  version: 1 },
  ],
  dependencies: { amount: ['basis'] }, // amount 的值依赖上游 basis
});

// 1) 本人复核：实际看过 amount 的摘要；确认快照 amount@v1 + 依赖 basis@v1
const { confirmation: c1 } = engine.recordReview({
  actor: SELF,
  confirmationId: 'C1',
  viewed: [{ fieldId: 'amount', summary: '应缴金额 100 元，与基数 1000 核对一致' }],
});

// 2) 代办人改写上游 basis（提交式，版本 v1 -> v2）
engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '2000' });

// 3) 其间本人对中间状态做了一次“具有外部效力”的复核 C2（如已提交外部受理）
engine.recordReview({
  actor: SELF, confirmationId: 'C2', external: true,
  externalRef: 'EXT-CONF-20261208-001',
  viewed: [{ fieldId: 'basis', summary: '申报基数 2000 元' }],
});

// 4) 上游改回原值（产生新版本 v3，值与 v1 相同）
engine.applyAgentFill({ actor: AGENT, fieldId: 'basis', value: '1000' });

// 5) 签发：得到最小复核集合与归因
const decision = engine.issue({ actor: SELF, fields: ['amount'] });
decision.minimalRereviewFields;            // ['amount']
decision.required[0].rootCause;
// { confirmationId: 'C2', person: { id: 'P-001', name: '林自清', role: 'self' },
//   eventId: 'E3', eventSeq: 3, externalRef: 'EXT-CONF-20261208-001',
//   viaFieldId: 'basis', ... }
```

草稿分支只需把第 2、4 步换成 `recordDraftEdit` + `undoDraft`：草稿不推进权威版本，
第 5 步的 `minimalRereviewFields` 为 `[]`，`amount` 沿用工单 `C1`（`basis: 'exact-version'`）。

---

## 5. 公开 API

### 5.1 引擎构造与重放

```ts
new SignoffEngine(options)
createSignoffEngine(options)            // 等价工厂

options = {
  fields: Array<FieldDef> | Record<id, FieldDef | value>,
  // FieldDef: { id: string, label?: string, value?: JSON-serializable, version?: positive int, at?: string }
  dependencies?: Record<fieldId, string[]>,  // 直接上游 id 列表（DAG，不允许未知引用/环）
  policy?: { allowValueRestore?: boolean },    // 默认 false：严格版本绑定
  clock?: () => string,                        // 事件缺省 at 的时钟；重放时使用日志内 at
  operator?: Actor,                            // 所有命令的缺省操作人（命令显式传 actor 时覆盖；角色守卫仍生效）
}

replaySignoff(events, options) -> SignoffEngine
restoreSnapshot(snapshot) -> SignoffEngine      // snapshot = engine.snapshot()
evaluateEventLog(events, { fields?, fieldDefs?, dependencies?, policy?, scope?, at? }) -> IssuanceDecision
// fields/fieldDefs/dependencies/policy 用于重建引擎；scope 为签发评估的字段范围（对应 evaluate 的 fields）
```

`snapshot()` 返回纯 JSON：`{ format: 'replayable-signoff/1', snapshotVersion, exportedAt,
fieldDefs, dependencies, policy, events }`。快照恢复按事件日志逐条归约，字段历史、确认、
签发记录与判定结论均可复现（测试 `tests/replay.test.mjs` 断言快照往返后事件日志与决策一致）。

### 5.2 事件命令（均返回归一化事件；`recordReview` 返回 `{ event, confirmation }`）

| 方法 | 事件类型 | 允许角色 | 语义 |
| --- | --- | --- | --- |
| `applySelfEdit({ actor, fieldId, value, at?, id? })` | `self.edit` | `self` | 本人操作，字段版本 +1，追加修订 |
| `applyAgentFill({ actor, fieldId, value, at?, id? })` | `agent.fill` | `agent` | 代办人代填，字段版本 +1，追加修订 |
| `recordDraftEdit({ actor, fieldId, value, ... })` | `draft.edit` | `self/agent` | 写草稿工作区，**不推进权威版本** |
| `undoDraft({ actor, fieldId, ... })` | `draft.undo` | `self/agent` | 丢弃当前草稿（纯草稿撤销） |
| `recordReview({ actor, viewed, external?, externalRef?, confirmationId?, ... })`（别名 `confirmReview`） | `review.confirm` | `self` | 本人复核签认，生成确认快照 |
| `issue({ actor, fields?, at?, id? })` | `issuance` | `self` | 评估并把签发决策追加为事件，返回决策 |
| `ingest(rawEvent)` | 任意 | 按类型校验 | 直接摄入事件（重放/高级用法） |

`viewed` 条目：`{ fieldId: string, summary: string, digest?: string }`。
`external: true` 表示该确认具有外部效力（例如已提交外部受理系统并持有 `externalRef` 回执）；
模块本身**不发起任何外部提交**，只记录与判定这一事实。

### 5.3 查询与评估

- `engine.getField(id)`：`{ id, label, version, value, digest, draft, history[] }`（深拷贝）。
- `engine.getConfirmation(id)` / `engine.listConfirmations()`：确认快照（含 `bindings`、`viewChecks`、`coverageFieldIds`）。
- `engine.getEvents()` / `engine.getIssuanceRecords()`：事件日志 / 签发记录副本。
- `engine.evaluate({ fields?, policy?, at? })`：只计算签发决策，不追加事件。
- `engine.explainField(fieldId, { fields? 忽略, policy? })`：返回该字段的 `entry` 与全部候选确认的逐项判定。
- `engine.sequence`：当前日志最大序号。
- 纯函数：`computeIssuance(state, options)`、`judgeConfirmation(confirmation, targetFieldId, state, policy)`、
  `contentDigest(value)`、`canonicalStringify(value)`、`buildDependencyGraph(deps, ids)`、`dependencyClosure(graph, id)`。

### 5.4 签发决策结构（摘要）

```ts
IssuanceDecision = {
  format: 'issuance-decision/1',
  seq, at, policy, scope: string[],
  minimalRereviewFields: string[],        // 题面要求的最小复核集合
  required: Array<{
    fieldId, label, status: 'needs-self-review',
    reasonCodes: string[],                // 见原因码表
    reasons: Array<{ confirmationId, reason, message, causes[], driftTriggers[], nodeChecks[] }>,
    causes: Cause[],                       // 扁平化去重的归因
    rootCause: Cause | null,               // 第一个外部效力确认归因（题面入口）
    driftTriggers: DriftTrigger[],         // 造成版本漂移的改写事件及操作人
    candidateConfirmations: [...],
    noConfirmation: boolean,
    primaryJudgment: Judgment | null,
  }>,
  reused: Array<{ fieldId, reusedConfirmationId, confirmer, basis, judgment, allCandidates }>,
  covered: Array<{ fieldId, confirmationId, basis }>,
  warnings: Array<{ code: 'ACTIVE_DRAFT', fieldId, message, draftEventId }>,
  summary: { scopeCount, requiredCount, coveredCount, warningCount },
}

Cause = {
  kind: 'external-confirmation',
  confirmationId, eventId, eventSeq, at,
  person: { id, name, role },              // 是哪个人（该外部确认的复核人，即本人）
  external: true, externalRef,
  viaFieldId,                              // 命中的漂移上游字段
  coveredFieldIds, viewedFieldIds,
}
```

### 5.5 判定原因码与复用依据

| `reason`（不可复用） | 含义 |
| --- | --- |
| `view-summary-mismatch` | 复核时提交的看过摘要 `digest` 与当时字段内容摘要不一致，看过证据不自洽 |
| `intervening-external-confirmation` | 绑定的上游经历「改写→改回」，区间内存在覆盖该字段的外部效力确认；旧确认被外部签认血缘穿过，**不可复用并归因** |
| `dependency-content-changed` | 绑定节点当前值摘要与确认时不同（实质内容变化且未恢复） |
| `version-drift` | 版本号已推进但值相同（严格策略下仍需重新复核） |

| `basis`（可复用） | 含义 |
| --- | --- |
| `exact-version` | 覆盖闭包内所有节点当前权威版本与绑定版本完全一致（纯草稿撤销天然命中） |
| `value-restored-clean-lineage` | 仅当 `policy.allowValueRestore: true`：值摘要已恢复且区间内无外部效力确认 |

策略矩阵（`tests/roundtrip.test.mjs` 固化）：

| 交错情形 | 默认 `allowValueRestore:false` | `allowValueRestore:true` |
| --- | --- | --- |
| 版本一致（含草稿撤销） | 沿用 `exact-version` | 沿用 `exact-version` |
| 提交式往返、区间无外部确认 | 需复核 `version-drift` | 沿用 `value-restored-clean-lineage` |
| 往返区间有外部效力确认 | **需复核 `intervening-external-confirmation` + 归因 C2/人** | **同样否决（污染否决优先）+ 归因** |
| 现值实质改变 | 需复核 `dependency-content-changed` | 需复核 `dependency-content-changed` |

### 5.6 错误码（`SignoffError.code`）

`INVALID_FIELD_DEF`、`INVALID_ACTOR`、`INVALID_ACTOR_ROLE`、`UNKNOWN_FIELD`、`INVALID_DEPENDENCIES`、
`DEPENDENCY_CYCLE`、`FORBIDDEN_ROLE`、`EMPTY_VIEWED`、`INVALID_VIEWED_ITEM`、`DUPLICATE_VIEWED_FIELD`、
`DUPLICATE_CONFIRMATION`、`UNKNOWN_CONFIRMATION`、`INVALID_EVENT`、`UNKNOWN_EVENT_TYPE`、
`DUPLICATE_SEQ`、`DUPLICATE_EVENT_ID`、`EVENT_ORDER`、`INVALID_EVENT_LOG`、`INVALID_SNAPSHOT`。

---

## 6. 关键语义的精确定义

1. **版本身份**：字段权威版本只由 `self.edit` / `agent.fill` 推进；初始字段定义的 `version`
   作为 bootstrap 修订（seq=0）。`draft.edit` / `draft.undo` 不改变权威版本，因此草稿往返后
   旧确认的版本绑定仍然精确成立——这就是「纯草稿撤销允许沿用」的机制。
2. **覆盖闭包**：确认对「直接看过的字段」作背书；依赖值仅以快照形式随附，用于判定依赖漂移。
   依赖方向为「下游 → 上游」：复核下游 F 会快照其上游；**复核上游不会替下游背书**，
   所以最小集合不沿依赖方向做任何扩张或合并。
3. **「其间」区间**：对每个版本漂移的绑定节点，沿 `history` 找到绑定修订之后的第一次改写
   `depart` 与第一个值摘要回到绑定值的修订 `restore`；外部确认的 `eventSeq` 严格位于
   `(departSeq, restoreSeq)` 且其覆盖集合包含该节点，才构成污染归因。区间外、未覆盖该字段的
   外部确认不触发该规则（均有反例测试）。
4. **最小集合算法**：对签发范围内每个字段，取所有「直接看过该字段」的确认，按序号从新到旧
   找第一个判定可复用的；找不到则该字段进入 `minimalRereviewFields`，并聚合全部候选判定、
   污染归因与漂移触发者。集合是逐字段覆盖判定的结果，只包含确实没有有效确认的字段。
5. **归因可读性**：`rootCause` 直接给出「哪个人（`person.name/id`，即外部复核的本人）、
   哪次确认（`confirmationId`/`eventId`/`eventSeq`）、外部凭证号、命中的依赖字段」；
   `driftTriggers` 另外记录是哪个操作人（本人或代办）的哪次改写推动了版本。

---

## 7. 验证范围与实测证据

测试全部使用 `tests/helpers.mjs` 中的虚构合成数据（人物「林自清 P-SELF-01 / 沈知微 P-SELF-03」、
代办「王代办 A-AGENT-02」；字段 `basis/rate/amount/tax` 及依赖 `amount→basis`、`tax→amount,rate`）。

**实测命令**（工作区根目录，Node v24.15.0）：

```
$ node --test tests/*.test.mjs
ℹ tests 35
ℹ pass 35
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms  ~103
```

35 个测试按文件分布与覆盖点：

- `tests/core.test.mjs`（10）：初始版本/摘要装载；传递依赖闭包顺序；复核覆盖范围=看过字段+依赖快照；
  三类事件角色强制（代办不能复核、角色错配）；未知字段/空 viewed/重复 viewed 拒绝；
  依赖未知引用与环检测；提交式改写版本与修订历史；摘要稳定性与类型敏感；
  看过摘要 digest 不符判 `view-summary-mismatch`；重复事件 id/确认编号拒绝。
- `tests/roundtrip.test.mjs`（9）：**题面主场景 A**（外部 C2 穿过 `basis v1→v2→v3(同值)` 区间，
  C1 判 `intervening-external-confirmation`、不可复用，`minimalRereviewFields=['amount']`，
  `rootCause` 断言为「林自清 / C2 / E3 / EXT-CONF-20261208-001 / viaFieldId=basis」，区间序号
  `(2,4)` 内含 seq=3 的 C2）；全字段范围下四字段集合与各自归因；**主场景 B** 纯草稿撤销后
  版本仍为 1、历史仅 bootstrap、C1 `exact-version` 沿用、签发集合为空；存活草稿告警；
  策略矩阵 4 种情形；实质变化未改回；无关外部确认不归因；区间外外部确认不归因。
- `tests/issuance.test.mjs`（7）：从未看过的字段以 `noConfirmation` 入集；新确认 C2 胜出、
  旧 C1 保留失效判定可审计；`tax` 经 `amount→basis` 级联漂移的闭包归因；
  复核上游不替下游背书（最小集合不扩张）；显式范围与未知范围报错；
  本人操作与代办代填交错时漂移触发者记录真实操作人；汇总计数守恒。
- `tests/replay.test.mjs`（7）：快照→恢复后字段/确认/事件/决策深度一致；两次独立重放确定性对齐；
  裸事件日志按序 ingest 与缺省 seq 编号（`C2`）；重放时伪造的 agent 复核仍被角色守卫拒绝；
  坏快照格式拒绝；含 `issuance` 事件的完整生命周期重放与再次签发序号递增；
  重复 seq / 乱序 seq 拒绝。
- `tests/entrypoint.test.mjs`（2）：`index.mjs` 桶入口 15 个关键导出齐全；经桶入口完成
  「复核→快照→恢复→评估」端到端流程与 `evaluateEventLog` 全范围语义；桶入口错误码可用。

演示脚本实测输出（`node examples/roundtrip-demo.mjs`，摘录）：

```
===== 分支 A：往返区间内存在具有外部效力的确认（旧确认不可复用） =====
签发范围: amount
仍需本人复核的最小字段集合: amount
  [需复核] amount（应缴金额）原因码: intervening-external-confirmation
      归因 -> 人: 林自清(P-001)；确认: C2（事件 E3 / seq 3）
             外部凭证: EXT-CONF-20261208-001；命中漂移字段: basis
      漂移触发: 字段 basis 1->2 由 王代办(A-007) 在事件 E2 改写
可重放快照事件数: 5

===== 分支 B：纯草稿改写后撤销（旧确认允许沿用） =====
签发范围: amount
仍需本人复核的最小字段集合: （空：全部可沿用）
  [可沿用] amount <- 确认 C1（依据 exact-version，确认人 林自清）
basis 当前版本（应仍为 1）: 1
```

除自动化断言外，`examples/roundtrip-demo.mjs` 以可读报告形式实际运行了两个分支（输出见上）；
包入口 `index.mjs` 的公开导出与快照恢复由 `tests/entrypoint.test.mjs` 固化覆盖。

### 验证边界与已知限制

- 模块只实现题面规定的**防御性判定与记账/归因**（角色校验、图校验、摘要一致性、版本/血缘判定、
  序号与重复校验）；不包含、也不会生成或执行任何攻击、绕过或利用载荷。
- `external` / `externalRef` 是调用方提供的外部效力事实标记；模块不连接任何外部受理系统，
  也不做真实电子签认提交。
- 依赖图用于范围快照与失效传播；字段的派生计算（如金额=基数×费率）由外部写入值，模块不内置
  公式引擎，以保证判定只依赖可重放的版本事实。
- 时间戳默认取运行时钟；可通过 `clock` 注入或在事件上显式传 `at`，测试与演示均使用固定/显式时间。

---

## 8. 设计与安全说明

- **可重放性**：引擎是事件溯源的薄门面；`applyEvent` 为纯状态转移，不读时钟、不做 IO。
  同一份事件日志 + 同一份字段/依赖定义，在任意时刻重放得到相同状态与决策（测试已断言）。
- **最小权限式角色分离**：三类事件在归约层强制角色，绕过门面直接 `ingest` 伪造角色事件同样会被拒。
- **防御性输入校验**：未知字段/依赖、依赖环、空复核、重复条目、重复编号、乱序/重复序号、
  快照格式均抛出带 `code` 的 `SignoffError`，不会静默产生错误签认结论。
- **隐私与离线**：代码中无 `fetch`/`http`/子进程调用，无第三方依赖，无凭据读取；
  测试数据全部为合成虚构数据。
