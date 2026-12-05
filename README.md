# 服务身份批量裁决库（Service-Identity Batch Adjudicator）

零依赖、纯 ESM 的离线批量裁决库。研究联盟为新机构签发服务身份前，依据已认证机构
出具的、带整数份额额度与到期窗口的担保书进行逐窗裁决；处理担保到期、申请撤回
（逐笔归还剩余额度）与“最多身份数”组合选择，并输出每次身份实际占用的担保书明细。

> 本实现仅包含题面规定的防御性资格判断与本地裁决逻辑，不包含、也不生成任何利用、
> 入侵、攻击或规避载荷。所有测试均使用合成输入，完全离线运行，不接触真实账户、
> 设备或外部系统。

## 目录结构

```
src/
  index.mjs         公开入口，统一导出
  adjudicator.mjs   BatchAdjudicator 类、adjudicate 函数、AdjudicationError
  solver.mjs        整数份额分配求解器（回溯 + 不同管理域约束）
tests/
  01-normal.test.mjs           正常签发、份额/域不足、到期边界、跨窗重试
  02-eligibility.test.mjs      新机构互保、认证窗口、自担保、等级字段
  03-withdraw-combo.test.mjs   撤回逐笔归还、到期/撤回交错、批量组合定序
  04-solver-validation.test.mjs 求解器直测、输入校验、startsAt、run()
  05-lifecycle.test.mjs        身份生命周期、再入册、事件顺序、数字编号定序
  test-harness.mjs             优先使用内置 node:test，缺失时回退本地垫片
  run-all.mjs                  垫片模式下的批量运行器（旧运行时用）
  _shim/node-test.mjs          最小 node:test 兼容垫片（不依赖任何外部包）
```

## 运行环境与测试方法

题目目标运行时为 **Node.js 24.15.0**，在该环境下直接使用内置测试运行器：

```bash
node --test tests/*.test.mjs
```

本工作区沙箱内实际可用的是 Node.js v16.13.0（无内置 `node:test`，且禁止安装
依赖）。为在该环境中执行**同一份测试文件**，`tests/test-harness.mjs` 会自动探测：
存在内置 `node:test` 时使用官方运行器；否则回退到仓库内置的零依赖兼容垫片：

```bash
node tests/run-all.mjs        # 兼容运行方式（Node 16 等旧运行时）
```

或使用 package.json 脚本：

```bash
npm test            # node --test tests/*.test.mjs（Node >= 18 / 目标 24.15.0）
npm run test:compat # node tests/run-all.mjs（当前沙箱 Node 16）
```

源码仅使用 Node 16 即支持的 ESM 语法与标准库（`Map`、可选链、空值合并、生成器
等），Node 24 为语法超集，无第三方依赖。

## 输入模型

```js
import { BatchAdjudicator, adjudicate } from './src/index.mjs';

const input = {
  institutions: [
    // id：机构编号；domain：管理域；level：机构等级（整数，仅记录不参与裁决）；
    // certifiedAt：认证窗口，0 表示窗口 1 之前已认证
    { id: 'A', domain: 'dA', level: 3, certifiedAt: 0 },
    { id: 'X', domain: 'dX', level: 1, certifiedAt: 0 },
  ],
  applications: [
    // applicant：申请机构；shares：需要的整数份额；domains：需要的不同管理域数
    { id: '1', applicant: 'X', shares: 6, domains: 2 },
  ],
  letters: [
    // guarantor/beneficiary：担保方/被担保方；shares：整数份额额度；
    // startsAt：生效窗口（默认 1）；expiresAt：到期窗口（含该窗口）
    { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 5, startsAt: 1, expiresAt: 3 },
  ],
  events: [
    // 目前仅支持 withdraw；window：提交撤回的窗口
    { type: 'withdraw', window: 2, applicationId: '1' },
  ],
};
```

## 公开 API

### `new BatchAdjudicator(input)`
构造并校验输入，重复 id、未知机构引用、非正整数额度、`startsAt > expiresAt`、
未知撤回目标等都会抛出 `AdjudicationError`。

### `adjudicator.processWindow(window)`
按顺序处理一个窗口（必须从 1 开始连续调用），返回该窗口快照：

| 字段 | 含义 |
| --- | --- |
| `window` | 窗口编号 |
| `expiredLetterIds` | 窗口开始时到期下架的担保书 |
| `withdrawals` | 本窗撤回记录，含每份原担保 `returned`（`letterId/guarantor/domain/shares/restored`） |
| `letters` | 未到期担保书快照：担保方、被担保方、管理域、`availableShares`、`totalShares`、`expiresAt`、`eligible` 与不可用原因 `reason` |
| `candidateApplicationIds` | 本窗进入批量裁决的申请（每机构最多一份，编号最小者优先） |
| `issued` | 本窗签发的身份及每份担保占用明细 `allocations` |
| `rejectedApplicationIds` | 进入批次但本窗额度/域无法满足的申请（仍保持 pending，后续窗口重试） |
| `pendingApplicationIds` | 窗口结束后仍待裁决的申请 |
| `identities` | 当前全部有效身份（持续到本方撤回） |
| `institutions` | 机构快照（含 `level`、`certifiedAt`） |

### `adjudicator.run()`
自动推进到由担保到期窗口与撤回事件推导的终止窗口（至少 1 窗），返回 `getResult()`。

### `adjudicator.getResult()`
返回 `{ processedWindows, windows, identities, institutions, ledger }`。
`ledger` 按时间顺序记录每一份额动作：`hold`（签发占用）与 `return`（撤回归还，
含 `restored` 表示是否回到仍在账的担保书）。

### 函数式 API
`adjudicate(input)` 等价于 `new BatchAdjudicator(input).run()`。

### 求解器（`src/solver.mjs`）
- `allocate(letters, available, { shares, domains })`：执行确定性分配并扣减份额，
  失败返回 `null` 且不改动份额表；
- `canAllocate(...)`：仅做可行性判断；
- `canAllocateGroup(letters, available, requirements)`：在同一共享份额池上依次
  判断多份需求能否同时满足（基于副本探测，不消耗真实份额）。

## 裁决规则（题面语义的落地约定）

1. **窗口顺序固定**：每窗开始先处理到期，再处理撤回，最后批量裁决。
2. **到期边界**：`expiresAt = E` 的担保书在窗口 E 仍可用，窗口 E+1 开始时下架，
   从快照与可用份额表中移除。
3. **担保资格**（窗口 W，原因码同时写入快照 `reason`）：
   - `not_started`：W < `startsAt`；
   - `expired`：W > `expiresAt`；
   - `self_guarantee`：担保方与被担保方相同，任何窗口均无效；
   - `guarantor_not_certified_before_window`：担保方 `certifiedAt >= W`。
     本窗口刚获批的机构只能从下一窗口起担保别人，因此同窗口新机构之间互保
     不具资格，不能自行入册；
   - `exhausted`：可用份额为 0；
   - 其余为 `eligible: true, reason: null`。
4. **不同管理域**：同一担保方的多份担保书只计一个域，但份额各自独立。申请的
   `domains` 要求由回溯求解器在整数份额分配中保证满足。
5. **份额分配确定性**：按 `expiresAt` 升序、担保方编号、担保书编号排序，优先
   耗尽最早到期的担保书；所有份额均为正整数。
6. **批量最大化**：担保书按被担保方归集，机构之间的额度池相互独立。每家机构
   同一时间至多持有一个有效身份（身份持续到本方撤回），因此每窗每家机构仅编号
   最小的 pending 申请进入批次；批次对所有可行候选签发，使身份总数最大。编号
   按数值序比较（`'10'` 排在 `'9'` 之后）。
7. **撤回**：撤回已签发申请时撤销身份，并按原担保**逐笔**归还剩余份额；归还在
   本窗裁决前生效，可立即用于新申请。若对应担保书已到期下架，归还动作仍记入
   台账，但 `restored: false`，不重新上架。撤回从未签发的 pending 申请仅标记
   `withdrawn`，不产生份额动作。
8. **身份生命周期**：身份不因其担保书到期而失效，仅在本方撤回时终止。认证资格
   是粘性的：撤回终止身份，不撤销机构的已认证状态，机构后续仍可担保他人并可凭
   新申请重新入册。
9. **跨窗重试**：本窗因额度/域不足被拒的申请保持 `pending`，在后续窗口随额度
   归还或新担保生效自动重新参与裁决。

## 验证范围（本地合成数据，离线）

当前 26 个测试用例（全部通过）覆盖：

- **正常场景**：多域多担保书签发、占用明细与台账、余额扣减；
- **边界条件**：
  - 担保书在 `expiresAt` 当窗可用、次窗下架；
  - 份额不足、不同管理域不足（含同一担保方多封信只算一个域）；
  - 整数份额分配与回溯（首个域选择无法满足域数时可回退）；
  - 最早到期优先的确定性分配顺序；
  - `startsAt` 未生效信件的排队与后续自动签发；
  - 数字编号与字符串编号的定序差异；
  - 无任何信件/事件时至少运行一个窗口；
- **交错情况**：
  - 到期先于撤回：向已到期担保书归还时 `restored: false`；
  - 撤回归还在同窗裁决前生效并立即被新申请占用；
  - 身份在担保书到期后继续有效，撤回后可凭新申请再入册；
  - 同窗口新机构互保被拒、下一窗口担保资格自动生效；
  - 自担保在任何窗口均无效；
  - 多窗口事件顺序、撤回后排队申请按编号递补；
  - 被拒申请跨窗重试；
  - 多机构独立额度池的批量最大化；
- **输入校验**：未知机构/申请引用、重复 id、非正整数份额、非法窗口顺序、
  非法事件类型等均抛出 `AdjudicationError`。

## 未覆盖与已知限制

- 未在真实 Node.js 24.15.0 中执行（沙箱仅有 Node 16.13.0 且禁止联网/安装）；
  已通过同构 ESM 语法与本地垫片在 Node 16 完成实测，Node 24 下应使用
  `node --test tests/*.test.mjs` 复跑确认。
- 事件类型目前仅实现题面要求的 `withdraw`；其它类型在构造时即报错。
- 组合枚举面向题面批量规模，采用回溯/逐池可行性判断，未针对超大输入做专项
  性能优化。
