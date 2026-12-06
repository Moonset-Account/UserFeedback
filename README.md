# 值班工位敲击节奏登记服务（duty-rhythm-registry）

为值班工位的「敲击节奏」辅助认证因素提供**模板冲突判定**与**登记原子提交**。
纯 Node.js 实现，零第三方依赖，仅使用内置模块（`node:crypto`、`node:test`）。
开发与实测环境：Node.js `v24.15.0`（macOS darwin）。

> 本项目只实现题面规定的防御性冲突判定与登记一致性逻辑；全部验证使用本地合成数据，
> 不联网、不安装依赖、不接触真实账户/设备，也不包含任何攻击或绕过载荷。

## 1. 题面语义的形式化约定

### 模板（Template）

每份模板记录：

| 字段 | 含义 | 输入约束 |
| --- | --- | --- |
| `intervals` | 相邻敲击的毫秒区间序列 | 1–256 个正安全整数（ms），如 `[120, 240, 360]` |
| `rateRange` | 整体快慢倍率范围 `[lo, hi]`，**闭区间** | 两个正有理数；支持 number（按其最短十进制拼写精确转分数，如 `0.8 → 4/5`）或字符串 `"0.8"`、`"1/3"` |
| `allowRepeat` | 是否容许一次传感器重复 | 布尔值 |
| `id` / `owner` | 模板编号 / 属主（可选） | 非空字符串；`id` 缺省时服务分配 `TPL-000001` 形式编号 |

### 接受规则（一份模板对一段观测的判定）

- 观测 `O` 是一段**正整数毫秒区间**序列（合法整数观测）。
- 按一次登记约定，**整段判定只使用同一个倍率 `r`**：所有区间必须由同一个 `r` 缩放。
- 传感器重复的容错方式是**最多合并一对相邻间隔**：仅当 `allowRepeat: true` 时，
  可选择把某一对相邻区间 `O[j], O[j+1]` 替换为其和 `O[j]+O[j+1]`（只合并一对，也可以不合并）。
- 合并后的序列 `X` 与模板 `I` 等长，且存在唯一公共有理倍率
  `r = X[i] / I[i]`（对所有 `i` 精确相等），满足 `lo ≤ r ≤ hi`（端点包含）。
- 题面未定义模糊容差，因此判定为**精确有理相等**；倍率范围本身提供快慢弹性。
  所有分数运算使用 `BigInt`，不存在浮点边界误差。

### 冲突判定

两份模板 `A`、`B` 冲突，当且仅当**存在同一段合法整数观测 `O`**，使 `A` 与 `B`
各自按上述规则都能接受它。

求解器（`src/conflict.js`）对双方枚举全部合并形态（不合并 / 每个可能的合并位置），
先用长度对齐 `nA + mA = nB + mB`（`m ∈ {0,1}`，合并会让观测比模板多一个区间），
再把模板写成原始整数向量的本原形式 `I = g·p`（`g = gcd(I)`，`gcd(p)=1`）。
于是「整数合并序列是模板的统一缩放」等价于 `X = s·p`、`s` 为正整数，
倍率闭区间翻译为整数尺度域：

```
sMin = ceil(g · lo_n / lo_d)
sMax = floor(g · hi_n / hi_d)
```

每个固定合并构型最终归结为关于两个尺度 `sA, sB` 的齐次线性方程
`sA·a = sB·b`（含合并对求和、重叠合并位产生的差式、同对分裂的正性约束）。
方程导出公共比 `sA/sB = qn/qd`，所有整数解为 `sA = qn·k, sB = qd·k`，
随后求各尺度域与正性下界在 `k` 上的整数区间交；取最小可行 `k` 构造见证观测，
并**用独立的直接匹配器再次复核**两个模板都接受该见证。找不到任何可行构型即无冲突。

判定接口的返回值严格只有两个字段：

```js
{ conflict: true | false, templateIds: ['TPL-1', ...] }
```

`templateIds` 按语料顺序给出所有与候选冲突的已登记模板编号；对象与其数组均被冻结。

## 2. 公开 API

入口 `index.js`（ESM，`"type": "module"`，无依赖）：

```js
import {
  RhythmRegistry,          // 登记服务（原子提交 + 并发串行化 + 脱敏日志）
  judgeConflict,           // 判定接口：(candidateSpec, corpus) -> { conflict, templateIds }
  templatesConflict,       // 纯布尔谓词：(specA, specB) => boolean
  findConflictWitness,     // 诊断/测试用：返回共享观测见证或 null
  normalizeTemplate,       // 校验并规范化模板（速率转精确分数）
  acceptsObservation,      // 给定具体观测的接受谓词
  judgeObservation,        // 返回 { accepted, rate, mergeAt }
  rhythmDigest,            // 模板参数的 SHA-256 完整性摘要
  createJsonLineLogger,    // 把脱敏审计事件写成 JSON Lines
  TemplateValidationError,
} from './index.js';
```

### `judgeConflict(candidate, corpus)`

- `candidate`：原始模板 spec（也接受已规范化模板）。
- `corpus`：`RhythmRegistry` 实例（读取当前已提交状态），或数组，元素为
  `{ id, ...templateSpec }` 或 `{ id, tpl: NormalizedTemplate }`。
- 返回 `{ conflict, templateIds }`，**不含任何节奏细节或原因**。

```js
const judge = judgeConflict(
  { intervals: [100, 200], rateRange: [1, 1], allowRepeat: true },
  [{ id: 'TPL-000001', intervals: [37, 63, 200], rateRange: [0.8, 1.2], allowRepeat: false }],
);
// { conflict: true, templateIds: ['TPL-000001'] }
// 见证 O = [37,63,200]：候选合并首对 37+63=100 后得到 [100,200]，倍率 1。
```

### `new RhythmRegistry({ logger?, clock? })`

- `logger(event)`：可选的审计事件 sink；不传则只在内存保留审计 trail。
  可用 `createJsonLineLogger(stream)` 输出 JSON Lines（默认 `process.stdout`）。
- `clock()`：可选注入时间戳函数（测试用固定时钟）。

读取：

| 方法 | 说明 |
| --- | --- |
| `reg.judge(spec)` | 对当前已提交状态的判定接口，返回 `{ conflict, templateIds }`（同步） |
| `reg.size` / `reg.has(id)` / `reg.listIds()` | 已提交模板数量 / 存在性 / 编号列表（插入序） |
| `reg.describe(id)` / `reg.snapshot()` | 仅含脱敏元数据（编号、属主、版本、区间数、是否容许重复、摘要、时间） |
| `reg.getAuditLog()` | 脱敏审计事件副本（`seq` 单调） |

写入（均返回 Promise，临界区在单条 promise 链上串行执行）：

```js
// 单条新增
const r = await reg.register({
  id: 'DUTY-001',            // 可选；缺省分配 TPL-000001
  owner: 'operator-7',       // 可选，用于替换鉴权
  intervals: [120, 240, 360],
  rateRange: ['0.9', '1.1'], // 闭区间；也可写 [0.9, 1.1]
  allowRepeat: true,
});
if (r.ok) {
  r.receipt;
  // { templateId, version:1, status:'committed', intervalCount:3,
  //   allowRepeat:true, digest:<64 hex>, committedAt:<ISO> }
} else if (r.code === 'CONFLICT') {
  r.judgment;               // { conflict:true, templateIds:[...] }
} else if (r.code === 'DUPLICATE_ID') { ... }

// 批量新增：先全部校验 + 统一规划编号，再对存量与批内成员做冲突检查，
// 全部通过才一次性提交；任一冲突/重复/非法 => 整批拒绝，不留任何模板。
const batch = await reg.registerBatch([spec1, spec2, ...]);
// 成功：{ ok:true, receipts:[receipt, ...] }
// 冲突：{ ok:false, code:'CONFLICT', judgment:{conflict,templateIds}, findings:[
//          { index, id, judgment:{conflict,templateIds} }, ... ] }
// 非法输入：reject(TemplateValidationError)，状态不变

// 替换自身旧版本：同 id 版本 +1；自己的旧版本不参与冲突判定；
// 可选 owner 鉴权与 expectedVersion 乐观锁。
await reg.replaceTemplate(id, newSpec, { owner: 'operator-7', expectedVersion: 1 });
// 成功 { ok:true, receipt:{..., version:2} }
// 失败 code: 'CONFLICT' | 'FORBIDDEN' | 'VERSION_MISMATCH' | 'NOT_FOUND'
```

### 并发与原子性

所有写操作经 `_enqueue` 进入同一条 Promise 链；每个 check-and-commit 临界区
内部没有 `await`，因此两个并发登记请求按**入队顺序线性化**：先入队者先提交，
后入队者的冲突检查能看到前者。批量的「校验 → 规划 → 全量冲突检查 → 提交」
在同一个临界区内完成，被拒绝的批次不会留下任何部分模板（测试中有状态断言）。

### 隐私保证

回执、审计事件、JSON Lines 日志、`snapshot()`/`describe()` 均使用字段白名单，
**永远不包含 `intervals`、`rateRange` 等原始节奏字段**；回执只带区间条数、
`allowRepeat` 标志与模板参数的 SHA-256 摘要（不可逆指纹）。审计事件示例：

```json
{"seq":2,"at":"2026-12-07T00:00:00.000Z","op":"register","outcome":"rejected-conflict","templateId":"TPL-B","conflictIds":["TPL-A"]}
```

## 3. 运行方法

无需安装依赖（没有 `node_modules`）：

```bash
node --test tests/*.test.mjs   # 题面指定命令（zsh/bash 均会展开通配符）
npm test                       # 等价脚本：node --test tests/*.test.mjs
```

只运行某个文件：

```bash
node --test tests/conflict.test.mjs
```

## 4. 验证范围与实测证据

全部为本地合成数据的离线功能测试，位于 `tests/`：

| 文件 | 覆盖内容 |
| --- | --- |
| `tests/conflict.test.mjs` | 核心语义、闭区间边界与精确分数、统一倍率约束、跨长度合并歧义（手算见证）、两个模板双方合并的同对/重叠/不相交几何、大整数分数、判定接口形状；**150 个种子随机模板对与独立暴力枚举 oracle 差分**，每个求解器见证均经生产匹配器 + oracle 双重复核 |
| `tests/exhaustive.test.mjs` | 有限模板宇宙**全配对矩阵**：`{1,2}×长度1..3`（168 模板 → 28,224 有序对）与 `{1,2,3}×长度1..2`（144 模板 → 20,736 有序对），合计 **48,960 对**，求解器结论与独立枚举的「可接受观测集合交集」逐对一致，且所有正例见证有效 |
| `tests/registry.test.mjs` | 单条登记/回执/编号、冲突拒绝与编号、`judge`、输入校验；批量提交、批内冲突+存量冲突聚合、整批原子回滚、批内重复 id、坏成员/空批；替换自版本/属主/ CAS /与他人冲突/NOT_FOUND；**6 组并发交错**（两个冲突请求竞争、同 id 竞争、批先于单、单先于批、5 批 fan-out、8 单+1 批混合负载）及审计序号连续性 |
| `tests/privacy.test.mjs` | 递归键检查与特征数字 token 扫描，覆盖回执、冲突载荷、审计 trail、注入 sink、JSON Lines 流、`snapshot()`；摘要稳定性；审计副本不可变 |
| `tests/template.test.mjs` | 校验边界（非法区间/速率/标志/id）、合并候选枚举、`commonRatio` 一致性、边界倍率、空整数尺度域 |
| `tests/helpers.mjs` | 确定性随机数、独立 oracle、观测枚举、脱敏扫描工具（非 `*.test.mjs`，不会被当作测试文件） |

最近一次按题面命令的实测结果（本机 Node v24.15.0）：

```
ℹ tests 62
ℹ suites 11
ℹ pass 62
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ duration_ms ~0.57s
```

即 **62 个测试全部通过**；其中差分/穷举部分累计核对了 49,110 个模板对
（48,960 穷举 + 150 随机），并对所有求解器给出的见证做了独立复核。
测试中的并发场景使用 `Promise.all` 与「不 await 连续入队」制造真实交错，
并以提交结果、编号集合、`size` 与审计日志断言原子性/线性化结果。

未覆盖与如实说明：

- 存储为**进程内内存**实现，未做磁盘持久化/多进程共享；题面要求的原子性是
  单服务进程内「判定 + 提交」的原子性与批次原子性，已由串行临界区保证。
- 匹配采用题面规则下的**精确**判定（无容差/无相似度）；若后续需要真人节奏的
  模糊匹配，应另行定义容差并扩展判定，当前不擅自引入。
- 观测区间域约定为正整数毫秒；传感器重复通过「求和合并一对相邻间隔」建模
  （题面规定的机制），未把零间隔作为合法观测。

## 5. 代码结构

```
index.js              公开 API 出口
src/rational.js       BigInt 精确分数与十进制/分数字符串解析
src/template.js       模板校验规范化、接受匹配器、合并枚举、摘要
src/conflict.js       冲突存在性求解器、见证构造与复核、judgeConflict
src/registry.js       RhythmRegistry：串行队列、批量原子提交、版本替换、脱敏审计
tests/*.test.mjs      上述 62 个测试
tests/helpers.mjs     合成数据与独立 oracle
```
