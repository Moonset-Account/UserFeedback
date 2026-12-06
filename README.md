# standin-typesetter — 替身排版库

向排版供应商提供**虚构文本**以重现原稿换行时，用本库在本地完成：

1. 把客户专名替换为公开候选假名；
2. 保证**每个专名在全文中始终使用同一个假名**，且不同专名使用**互不相同**的假名；
3. 按给定行宽与断词规则排版，使**原稿每一行末尾的逻辑词仍是同一个逻辑词**（包括最后一行）；
4. 在所有可行方案中选择**替换总字符数最少**的方案（全局枚举，非启发式）；
5. 为每一行生成可独立复算的**逐行宽度凭据**（宽度分解 + SHA-256 摘要 + 清单）；
6. 正确处理**两个假名单独均可用、仅在相邻时才触发的连字/字距**（整行流塑形，而非逐词孤立量宽）。

零第三方依赖，仅使用 Node.js 内置模块（`node:test`、`node:crypto`）。所有数据均为本地合成数据，不访问网络、不读取任何外部凭据。

---

## 运行环境与离线核对

- Node.js ≥ 18（构建环境为 Node.js 24.15.0）。
- 运行全部功能单测：

  ```bash
  npm test
  # 等价于： node --test test/*.test.js
  # 也可以直接： node --test
  ```

- 运行可执行示例（邻接假名触发连字的完整场景）：

  ```bash
  node examples/demo.mjs
  ```

测试文件：

| 文件 | 覆盖内容 |
| --- | --- |
| `test/metrics.test.js` | 字符宽度、相邻字距、连字宽度修正、优先级/长模式/声明顺序、缺字策略、度量指纹、稳定序列化 |
| `test/layout.test.js` | 贪心整词断行、行宽边界（含等号）、超长词溢出/报错、空粘合直接相邻、凭据校验与篡改检出、强制断点 |
| `test/plan.test.js` | 端到端行尾对齐（含末行）、同名同假名/异名异假名、出现次数加权的最小字符选择、`costMode`、无解诊断与类型化错误、输入校验、显式出现位置 |
| `test/adjacency-ligature.test.js` | 两个假名跨词界 `ff` 连字：单独可用、相邻才触发、该连字是方案可行的必要条件、凭据归因到 token 边界 |
| `test/credentials.test.js` | 逐行宽度对账恒等式、token 级分解、清单摘要可复现、渲染串/摘要篡改被检出 |

> 测试是普通的 `node:test` 功能单测，全部使用内联合成度量与虚构词，可在断网环境重复运行。

---

## 快速开始

```js
import { planSubstitution, verifyPlanCredentials } from './src/index.js';

const metrics = {
  defaultCharWidth: 100,          // 未显式列出的字符的前进宽度
  charWidths: { ' ': 100 },       // 空格宽度（也可用 spaceWidth）
  kerning: [{ pair: 'av', amount: -20 }],
  ligatures: [
    { id: 'ff', pattern: 'ff', width: 140, priority: 10 },
  ],
};

const plan = planSubstitution({
  // 已分词正文：字符串数组，或带 id/text/sep 的 token 对象数组（顺序即逻辑词顺序）
  body: [
    { id: 'nora', text: 'Nora', sep: '' }, // sep:'' 表示与下一个逻辑词直接相邻
    { id: 'owen', text: 'Owen' },
    { id: 'z', text: 'z' },
    { id: 'q', text: 'q' },
  ],
  // 应替换的专名：按 text 精确匹配 token；也可用 occurrences 显式给下标
  names: [
    { id: 'n1', text: 'Nora' },
    { id: 'n2', text: 'Owen' },
  ],
  // 公开候选假名池（单个逻辑词，不含空白；数量须 ≥ 专名数且字符串互不相同）
  candidates: ['af', 'fc', 'dddddd'],
  metrics,
  layout: { lineWidth: 350 },     // 给定行宽（与度量同一单位）与断词规则
  // 原稿每行末尾逻辑词在 body 中的【0 基、含端点】下标；末项必须是最后一个 token
  originalLineEnds: [1, 3],
});

if (!plan.ok) {
  console.error(plan.diagnostics.message);
  console.log(plan.diagnostics.closestSchemes);
} else {
  console.log(plan.fictionalText);
  // "affc\nz q"
  console.log(plan.cost.totalReplacementChars); // 4 = 2 + 2
  console.log(verifyPlanCredentials(plan, metrics).ok); // true
}
```

这个例子中：`n1 → "af"`、`n2 → "fc"`，相邻拼接为 `"affc"`，跨边界的 `ff` 连字把宽度从孤立求和的 400 降到 340，恰好让原稿第一行（token 0–1）在 350 行宽内保持不断；若不处理该连字，第一行会在 token 0 后断开，所有方案都无法重现 `[1, 3]` 的行尾。

---

## 输入契约：`planSubstitution(request)`

### `request.body`

已分词正文，长度 `n` 的有序数组。元素可以是：

- 字符串：`"word"`，其逻辑 id 为下标字符串，词间粘合默认为单个空格 `" "`；
- token 对象：
  - `text`（必填）：原稿表面文本；
  - `id`（可选）：稳定逻辑标识，缺省为下标；
  - `sep` / `separator` / `glue`（可选）：**该 token 之后**在同一行组合流中发出的粘合字符，默认 `" "`；`{ space: false }` 等价于 `sep: ""`（用于直接相邻的分段）；
  - `nameId`（可选）：预标注的专名 id，可被 `names` 解析。

排版时一行的精确字符流为：

```
rendered(token[i0]) + sep[i0] + rendered(token[i1]) + sep[i1] + … + rendered(token[ik])
```

行尾 token 之后的 `sep` 不计入该行宽度（行尾空白不占宽）。

### `request.names`

专名数组，每项：

- `id`：唯一标识；
- `text`：专名表面文本；未给 `occurrences` 时，所有 `token.text === text` 或 `token.nameId === id` 的 token 都是该专名的出现位置；
- `occurrences`（可选）：显式的 0 基下标数组；给出后会校验这些 token 的 `text` 与 `text` 一致。

约束：每个专名至少有一个出现位置；一个 token 不能被两个专名同时占用；同一专名的所有出现位置在方案中都替换为**同一个**假名。

### `request.candidates`

公开候选假名字符串数组。要求：非空、不含任何空白（一个假名对应一个逻辑词，因此替换不改变 token 数量与逻辑词身份）；去重后数量 ≥ 专名数量。枚举的是**从候选池到专名的单射**（候选下标互不重复），因此不同专名得到不同假名；若候选字符串本身重复，也不会把同一字符串分给两个专名（单射基于下标，且结果视图展示实际字符串）。

### `request.metrics` — 简化字体度量表

```js
{
  unitsPerEm: 1000,            // 可选，仅写入指纹/凭据，不参与计算
  defaultCharWidth: 0,         // 缺字回退宽度；strict 模式下缺字直接报错
  strict: false,               // 或 missingCharPolicy: 'throw'
  spaceWidth: 100,             // 可选；缺省取 charWidths[' ']
  charWidths: { f: 300, i: 200, ' ': 100 },
  kerning: { av: -40, 'f|i': -20 },   // 或 [{ pair: 'av', amount: -40 }, ...]
  ligatures: [
    { id: 'ff', pattern: 'ff', width: 140, priority: 10 },
  ],
}
```

宽度模型（透明、可对账）：

```
width(stream) = Σ charWidth(c)
              + Σ kerning(c_i, c_{i+1})          // 每个相邻字符对
              + Σ ligatureAdjustment(match)
ligatureAdjustment = ligature.width - Σ charWidth(pattern 的字符)
```

- `ligature.width` 省略时，连字宽度等于组成字符宽度之和（仍记录命中与优先级）。
- 连字在整个字符流上从左到右扫描匹配；同一位置多条规则命中时，**`priority` 大者优先**；同级时**模式更长者优先**；再同级按声明顺序。扫描会消费命中区间，因此 `ffi` 优先于 `ff`/`fi` 这类重叠规则。
- 塑形单位是**整行组合流**，不是单个词。连字/字距可以跨越 token 边界（包括两个相邻假名的接合处）；凭据中每个组件都带 `tokenSpan` 与 `boundary`/`crossesTokens` 归因。

### `request.layout` — 行宽与断词规则

```js
{
  lineWidth: 350,              // 必填，正数，与度量同单位
  longWordPolicy: 'overflow',  // 可选：'overflow'（默认，超宽词仍放置并在凭据标 fits:false）
                               //       或 'throw'（单个逻辑词超宽即抛错）
  breakBetween: (prevToken, nextToken) => true, // 可选，返回 false 强制在两词间断行
}
```

断行算法为**贪心整词排版**：从行首开始，不断尝试把下一个逻辑词加入当前行；候选行用上述整行塑形计算宽度，`width ≤ lineWidth`（容差 1e-9）则加入，否则封行并从该词另起一行。因此断行位置由真实度量（含跨边界连字/字距）决定。

### `request.originalLineEnds` / `originalLines`

- 推荐 `originalLineEnds: number[]`：原稿每行**最后一个逻辑词**在 `body` 中的 0 基、**含端点**下标，严格递增；
- 也可给 `originalLines: number[][]`（每行的 token 下标数组），取每行末项下标；
- 最后一个条目必须等于 `body.length - 1`——**末行同样强制核对**。

排版结果的行尾下标序列必须与该数组**逐行完全相等**（行数与每个行尾逻辑词都一致）。

### `request.options`

- `costMode: 'occurrences'`（默认）：目标为全文替换字符总数 `Σ 专名出现次数 × 假名码点数`；
- `costMode: 'mapping'`：目标为每个专名一个假名的字符数之和 `Σ 假名码点数`；
- `maxAlternatives`（默认 50）：结果中附带的次优可行方案数量；
- `maxEnumerations`（默认 Infinity）：枚举数保护阈值，超出即报错（候选池过大时用于防失控）。

选择规则：在全部可行单射方案中按所选成本升序；成本相同按候选下标元组的字典序（枚举本身即字典序），保证结果确定可复现。

---

## 返回结果 `plan`（`ok: true` 时）

| 字段 | 说明 |
| --- | --- |
| `ok` | 是否存在满足全部行尾约束的方案 |
| `assignment[]` | 每个专名的 `nameId / pseudonym / candidateIndex / occurrences / occurrenceCount / pseudonymCharacters / replacementCharacters` |
| `cost` | `totalReplacementChars`（出现次数加权）、`mappingReplacementChars`、`selectedCost`、`byName` |
| `body[]` | 每个 token 的 `index/id/originalText/renderedText/replaced/nameId` 审计视图 |
| `fictionalText` | 按重现的原稿换行拼接的供应商文本（`\n` 分行），不含任何客户专名 |
| `lines[]` | 逐行宽度凭据（见下） |
| `alignment[]` | 逐行核对：`originalEndTokenIndex` vs `laidEndTokenIndex`、双方 id/表面文本、`sameLogicalWord`、宽度与余量 |
| `manifest` | 全部行凭据摘要链（SHA-256） |
| `alternatives[]` | 其他可行方案摘要（按成本排序） |
| `search` | `assignmentsEvaluated`（= P(候选数, 专名数)）、`feasibleAssignmentCount`、目标与平局规则 |
| `diagnostics` | 无解时的说明与 `closestSchemes`（按匹配行尾数排序的最接近方案） |

`lines[i]` 行凭据包含：

- `tokenIndices`、`rendered`（该行精确字符流）、`width`、`lineWidth`、`slack`、`fits`；
- `baseWidth / kerningTotal / ligatureAdjustmentTotal`；
- `tokenWidths[]`：每个逻辑词的基础宽度、词内调整、`advance`；
- `kernings[] / ligatures[]`：全部命中组件，带 `at`、`amount/adjustment`、`tokenSpan`、`boundary`、`crossesTokens`；
- `boundaryKernings[] / boundaryLigatures[]`：跨词段/跨 token 边界的组件（邻接假名连字在此）；
- `reconciliation`：恒等式对账 `wordBaseWidth + glueBaseWidth + internalAdjustmentTotal + boundaryAdjustmentTotal = width` 及 `matches`；
- `proof`：参与摘要的规范化证明对象（含度量指纹 `metricsFingerprint`）；
- `credential: { alg: 'sha256', digest, canonical }`。

离线校验：

```js
import { verifyPlanCredentials, verifyLineReceipt } from './src/index.js';

verifyPlanCredentials(plan, metrics); // { ok, manifestOk, allLinesOk, lineChecks }
verifyLineReceipt(plan.lines[0], metrics); // 重新塑形 rendered、比对宽度/指纹/摘要
```

校验会用给定度量表重新计算 `receipt.rendered` 的宽度与 SHA-256 摘要；改动渲染串、宽度或摘要都会使 `ok === false`。

无解时 `planSubstitution` 不抛异常（返回 `ok:false` 与诊断）；需要异常式流程可用 `requireFeasiblePlan(request)`，它抛出 `NoFeasiblePlanError`（其上挂 `result`）。

---

## 模块结构

```
src/
  metrics.js      度量表规范化、字符宽度/字距/优先连字塑形、度量指纹、稳定序列化
  layout.js       正文规范化、行流组合与归属、贪心断行、行凭据装配入口
  credentials.js  逐行宽度凭据、对账恒等式、SHA-256 摘要、行校验、清单
  solve.js        目标/专名/候选规范化、单射枚举、方案评估、约束筛选、最小成本选择
  index.js        公共 API 出口
test/             node:test 离线功能单测（5 个文件）
examples/demo.mjs 邻接连字场景可运行示例
```

也可以直接使用低层 API：`measureText(text, metrics)` 只做塑形分解；`layoutLines(body, rendered, metrics, rules)` 只做排版与凭据；`enumerateAssignments(k, m)` 生成全部单射。

---

## 设计边界与非目标

- 本库实现的是题目定义的**简化字体度量模型**（字符前进宽度 + 相邻字符对字距 + 带优先级的字符串连字规则），不是完整 OpenType  shaping（无 glyph substitution 表、GSUB/GPOS、复杂文字塑形）。
- 断词规则为逻辑词边界贪心排版；不实现自动 hyphenation 算法（超长词默认溢出并在凭据中标记，或按配置报错）。候选假名必须是单个无空白逻辑词，因此替换保持 token 数量与行尾逻辑词身份不变。
- 行尾对齐以调用方提供的原稿行结构（`originalLineEnds`）为真值；库负责在给定度量与规则下寻找能复现该结构的替换方案并给出宽度证据，不负责从客户原始字体重新提取度量（也不会导出客户字形）。
- 枚举为精确全局搜索，复杂度为 `O(P(m,k) · n · shaping)`，面向专名/候选规模较小的脱敏规划场景；可用 `maxEnumerations` 加保护。
- 全程本地计算，无网络、无安装依赖、无数据外发；测试与示例仅使用虚构人名式占位词与合成度量。
