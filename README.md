# 迁移身份目录绑定决策库

把旧账号绑定到新签名主体的离线决策库。每条双边签认记录只覆盖某一个迁移批次并带
明确失效时间；一个主体在同一批次中至多接手一个账号；少数账号可显式声明弃用。

库对每个批次计算：在**所有**完整覆盖方案（左完美匹配）中都成立的账号—主体对应
（强制绑定），只自动启用这些对应；当批次存在多套合法方案时，额外给出两套同样合法
的对应。单条签认过期时只重新解释它所属的批次，并指出因此失去保障的绑定。

全程只处理调用方提供的合成数据，不访问网络、不读取任何凭据、不安装依赖。

## 运行环境与方法

- Node.js 24.15.0（`engines` 字段已声明），无第三方依赖，纯 ESM。
- 单元测试：

  ```sh
  node --test tests/*.test.mjs
  ```

- 随机压力对照（独立脚本，不属于 `*.test.mjs` 套件；可用
  `STRESS_SEED` / `STRESS_ITERATIONS` 环境变量调整）：

  ```sh
  node tests/stress.mjs
  ```

## 数据模型

`createStore({ accounts, subjects, records })` 构建不可变输入库：

- `accounts: [{ id, deprecated? }]` — 旧账号；`deprecated: true` 表示明示弃用，
  弃用账号不参与任何批次的左侧义务，其签认记录被忽略。
- `subjects: [{ id }]` — 新签名主体。
- `records: [{ id, accountId, subjectId, batch, expiresAt }]` — 已验证的双边签认：
  - 每条记录只属于一个 `batch`；
  - `expiresAt` 为非负安全整数时间戳，记录在 `now < expiresAt` 时有效，
    `now === expiresAt` 即失效；
  - 同一批次内多条记录可支撑同一条账号—主体边，只要还有一条有效，边就存在；
  - 引用未知账号/主体、重复 id、非法时间戳会在构建时抛错。

每个批次被建模为二分图：左侧是非弃用账号，右侧是全部主体，有效记录是边。

## 公开 API

入口：`import { ... } from './src/index.mjs'`

### 输入与视图

- `createStore(input)` — 校验并构建输入库。
- `isRecordActive(record, now)` — 失效时间边界判断（严格小于才有效）。
- `listBatches(store)` — 按记录首次出现顺序列出全部批次。
- `batchMembers(store, batch)` — 曾参与某批次的全部账号（含弃用账号）。
- `buildBatchView(store, batch, now, members?)` — 构建某时刻的批次二分图视图。
  左侧成员固定为该批次曾涉及的非弃用账号；账号最后一条边过期后仍保留在视图中，
  只是候选列表为空，从而显式表现为"无法绑定"而非静默消失。

### 决策

- `decideBatch(store, batch, now)` — 单批次决策，返回：

  | 字段 | 含义 |
  | --- | --- |
  | `status` | `unique`（唯一覆盖方案）/ `ambiguous`（多套方案）/ `infeasible`（无完整覆盖）/ `empty`（无未弃用账号参与） |
  | `leftAccounts` | 该批次承担绑定义务的账号 |
  | `autoEnabled` | 强制绑定 `{ accountId, subjectId, recordIds }`，即所有覆盖方案的交集，是唯一自动启用的对应 |
  | `unboundAccounts` | `infeasible` 时无法覆盖的账号 |
  | `alternatives` | `ambiguous` 时的两套合法方案 `{ schemeA, schemeB }`，其余状态为 `null` |
  | `edges` | 每账号当前有效候选主体，便于审计 |

- `evaluateAll(store, now)` — 按批次顺序给出全部决策。
- `evaluateExpiry(store, recordId, now)` — 模拟单条签认过期，**只重新解释所属批次**：

  | 字段 | 含义 |
  | --- | --- |
  | `batch` / `recordId` | 受影响批次与记录 |
  | `alreadyInactive` | 该记录在 `now` 是否已失效（失效则解释结果不变） |
  | `edgeRemoved` | 过期是否真正移除了一条图边（有其他记录支撑时为 `false`） |
  | `before` / `after` | 过期前后的批次决策 |
  | `guaranteesLost` | 过期前是强制绑定、过期后不再是强制绑定的对应（含原支撑记录 id） |
  | `otherBatches` | 其余批次的当前决策，用于证明它们未被重算影响 |

### 匹配原语（也已导出，便于独立复用）

- `maximumMatching(view)` — Kuhn 增广路求最大基数匹配（确定性顺序）。
- `matchingDecomposition(view, matching)` — Dulmage–Mendelsohn 风格分解：
  残差图中匹配边定向为 R→L、非匹配边定向为 L→R；匹配边可被替换当且仅当
  其两端处于同一强连通分量（交替环），或其左端点可沿残差边到达空闲主体
  （以空闲主体为起点的反向 BFS 标记，交替路）。
- `alternativeMatching(view, matching, decomposition)` — 沿交替环或交替路翻转，
  构造另一套不同的左完美匹配。
- `stronglyConnectedComponents(nodes, adj)` — 迭代式 Tarjan SCC。
- `edgeKey(accountId, subjectId)` — 边键工具。

## 核心判定依据

1. **强制绑定 = 所有左完美匹配的交集**。残差图上，一条匹配边出现在每个完美匹配中，
   当且仅当它不在任何交替环上、也不在通向空闲主体的交替路上；两者分别由 SCC 与
   反向可达 BFS 判定。只有强制绑定进入 `autoEnabled`。
2. **两套合法方案**：歧义批次中，沿交替环/路翻转匹配边，保证两套方案都覆盖全部账号、
   主体不重复且只使用真实有效边。
3. **过期作用域**：记录与批次一一归属，删一条记录只改变该批次的图；批次成员固定，
   因此"最后一条边消失"会显式产生不可绑定账号。`guaranteesLost` 为过期前后强制集合
   的差集。

## 验证范围

全部使用本地合成数据，离线运行：

- `tests/matching.test.mjs`
  - Tarjan SCC 在已知图上的正确性；
  - 300 个随机二分图上，库判定的强制边集合、最大匹配、备选方案与独立回溯暴力枚举
    完全一致（含不可行图、含孤立空闲主体的图、含交替路与交替环的图）；
  - 空闲主体不会凭空制造歧义；确定性匹配顺序可复现。
- `tests/store.test.mjs`
  - 输入校验（空 id、重复 id、未知引用、非法时间戳）；
  - 失效边界 `now === expiresAt` 即失效；
  - 弃用账号排除、过期记录剔除、多记录支撑同一边的合并与单条过期行为。
- `tests/decider.test.mjs`
  - 正常场景：唯一批、2×2 交替环歧义批、"强制边 + 环"混合批；
  - 边界：不可行批（含无法覆盖账号）、仅弃用账号的空批、失效时间边界；
  - 交错：单条记录过期使歧义批变唯一且无保障损失、使唯一批变不可行并准确报告
    `guaranteesLost`、冗余记录过期不删边、过期只影响所属批次而其余批次结果不变、
    已失效记录重复过期幂等。
- `tests/stress.mjs`
  - 400 轮随机合成目录（默认种子，共 737 个批次决策、3508 次过期重解释）：
    逐批用暴力枚举核对强制集合与状态、核对两套方案的合法性与差异性、核对过期后
    决策与等价精简输入的直接决策一致、核对兄弟批次字节级不变、核对
    `guaranteesLost` 恰为强制集合差集。

## 范围之外

- 不判断签认记录本身的真伪或签名有效性——输入假定为"已经验证过的双边签认记录"。
- 不做真实账户、设备或外部系统交互；不包含任何攻击、利用或绕过逻辑。
