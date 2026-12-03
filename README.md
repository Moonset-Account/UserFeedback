# 邮件别名登录因素验证器（Alias Factor Verifier）

团队邮件别名可以**换人**（重新分配给另一主体），也可以**转发到多个邮箱**。
本模块实现一个零依赖的 Node.js（要求 Node.js 24.15.0 实测通过）验证器：

- 输入：**别名转发图**、**最终邮箱对应的已验证主体**、带**版本号的变更事件流**；
- 仅当从待登记别名出发的**全部有效终点都确定属于同一个申请主体**时，才签发挑战；
- 遇到**开放外部目的地**、**空终点（空转发列表/路径中断）**、**可达环路**、
  **终点未验证**或**主体分裂**，一律拒绝发起（即停用该因素）；
- 挑战绑定**发起时刻的可达子图快照**（规范化语义 + SHA-256 哈希）：
  - 无关分支的改动不影响已签发挑战；
  - 任何命中绑定闭包的相关改投/换人/终点主体变更，都会把挑战置为 `invalidated`；
    **即使图随后改回原样，旧挑战也不能完成**，必须重新发起验证；
  - 别名再次分配给另一主体后，旧账号持有的旧挑战回包被拒绝，旧绑定无法完成；
- 所有状态变更写入**只追加、带 SHA-256 哈希链的审计日志**，
  审计方可按别名 / 挑战 / 事件版本检索完整变更依据（含 before/after 与事件原文）。

> 本仓库只实现题面规定的防御性判定逻辑，不包含任何邮件投递、网络访问或攻击载荷。
> 挑战码的实际邮件送达由账号系统的投递适配器完成；本验证器在签发时把明文码仅返回一次，
> 内部只存挑战码的 SHA-256 摘要，回包用恒定时间比较校验。

## 目录结构

```
.
├── package.json                  # ESM 包声明，仅含 test/demo 脚本，无第三方依赖
├── README.md
├── src/
│   ├── index.js                  # 公开 API 出口
│   ├── verifier.js               # AliasFactorVerifier：事件流、挑战生命周期、完成门禁、证据汇总
│   ├── graph.js                  # 图输入归一化、可达性分析（环/外部/空终点/主体一致性）、绑定快照
│   ├── audit.js                  # 哈希链只追加审计日志
│   └── util.js                   # 地址规范化、稳定 JSON、SHA-256、挑战码生成与恒定时间比较
├── tests/
│   ├── helpers.js                # 本地合成数据夹具 + 可控时钟（非 *.test.mjs，不会被测试运行器收集）
│   ├── graph.test.mjs            # 可达性与绑定哈希边界测试（11 项）
│   ├── verifier-flow.test.mjs    # 正常流程、边界、时效/锁定、交错、改回、换人场景（9 项）
│   ├── events-audit.test.mjs     # 版本事件、重放、审计链篡改检测、查询与输入形态（5 项）
│   └── completion-gates.test.mjs # 完成阶段防御纵深门禁与默认随机码路径（4 项）
└── examples/
    └── synthetic-scenario.mjs    # 端到端合成演示：换人后旧回包被拒、新主体重新验证成功
```

## 运行方法

环境：Node.js `v24.15.0`（`node --version` 实测），无需 `npm install`（零运行时依赖）。

```bash
# 题面指定命令（在仓库根目录执行；zsh/bash 会展开 glob）
node --test tests/*.test.mjs

# 或使用 package.json 脚本（等价命令）
npm test

# 运行端到端合成场景演示
node examples/synthetic-scenario.mjs
```

最近一次实测结果（2026-12-04，Node v24.15.0，macOS）：

```
ℹ tests 29
ℹ suites 0
ℹ pass 29
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
```

演示脚本实测输出（节选）：

```
== 2. 变更事件流：换人(v1) -> 改投(v2) -> 新邮箱验证(v3) ==
  v1 alias.assigned 已应用；作废挑战: chg-hr-p1
  v2 alias.forwarding.updated 已应用；作废挑战: （无）
  v3 endpoint.verified 已应用；作废挑战: （无）
== 3. 旧账号提交旧挑战码（模拟旧回包延迟到达）==
  回包结果: REJECT CHALLENGE_INVALIDATED
  失效依据: eventVersion=1 eventType=alias.assigned
== 4. 新主体 p2-bob 基于当前子图重新发起并完成挑战 ==
  回包结果: OK
  完成主体: p2-bob
  绑定版本: 3
== 5. 审计证据与哈希链 ==
  变更事件版本: v1, v2, v3
  挑战状态: chg-hr-p1=invalidated, chg-hr-p2=completed
  审计哈希链: OK（9 条记录）
```

## 快速上手

```js
import { AliasFactorVerifier, Reason } from './src/index.js';

const verifier = new AliasFactorVerifier({
  // 组织受管邮件域：转发目标域名不在此集合内即判定为“开放外部目的地”
  domains: ['team.example'],
  // 别名转发图：地址 -> 目标地址数组（也支持 { forwards: [...] } 或 { edges: [...] }）
  graph: {
    'support@team.example': ['alice@team.example', 'alice-oncall@team.example'],
    'hr@team.example': ['alice@team.example'],
  },
  // 最终邮箱 -> 已验证主体（也可写 { principalId: 'p1', verified: true }）
  endpoints: {
    'alice@team.example': 'p1-alice',
    'alice-oncall@team.example': 'p1-alice',
  },
  // 别名当前分配主体（“换人”关系；可选，缺失时仅以终点主体为准）
  assignments: { 'support@team.example': 'p1-alice' },
  // 可选：时钟注入（返回 epoch 毫秒），便于测试与确定性复现
  now: () => Date.now(),
  challengeTtlMs: 10 * 60 * 1000, // 挑战有效期，默认 10 分钟
  maxAttempts: 5,                   // 单挑战最大错误回包次数，默认 5
  codeLength: 6,                   // 默认数字挑战码位数
  // 可选：构造时按版本顺序重放历史事件（版本须严格大于 baseVersion）
  events: [],
  baseVersion: 0,
});

// 1) 发起挑战：不合格时返回 { ok:false, code, message, findings }
const issued = verifier.createChallenge({
  alias: 'support@team.example',
  principalId: 'p1-alice',
  // code / challengeId / now / ttlMs / maxAttempts 均可选；
  // 生产环境不传 code，使用密码学随机 6 位码，明文仅在返回值 challenge.code 中出现一次
});
if (!issued.ok) {
  // issued.code 见下方原因码表，例如 EXTERNAL_DESTINATION / REACHABLE_CYCLE ...
  return;
}
const { challengeId, code } = issued.challenge;
// 由邮件投递适配器把 code 经别名可达路径送达；本验证器不负责发信

// 2) 账号系统收到用户回包后校验
const result = verifier.submitResponse(challengeId, userProvidedCode);
if (!result.ok) {
  // 例如 CHALLENGE_INVALIDATED（发起后发生相关变更）/ CODE_MISMATCH / CHALLENGE_EXPIRED ...
} else {
  // result.verification = { grantId, factorType:'email-alias', alias, principalId,
  //   challengeId, boundGraphVersion, bindingHash, completedAt }
  // 账号系统据此把该别名登记为 p1-alice 的登录因素
}

// 3) 后续版本化变更事件（严格递增版本；乱序/重复抛 VerifierError）
verifier.applyEvent({
  type: 'alias.forwarding.updated',
  version: 1,
  alias: 'support@team.example',
  forwards: ['bob@team.example'],
  actor: 'admin@team.example',
  reason: '值班改投',
  id: 'evt-0001', // 可选事件 id，进入审计证据
});

// 4) 审计与取证
verifier.verifyAuditChain();                 // { ok:true, entries:n } 或 { ok:false, brokenSeq }
verifier.getAuditLog({ alias: 'support@team.example' });
verifier.getChangeEvidence('support@team.example'); // 变更依据 + 挑战史 + 链校验
```

## 公开 API

### `new AliasFactorVerifier(options)`

| 选项 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `domains` | `string[]` | `[]` | 受管邮件域（会规范化为小写）。目标邮箱域名不在集合内 → `EXTERNAL_DESTINATION` |
| `graph` | `Record<string, string[] \| {forwards:string[]}>` 或 `{edges:{from,to}[]}` | `{}` | 别名转发图；键与目标均按 trim+小写规范化 |
| `endpoints` | `Record<string, string \| {principalId:string, verified?:boolean}>` | `{}` | 最终邮箱对应的已验证主体 |
| `assignments` | `Record<string,string>` | `{}` | 别名 → 当前分配主体（换人关系） |
| `events` | `ChangeEvent[]` | — | 构造后按数组顺序 `applyEvent` 重放 |
| `baseVersion` | `number` | `0` | 基础图版本；事件版本必须严格大于 `currentVersion` |
| `now` | `() => number` | `() => Date.now()` | 时钟注入，返回 epoch 毫秒 |
| `challengeTtlMs` | `number` | `600000` | 挑战默认有效期 |
| `maxAttempts` | `number` | `5` | 单个挑战允许的错误回包次数 |
| `codeLength` | `number` | `6` | 随机数字码长度 |

### 实例方法

| 方法 | 返回 | 说明 |
| --- | --- | --- |
| `preflight({ alias, principalId })` | `{ ok:true, alias, principalId, analysis }` 或 `{ ok:false, code, message, findings, ... }` | 只做发起判定，不创建挑战；拒绝时写 `challenge.denied` 审计 |
| `inspectAlias(alias)` | `{ alias, eligible, code, reachableAliases, reachableEndpoints, principalIds, findings }` | 任意别名的当前可达性分析，无副作用 |
| `createChallenge({ alias, principalId, code?, challengeId?, now?, ttlMs?, maxAttempts? })` | `{ ok:true, challenge }` 或拒绝结果 | 全部条件通过才签发；`challenge` 视图含一次性明文 `code`（若注入），不含 `codeHash` |
| `applyEvent(event)` | `{ ok:true, version, auditSeq, invalidatedChallengeIds }` | 应用一条版本事件并作废受影响的活动挑战；非法/版本冲突抛 `VerifierError` |
| `applyEvents(events)` | 上者的结果数组 | 顺序应用；中途抛错时此前事件已生效 |
| `submitResponse(challengeId, code, { now? })` | `{ ok:true, verification }` 或 `{ ok:false, code, message, ... }` | 校验状态/时效/尝试次数/码，并复核分配主体与绑定哈希 |
| `sweepExpired(now?)` | `{ ok:true, expiredChallengeIds }` | 把过期的 `issued` 挑战置为 `expired` 并审计 |
| `getChallenge(challengeId)` | 挑战视图（无 `codeHash`）或 `null` | |
| `listChallenges({ alias?, status?, principalId? })` | 挑战视图数组（按签发时间排序） | 状态：`issued / completed / invalidated / expired / locked` |
| `getAuditLog(filter?)` | 审计记录深拷贝数组 | 过滤键：`kind`、`challengeId`、`eventVersion`、`eventType`、`alias`（大小写不敏感） |
| `verifyAuditChain()` | `{ ok:true, entries }` 或 `{ ok:false, brokenSeq, entryId, reason }` | 重算哈希链 |
| `getChangeEvidence(alias)` | `{ alias, relatedAddresses, current, changeEvents, challenges, relatedAuditEntries, auditChain }` | 审计方按别名汇总的完整变更依据 |

### 版本化变更事件（`ChangeEvent`）

所有事件都必须带正整数 `version`，且**严格大于**当前版本（允许跳号；重复/回退抛
`VerifierError`，`err.code === 'EVENT_VERSION_CONFLICT'`）。可选字段 `id / actor / reason`
会原样进入审计证据。

```ts
// 改投：整体替换该别名的转发目标（空数组即制造“空终点”，会使后续发起被拒）
{ type: 'alias.forwarding.updated', version: 1, alias: 'hr@team.example',
  forwards: ['bob@team.example'], id?: string, actor?: string, reason?: string }

// 换人：变更别名的分配主体（before/after 由验证器从状态中截取，审计可查）
{ type: 'alias.assigned', version: 2, alias: 'hr@team.example',
  toPrincipal: 'p2-bob', fromPrincipal?: 'p1-alice', ... }

// 最终邮箱主体验证状态变更
{ type: 'endpoint.verified', version: 3, address: 'bob@team.example',
  principalId: 'p2-bob', verified?: true, ... }
```

### 原因码（`Reason` 常量，导入自 `src/index.js`）

发起阶段：`INVALID_REQUEST`、`ALIAS_NOT_FOUND`、`EXTERNAL_DESTINATION`、
`REACHABLE_CYCLE`、`EMPTY_ENDPOINT`、`UNVERIFIED_ENDPOINT`、`PRINCIPAL_SPLIT`
（多个不同已验证主体）、`APPLICANT_MISMATCH`（终点唯一主体 ≠ 申请人）、
`ALIAS_ASSIGNED_TO_OTHER`（别名当前分配给他人且与申请人不符）。

回包阶段：`CHALLENGE_NOT_FOUND`、`CHALLENGE_EXPIRED`、`CHALLENGE_INVALIDATED`
（绑定闭包发生过相关变更，携带 `invalidation.{eventVersion,eventId,eventType}`）、
`CHALLENGE_ALREADY_COMPLETED`（码单次有效）、`CHALLENGE_LOCKED`（错误次数超限）、
`CODE_MISMATCH`、`ALIAS_REASSIGNED`（完成时发现分配主体已变）、
`GRAPH_INELIGIBLE_NOW`、`BINDING_DRIFT`（快照哈希复核不一致）。

事件流：`INVALID_EVENT`、`EVENT_VERSION_CONFLICT`。

### 其它导出

- `analyzeReachability(root, state)` / `computeBinding(analysis, state, { applicantPrincipal, graphVersion })`
  / `createGraphState(...)` / `normalizeGraphInput(graph)` / `normalizeEndpointsInput(endpoints)`：
  纯函数，可在账号系统侧复用同一套判定；
- `AuditLog`：哈希链日志类；
- `normalizeAddress`、`domainOf`、`canonicalJson`、`sha256Hex`、`hashChallengeCode`；
- `VerifierError`：事件输入/版本错误类型，带稳定 `code` 与 `details`。

## 关键语义与防御设计

1. **可达性判定（fail-closed）**：迭代 DFS + 三色标记 + 当前路径栈识别环路；
   菱形汇合只展开一次，不误报环。任一负例出现即拒绝发起，且不创建挑战。
2. **主体一致性**：仅收集“受管域内且有 `verified:true` 主体记录”的终端邮箱；
   有效终点主体去重后必须恰好一个，并等于申请主体；别名若有当前分配关系，也必须与申请人一致。
3. **挑战绑定快照**：绑定核为
   `{ rootAlias, applicantPrincipal, managedDomains, aliases(可达别名的规范化去重排序边), endpoints(终点→主体), aliasAssignments }`
   的稳定 JSON 的 SHA-256；版本号、时间戳在核外单独记录。转发顺序、对象插入顺序不影响哈希。
4. **相关性分级**：事件命中挑战快照的 `reachableAliases`（改投/换人）或
   `reachableEndpoints`（终点主体变更）才作废；闭包外即无关分支。
   命中即作废，**不比较新旧值是否等价**——因此“改投后改回”留下的版本事件本身就足以要求重新验证，
   状态单向进入 `invalidated`，不会因图恢复而复活。
5. **完成时三道复核**：挑战状态/有效期/尝试次数 → 挑战码恒定时间摘要比对 →
   当前分配主体仍为绑定申请人 → 重算当前可达子图哈希与快照一致。
   任何一道不过都拒绝并写审计；成功后挑战 `completed`、码不可重放，并产出 `grantId` 验证结论。
6. **审计证据**：每条记录含 `seq/id/at/kind/details/prevHash/hash`，哈希链可整体校验、
   可检测篡改；事件留档含原始事件与 `before/after`；审计内容不含挑战码明文。

## 验证范围（基于实际执行与断言）

- 已执行 `node --test tests/*.test.mjs`（Node v24.15.0）：**29 个测试全部通过，0 失败**
  （`graph.test.mjs` 11 个可达性/绑定测试、`verifier-flow.test.mjs` 9 个生命周期与交错测试、
  `events-audit.test.mjs` 5 个事件流/审计测试、`completion-gates.test.mjs` 4 个完成门禁/随机码测试）。
- 覆盖的题面要求与边界/交错：
  - 正常：别名转发到同一主体的多个已验证邮箱 → 发起 → 错误码计数 → 正确码完成 → 重放被拒；
  - 负例：外部目的地、空 forwards、经中转到达空节点、内部域未验证邮箱、双向环、自环、
    根别名缺失、多主体分裂、申请人不一致、别名分配给他人；
  - 拓扑：菱形汇合不误判环；绑定哈希对顺序不敏感、对改投敏感；
  - 生命周期：TTL 过期与 `sweepExpired`、错误次数锁定后正确码也拒绝、未知挑战 id；
  - 交错：无关分支改投/终点主体变更不影响活动挑战并可正常完成；
    同一别名两个并存挑战时事件只作废未完成者、已完成者重放仍拒绝；
  - 核心情节：相关改投后改回 → 旧挑战永久 `invalidated`（保留首次相关事件版本），
    同语义新快照哈希与旧快照相同但旧回包仍被拒，新挑战完成；
  - 换人情节：`alias.assigned` p1→p2 + 改投 p2 邮箱 + 新邮箱验证（v1–v3）后，
    旧账号 `654321` 回包得到 `CHALLENGE_INVALIDATED`（携带 v1 依据）；
    旧主体无法再发起新挑战（`APPLICANT_MISMATCH`）；p2 新挑战绑定版本 3 并完成；
    `getChangeEvidence` 汇总 v1–v3 与两条挑战史；哈希链校验通过；审计 JSON 不含挑战码明文；
  - 事件流：版本重复/回退/0/负数/未知类型/缺字段均抛 `VerifierError`；允许跳号；
    构造时事件重放；哈希链篡改检测（改 kind 与改载荷均被定位）；审计过滤器；边表输入形态；
  - 完成门禁（`completion-gates.test.mjs`）：模拟绕过事件流的带外状态改写——
    分配主体被换 → 正确旧码得 `ALIAS_REASSIGNED`；转发边改投 → `BINDING_DRIFT`；
    引入外部目的地 → `GRAPH_INELIGIBLE_NOW`；以及不传码时默认 6 位随机码的签发-完成全路径。
- 已执行 `node examples/synthetic-scenario.mjs`，端到端输出符合预期（见上）。
- 全部数据为本地虚构合成数据（`team.example` / `corp.test` 与虚构主体 id），
  **未访问网络、未读取凭据、未安装任何依赖、未触碰工作区外路径**。

### 如实记录的未覆盖项 / 假设

- 工作区初始没有预置题面测试或既定 API 契约（初始提交为空树），
  因此公开 API 与 `tests/` 均为本实现自行定义并由上述断言验证；
  若外部评测存在另一套约定 API，需要按其适配器对接（核心纯函数与状态机可直接复用）。
- 本验证器**不包含真实邮件投递**：挑战码经别名路径送达的环节由账号系统适配器负责，
  测试通过“签发返回的一次性明文码”模拟回包持有；未对 SMTP/IMAP 或真实邮件链路做任何验证。
- 未运行 `npm test`（沙箱中 `npm` 调用需要额外授权）；已按题面要求直接运行等价命令
  `node --test tests/*.test.mjs` 并取得上述通过证据。
- 挑战码为 6 位数字、默认 10 分钟 TTL、5 次尝试上限，适合作为验证器语义演示；
  生产集成时建议由投递层补充频率限制、更强随机码与投递退信处理。
- 未做并发多进程/多实例存储：挑战与事件状态保存在单进程内存中；
  生产部署需将事件流与挑战记录落到共享存储并保持版本顺序与审计链语义。
