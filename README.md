# 引用校对库（Citation Proofreader）

把编辑拟发布的引文**逐词追溯**回带说话人、会话号的原始授权词流，校验每一个词是否都能
落在“已同意的原话片段（授权区间）”内，并给出**动用授权种数最少**的逐词凭据；无法证明时，
标出无法继续的最远位置与原因。仅使用本地合成数据，不联网、不读取任何凭据、不安装依赖。

## 规则模型

- **原始词流 `stream`**：位置化的词数组，每个词含 `word`、`speaker`，可选 `session`。
- **授权 `authorizations`**：半开区间 `[start, end)`（词位），并带两个额度：
  - `maxConsecutive`：一次可从该授权连续截取的最大词数（单段连续上限）；
  - `maxUses`：该授权最多被多少个引文片段引用（引用次数上限）。
  - 可选 `speaker`：若提供，则区间内所有词的说话人必须与之相同，否则输入校验报错。
- **引文 `quote`**：由若干文本段与省略号组成。
  - 同一段未断开的引文必须**连续取自同一说话人**，词位严格相邻、单调不减；
  - 省略号（`{ type: 'ellipsis' }` 或 `{ words: ['...'] }`）两侧允许跳过任意原文
  （**允许跳过零个词**，即两段在原文相邻也合法），段与段之间只要求词位
  **严格递增、不可重叠**（允许有空隙，不要求相邻）；
  - 段内跨授权拼接**只能在原文位置相邻处**发生，且两侧授权都覆盖各自的词；
  - 同一授权在一段内可切成多个相邻块，但该段对该授权只计 **1 次** `uses`。
- **优化目标**：在所有可行凭据中，选择**不同授权种数最少**的方案；同数时确定性地优先
  更早的原文位置与更少、更长的授权块。重复原话会穷举所有出现位置，可回退选另一处。

## 公开 API

### `verifyCitation({ stream, authorizations, quote, speaker? })`

导入：

```js
import { verifyCitation } from './src/index.mjs';
```

入参：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `stream` | `Array<{word:string, speaker:string, session?:string|number}>` | 原始词流 |
| `authorizations` | `Array<{id:string, start:number, end:number, maxConsecutive:number, maxUses:number, speaker?:string}>` | 授权区间，`id` 唯一，区间为半开 `[start,end)` |
| `quote` | `Array` | 扁平词数组（单段）或结构化段数组 |
| `speaker` | `string?` | 扁平词数组的说话人；结构化段可在每段单独给 `speaker` |

`quote` 的两种写法：

```js
// 1) 扁平（单段，无省略号），配合顶层 speaker
['real', 'support']

// 2) 结构化（省略号分段）
[
  { type: 'text', speaker: 'A', words: ['we', 'were'] },
  { type: 'ellipsis' },
  { type: 'text', speaker: 'A', words: ['support'] },
]
```

成功返回（`ok: true`）：

```js
{
  ok: true,
  candidates: [
    {
      segmentIndex: 0,
      type: 'text',
      speaker: 'A',
      words: ['real', 'support'],
      streamStart: 3, streamEnd: 5,          // 原文半开区间
      authorizations: ['auth-a'],            // 本段动用的授权
      blocks: [ { authId, streamStart, streamEnd, length } ], // 授权分块
      evidence: [                            // 逐词凭据
        { quoteWord: 'real', speaker: 'A', session: 'S1',
          streamPosition: 3, authorizationId: 'auth-a' },
        // ...
      ],
    },
    { segmentIndex: 1, type: 'ellipsis', words: [], evidence: [] },
  ],
  authorizationsUsed: [ { id: 'auth-a', uses: 1 } ],
  distinctAuthorizationCount: 1,
  totalUses: 1,
}
```

失败返回（`ok: false`）：

```js
{
  ok: false,
  reason: 'not-authorized',          // 最远死端的主因
  furthest: {
    quoteWordIndex: 3,               // 引文扁平词序号（无法继续的最远位置）
    segmentIndex: 0,
    offsetInSegment: 3,              // 该段内已能对上的前缀长度
    expectedWord: 'maybe',           // 卡在哪一个词（无则为 null）
  },
  reasons: ['not-authorized'],       // 搜索中遇到的全部原因
  candidates: [],
  authorizationsUsed: [],
}
```

失败原因取值：

- `no-matching-run`：原文不存在任何同说话人连续匹配；
- `not-authorized`：原话存在，但没有授权覆盖整段（含只能对上部分前缀）；
- `position-order`：匹配存在但全部位于当前位置之前，无法保持严格递增；
- `authorization-limit`：存在授权方案，但被 `maxUses`/`maxConsecutive` 额度拒绝；
- `empty-segment`：出现空的文本段。

### `parseQuoteSegments(quote)`

把任意支持的引文形态规范化为 `[{ type: 'text'|'ellipsis', speaker?, words? }]`。

### 常量

`ELLIPSIS`（`'...'`）、`SEGMENT_TEXT`（`'text'`）、`SEGMENT_ELLIPSIS`（`'ellipsis'`）。

## 运行方法

需要 Node.js 24.15.0（`engines` 要求 `>=24`），无第三方依赖。

```bash
node --test tests/*.test.mjs
# 或
npm test
```

## 验证范围（本地合成数据）

测试在 `tests/verifyCitation.test.mjs` 中用一段双人、双会话、含重复词的合成词流覆盖：

**正常场景**

- 单段扁平引文逐词回溯到同一连续 run，逐词凭据带说话人/会话/词位/授权；
- 省略号跳过原文，多段词位严格递增；
- 多会话（`S1`/`S2`）证据逐词透传。

**边界**

- 空引文、仅省略号引文（零授权消耗）、空文本段（明确报错）；
- 词落在所有授权之外（`not-authorized`）；
- 授权区间越界、`end < start`、授权 `id` 重复等非法输入抛 `TypeError`；
- 授权 `speaker` 与词流说话人不一致时输入校验失败。

**交错与回溯**

- 重复原话在首个出现位置无法继续时，回退到另一处出现位置；
- 同说话人约束：另一说话人的同形词不被接受；
- 段内相邻授权块拼接（边界处 `streamEnd === streamStart`）；
- 段内存在空隙且无省略号时不允许拼接；
- `maxConsecutive` 强制分块、`maxUses` 配额耗尽后回溯与失败；
- 同一授权一段内多块只计 1 次 `uses`；
- 最少授权种数：优先共用一个宽授权，而非各用专用授权；
- 三语段交错，强制组合早/中/晚重复出现位置并保持严格递增；
- 失败时报告最远词位、段内前缀长度与卡住的词；深层失败也会保留 `authorization-limit` 原因。

## 算法与复杂度说明

- 先为每个文本段枚举原文中所有同说话人连续匹配 `run`，再对每个 `run` 回溯枚举所有
  满足 `maxConsecutive` 的授权分块方案（`enumeratePlans`）；
- 全局 DFS 按段推进，维护各授权当前 `uses`，按“早位置、少授权、少分块”排序并做
  `projectedDistinct > bestDistinct` 剪枝；穷举保证重复词可换位置、解为最少授权种数；
- 最坏情况随段数、每段候选 run 数与授权分块方案数组合增长，适合题面规模的本地校对；
  剪枝与确定性排序用于快速收敛到最优边界并保证输出稳定可复现。

## 安全说明

本库只实现题面规定的**防御性**引用校验：纯函数、本地数据、无网络/文件/子进程副作用，
不生成或执行任何利用、入侵、攻击或规避载荷。
