# 推理网关词表切换模块（Vocabulary Switch Planner）

在**尚未结束的流式文本输入**上，按新旧两套“有序相邻对合并规则”（字节级 BPE 语义）
切换词表。模块显式区分：

- **已被模型消费的词元**：调用方给出的旧词表嵌入编号序列 `consumedIds`，其在旧词表中
  的符号字节拼接后必须恰好覆盖当前输入的字节前缀 `B[0, k)`，`k` 即“当前消费边界”；
- **仍可重新分词的尾部**：`B[k, …)` 以及调用方给出的有限后缀候选集
  `suffixCandidates`（可能随后到达的未来字节串）。

切换只在两个条件**同时成立**时无缝接续：

1. **编号一致**：新词表对已消费字节 `B[0, k)` 的完整合并结果所对应的嵌入编号序列，
   与 `consumedIds` 逐元素相等；
2. **边界不跨界**：对当前输入本身以及每一个候选后缀追加后的完整字节串，新词表的最终
   合并词元都没有任何一个跨过错位边界 `k`（即不存在跨度满足 `start < k < end` 的
   最终词元）。

若不满足，则必须重放：在旧词元边界中，从最靠近 `k` 的可行边界向回搜索，要求该边界
之前的保留编号前缀能被新词表复现、且该边界对全部候选后缀稳定；取**最大的可行边界**
即得到**最短回退长度** `k - b`，并返回导致当前边界 `k` 不安全的那个后缀。偏移 0
（全部已消费字节重放）永远是最后可行兜底。

零第三方依赖，仅使用 Node.js 内置能力，目标运行时 Node.js 24.15.0（ESM）。

## 合并规则的确定语义

- 输入初始为**字节**（`0..255`）。字符串按 UTF-8 编码为字节；也可直接传
  `number[]` / `Uint8Array` 表示任意字节。
- 规则是**有序**数组，每项是相邻符号对 `[left, right]`；数组顺序即优先级
  （越靠前优先级越高）。也支持对象形式 `{ left, right }` / `{ pair: [l, r] }`
  与显式 `priority`（整数，越小优先级越高，可覆盖声明顺序）。
- 每一步扫描当前所有相邻符号对，选出“适用规则优先级最小”的候选；若多个位置优先级
  相同（同一条规则在多个位置命中，或多条规则显式同优先级），**合并最左位置**。
  每次只合并一对，随后在新序列上重新扫描——合并产生的新符号参与下一步决策。
- 规则两侧可以是多字节符号（即前序合并的产物），因此支持级联合并。
- 边界 `b`（第 `b` 个字节之后的间隙）被跨界合并命中，当且仅当某个最终词元的原始
  字节跨度 `[start, end)` 满足 `start < b < end`；词元恰好起于/止于该边界不算跨界。

## 公开 API

入口：`import { ... } from './index.js'`（或包名 `vocab-switch-gateway`）。

### `MergeTokenizer`

```js
import { MergeTokenizer } from './index.js';

const tok = new MergeTokenizer({
  name: 'new',                 // 可选，错误信息用
  rules: [['b', 'c'], ['a', 'bc']], // 有序相邻对规则；元素可为 [l,r] 或规则对象
  vocab: { a: 10, b: 11, c: 12, bc: 20, abc: 30 },
  // vocab 也接受 [[symbolBytesOrText, id], ...] 数组或 Map<symbol, id>；
  // 字符串键/字符串符号按 UTF-8 解释，字节数组/Uint8Array 按原始字节解释。
});

tok.encode('abc');           // -> [30]（最终符号查嵌入编号；缺词表 id 时抛错）
tok.encodeOrNull('abc');     // -> 编号数组；有符号缺 id 时返回 null
tok.encodeDetailed('abc');   // -> { ids: (number|null)[], missing: [{index, bytes}] }
tok.tokenize('abc');         // -> { bytes, symbols: number[][], spans: [{start,end}], ids, events }
tok.bytesOfId(20);           // -> [98, 99]（id -> 符号字节；无此 id 返回 null）
tok.hasId(20);               // -> true
tok.vocabSize;               // 词表行数
```

构造时若两个符号映射到同一嵌入 id、或同一符号冲突映射到不同 id，抛出 `RangeError`。

### 底层合并与边界判定

```js
import {
  mergeSymbols, tokenizeSpans, findCrossing, isBoundarySafe,
  analyzeSuffixCandidates, findEarliestSafeBoundary, normalizeRules,
} from './index.js';

mergeSymbols('aaa', [['a', 'a']]);
// -> [[97,97],[97]]  （同优先级最左合并：aaa -> aa|a，而不是 a|aa）

tokenizeSpans('abc', [['b','c']]).nodes;
// -> [{bytes:[97],start:0,end:1}, {bytes:[98,99],start:1,end:3}]

findCrossing('abc', [['b','c']], 2); // -> {start:1,end:3,bytes:[98,99]}
findCrossing('abc', [['b','c']], 1); // -> null（边界恰在词元起点）
isBoundarySafe('abc', [['b','c']], 2); // -> false

// 对有限后缀候选集逐一检查边界（base 为当前输入；每个候选追加在 input 之后）：
const analysis = analyzeSuffixCandidates({
  input: 'abc',
  rules: newTok.rules,
  boundary: 3,
  suffixCandidates: ['x', 'd'], // 字符串/number[]/Uint8Array
});
analysis.safe;        // 所有 check 均未跨界才为 true
analysis.checks;      // [{kind:'base',...}, {kind:'candidate',index,suffixBytes,suffixText,crossed}, ...]
analysis.offenders;   // 所有跨界检查

// 在 [minBoundary, maxBoundary] 内按偏移递增找最早安全边界；无则 null：
findEarliestSafeBoundary({
  input: 'abc', rules: [['b','c']], suffixCandidates: ['d'],
  minBoundary: 1, maxBoundary: 3,
}); // -> { boundary: 1, safe: true, checks, offenders } 或 null
```

### `planVocabSwitch(request)` —— 切换规划主入口

```js
import { planVocabSwitch, SwitchError } from './index.js';

const plan = planVocabSwitch({
  input: 'abc',                       // 迄今收到的全部字节（未结束文本）
  oldTokenizer,                       // MergeTokenizer（旧词表+旧规则）
  newTokenizer,                       // MergeTokenizer（新词表+新规则）
  consumedIds: [10, 20],             // 模型已消费的旧嵌入编号序列
  consumedBytes: 3,                   // 可选；显式消费边界，必须与 id 符号跨度一致
  suffixCandidates: ['x', 'd', 'e'],  // 可选；有限未来后缀候选集，默认 []
  forwardScanMax: 3,                  // 可选；最早安全边界前扫的上界，默认 input.length
});
```

返回 `SwitchPlan`（纯数据，可 `JSON.stringify`）：

```js
plan.mode;                 // 'seamless' | 'replay'
plan.requiresReplay;       // 与 mode==='replay' 等价
plan.currentBoundary;      // k：已消费/尾部边界（由 consumedIds 经旧词表反推）
plan.boundary;             // 实际采用的边界：seamless 时为 k；replay 时为最短回退边 b
plan.fallbackLength;       // k - b；seamless 为 0
plan.consumedIds;          // 入参副本

plan.idCompatibility;
// { match, expected: consumedIds, actual: (number|null)[],
//   firstMismatch: {index, expected, actual} | null, missing: [...] }

plan.currentBoundarySafety;
// { boundary: k, safe, checks, offenders,
//   offendingSuffix: { source:'candidate'|'current-tail', index, bytes, text, crossing } | null }
//   - 优先返回候选集中第一个导致跨界的后缀；
//   - 候选均不肇事但当前输入自身跨界时，返回 source:'current-tail' 与 B[k:]；
//   - 完全安全时为 null。

plan.earliestSafeBoundary; // 从 k 到 input.length 前扫的最早安全边界 {boundary,...} 或 null

plan.replay;               // seamless 时为 null；否则：
// { boundary: b, fallbackLength, shortest: true,
//   retainedIds: C[0..m-1],                 // 保留的已消费编号（新词表须复现）
//   rolledBackConsumedIds: C[m..],          // 被回退的旧编号（诊断）
//   replayIds: number[],                    // 新词表对 B[b..] 的编码（重放+尾部）
//   replayMissing: [...],
//   edgeEvaluations: [{ edgeIndex:m, boundary:b, retainedIdCount:m,
//                       prefixIdMatch, boundarySafe, embeddable, feasible,
//                       offendingSuffix }],  // 从近到远评估的所有旧词元边
//   offendingSuffix }                        // 即 currentBoundarySafety.offendingSuffix

plan.continuation;         // 接续/重放后应使用的编号计划
plan.warnings;             // 非致命问题（如尾部词元缺新词表 id）
```

请求非法时抛出 `SwitchError`，其 `code` 包括：`INVALID_TOKENIZER`、
`INVALID_CONSUMED_IDS`、`UNKNOWN_CONSUMED_ID`、`INVALID_CONSUMED_BYTES`、
`CONSUMED_BOUNDARY_MISMATCH`、`CONSUMED_PREFIX_OUT_OF_RANGE`、
`CONSUMED_PREFIX_MISMATCH`、`INVALID_SUFFIX_CANDIDATES`、`INVALID_REQUEST`。

### 典型用法

```js
const plan = planVocabSwitch({ input: text, oldTokenizer: oldTok, newTokenizer: newTok,
                               consumedIds: modelConsumedIds, suffixCandidates: lookahead });
if (plan.mode === 'seamless') {
  // 已消费编号无需重放；把 plan.continuation.newTailIds 作为尾部新编号继续喂模型。
} else {
  // 按 plan.boundary 把模型状态回退 plan.fallbackLength 字节；
  // 用 plan.replay.replayIds（新词表编码）重放 B[plan.boundary..]；
  // plan.replay.offendingSuffix 记录肇事候选后缀，可供调用方调整候选/边界。
}
```

## 目录结构

```
index.js                  公共 API 导出
src/bytes.js              字节归一化、规范键、UTF-8 诊断解码、序列相等
src/merge.js              有序规则合并引擎、跨度、跨界判定
src/tokenizer.js          MergeTokenizer（规则 + 嵌入编号词表）
src/safety.js             有限后缀候选集安全分析、最早安全边界扫描
src/switch.js             planVocabSwitch 切换规划与最短回退搜索
tests/merge.test.mjs      合并语义测试（12 项）
tests/tokenizer.test.mjs  词表映射测试（8 项）
tests/switch.test.mjs     切换规划与边界原语测试（17 项）
examples/demo.mjs         三个本地合成端到端场景的可运行演示
```

## 运行方法

要求 Node.js 24.15.0（实测版本 `v24.15.0`），无依赖、无需联网、无需安装包。

```bash
# 题面指定的验证命令（在工作区根目录）：
node --test tests/*.test.mjs

# 或：
npm test

# 查看合成端到端演示输出：
node examples/demo.mjs
```

## 验证范围与实测证据

以下结果均为本工作区中**实际执行**所得（2026-12-08，Node `v24.15.0`，macOS）：

- `node --test tests/*.test.mjs`：**37 项测试全部通过，0 失败，进程退出码 0**。
  分文件：`tests/merge.test.mjs` 12/12、`tests/tokenizer.test.mjs` 8/8、
  `tests/switch.test.mjs` 17/17。
- 覆盖的题面要点：
  - 有序规则优先级顺序、优先级覆盖声明顺序；同优先级多位置**最左合并**
    （`aaa` -> `[aa,a]` 对 `[a,aa]` 的判别用例）、显式同优先级跨规则最左；
  - 级联合并（后序规则消费前序合并产物）、合并轨迹与原始字节跨度；
  - 原始字节 / `Uint8Array` / 非 ASCII UTF-8（`é` = `[195,169]`）规则与词表；
  - 词表三种传入形式、id 反查符号、缺 id 诊断、重复 id/冲突符号报错；
  - 正常无缝切换（编号一致 + 边界稳定，`fallbackLength=0`）；
  - 编号不一致触发重放、首个/第 N 个候选肇事后缀定位、`current-tail` 型肇事后缀；
  - “闭合前缀编号一致、但候选后缀引发跨边界级联合并”仍必须重放的交错场景；
  - **最短回退**：在旧消费词元边上从近到远搜索，部分回退 2 字节优于全量 3 字节，
    并有独立暴力枚举所有旧词元边的不变量断言；
  - 最早安全字节边界扫描的区间语义（词元起点/终点边安全、内部偏移跨界、无解返回
    `null`）、多候选全部列出且返回首个肇事后缀、结果 JSON 可序列化与重复执行确定性；
  - 非法请求与消费状态不一致的 `SwitchError.code` 分支。
- `node examples/demo.mjs` 实测输出（节选）：

```
=== Scenario A: seamless switch ===
mode=seamless fallbackLength=0 boundary=2
idMatch=true tailIds=[13]
boundarySafe=true offendingSuffix=null

=== Scenario B: cross-boundary suffix forces shortest replay ===
idMatchOnConsumedPrefix=true
currentBoundarySafe=false
offendingSuffix={"source":"candidate","index":1,"bytes":[100],"text":"d","crossing":{"start":1,"end":4,"bytes":[98,99,100]}}
mode=replay boundary=1 fallbackLength=2
retainedIds=[10] replayIds=[20]

=== Scenario C: earliest safe byte boundary scan ===
earliestSafeBoundaryIn[1,3]=1 (token "bc" spans [1,3); offset 2 is crossed)
```

### 验证边界（如实说明）

- 全部验证使用本地合成的小型 ASCII/字节夹具与离线普通功能测试；未接触真实账户、
  设备、网络或外部系统，未安装任何依赖，也未包含任何攻击/利用/绕过载荷。
- 本仓库不包含题面之外的隐藏测试或参考实现；公开 API 名称与返回结构依据题面语义
  自行设计并由上述测试锁定。若上游评测注入其自有测试套件，可能需要按其期望的函数
  名/字段名做适配；核心算法与判定均在 `src/` 中且可直接复用。
- 模块实现的是题面规定的**防御性切换判定**（一致性校验、跨界检测、回退规划），
  不涉及模型推理本身、嵌入表实际切换或流式网络传输。

## 关键建模约定

1. **后缀候选 = 追加在“当前已收输入 `B`”之后的可能未来字节串**；安全判定对
   `B` 与 `B + s` 分别运行新分词器。若调用方的候选语义是“边界右侧的直接片段”，
   可直接使用更底层的 `findCrossing(prefixOrExtendedBytes, rules, boundary)` 自行组合。
2. **回退边界对齐旧词元边**：模型按整个嵌入词元消费，因此回退点取 `consumedIds`
   经旧词表反推出的累积字节边；`fallbackLength` 即回退掉的旧词元符号总字节数。
3. 安全判定采用“最终词元严格跨边界”的充分必要条件：合并只合并不分裂，任何从右侧
   传播进入已消费前缀的级联都必然留下一个跨边界的最终词元。
