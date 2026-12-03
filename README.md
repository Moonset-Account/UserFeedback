# citation-locator

电子证据审阅器的**独立引文定位库**（无第三方依赖，纯 ESM，仅用 Node 内置模块）。

摘引（封存）时保存：

- 封存文书的**摘要**（对 NFC + 连续空白折叠后的全文计算 SHA-256）；
- 选中文字在规范化文本中的**起止偏移**（码点偏移）；
- 选中文字的**两侧上下文**；
- 能在原文本树中逐节点框出原始字符的分段信息。

阅读（定位）时，输入可能是**同版不同切块**的文本树，也可能是**后来有删改的一版**。
库按 Unicode 规范等价（NFC）与连续空白折叠进行匹配，返回的位置都能在所给文本树中
**逐段框出原始字符**。

## 规范化规则

1. **Unicode 规范等价**：每个“起始字符 + 组合记号”组（含整段谚文 Jamo）做 NFC 规范化，
   NFD 与 NFC 形式视为相同。
2. **连续空白折叠**：任意连续的 Unicode 空白（`White_Space`，含制表符、NBSP、表意空格等）
   折叠为单个 ASCII 空格 `U+0020`；单个空格保留。
3. 所有偏移均为 **Unicode 码点偏移**（基于 `Array.from`），emoji 等增补平面字符按一个码点计。
4. 折叠过程保留**双向偏移映射**，任何规范化区间都能映射回原始码点区间，再落到具体树节点。
   选择边界若切进一个组合字符簇，会向外扩展到整簇，保证不会拆碎组合字符。

## 定位判定

- **同版**（摘要相同，含同版不同切块）：按封存的规范化起止偏移核对；该区间文字与封存引文
  一致即为确证。
- **跨版**（摘要不同）：
  1. 先在目标规范化文本中找出**完整引文的所有出现位置**；
  2. 对每个位置用**两侧连续匹配的上下文字符总数**打分（左、右分别从引文边界向外连续计数）；
  3. 最高分唯一 → 确证位置；最高分并列 → 所有并列位置列入“待人工区分”；
  4. 完整引文已不存在（被删改）→ 用两侧仍连续匹配的上下文推断**缺口位置**，作为缺失事实
     报告；`maxGap` 容忍缺口处少量残留字符；连上下文都不存在 → 报告缺失事实。

## 公开 API

从包根导入：

```js
import {
  createCitation,   // 封存引文
  locateCitation,   // 定位引文
  buildDocument,    // 构建文档（线性化 + 折叠 + 摘要）
  buildFolding,     // 仅做规范化折叠与双向偏移映射
  linearizeTree,    // 文本树 -> 线性文本 + 节点分段
  segmentsForOrigRange,
  computeDigest,
  sameDigest,
  toCodePoints,
  isMark,
  isWhitespace,
  isHangulJamo,
} from 'citation-locator';
```

### 文本树节点

```js
// { type?: string, id?: string, text?: string, children?: TextNode[] }
// 深度优先、先序遍历；节点自身 text 先于其子节点输出。
```

### `createCitation(source, selection, options?)`

- `source`：文本树、节点数组或纯字符串。
- `selection`（原始码点偏移，三种形式）：
  - `{ start, end }`：线性字符串偏移；
  - `{ path, start, end }`：单个树节点内的范围（`path` 为从根开始的子节点下标数组）；
  - `{ startPath, startNodeOffset, endPath, endNodeOffset }`：跨节点范围。
- `options`：`contextLength`（每侧上下文码点数，默认 32）、`digestAlgorithm`（默认 `sha256`）、
  `note`。
- 返回封存记录，含 `documentDigest`、`offsets`（规范化与原始两套偏移）、`quote`、
  `context.left/right`、`sealedSegments`。

### `locateCitation(citation, target, options?)`

- `target`：阅读时拿到的文本树、节点数组或字符串。
- `options`：`maxGap`（缺口处允许跳过的折叠码点数，默认 0）、`digestAlgorithm`。
- 返回结果信封：

```js
{
  versionRelation,      // 'same-version' | 'cross-version'
  digestUsed,           // 封存文书摘要
  targetDigest,         // 当前文本摘要
  normalization, offsetUnit, quote,
  confirmed: [          // 确证位置
    { status:'confirmed', foldedStart, foldedEnd, quoteText,
      leftContext, rightContext, scoring, originalRange, segments }
  ],
  candidates: [         // 待人工区分的并列位置（status:'ambiguous'）
    { /* 同构字段，scoring.tieCount 记录并列数 */ }
  ],
  missing: [            // 缺失事实
    { status:'context-only-gap', foldedStart, foldedEnd, gapSize,
      scoring, framed, digestUsed }
    | { status:'missing', reason, digestUsed }
  ],
}
```

每个 `segments` / `framed.segments` 元素形如
`{ path, nodeType, nodeId, nodeStart, nodeEnd, text }`，
其中 `nodeStart/nodeEnd` 是节点内码点偏移，`text` 是该段框出的原始字符；
把各段 `text` 拼接即得到被框选的原始字符串。

## 运行方法

```bash
node --test tests/*.test.mjs
# 或
npm test
```

要求 Node.js >= 24（开发与验证使用 v24.15.0）。无需安装任何依赖、无需联网。

## 目录结构

```
src/
  index.mjs            公开 API 出口
  lib/
    unicode.mjs        码点、组合记号、空白、谚文 Jamo 判断
    folding.mjs        NFC + 空白折叠及双向偏移映射
    tree.mjs           文本树线性化与逐节点框选
    digest.mjs         文书摘要（SHA-256）
    document.mjs       文档聚合（线性化 + 折叠 + 摘要）
    citation.mjs       封存引文
    locator.mjs        同版/跨版定位、上下文评分、缺口推断
tests/
  folding.test.mjs
  tree-digest.test.mjs
  citation.test.mjs
  locator.test.mjs
  edge-cases.test.mjs
```

## 验证范围（本地合成数据，38 个测试）

- **规范化**：NFD/NFC 规范等价；混合空白（制表符/NBSP/表意空格）折叠；单空格与首尾空格保留。
- **偏移映射**：折叠区间映射回全部原始码点；切进组合簇的边界向外扩展；emoji 按单码点；
  谚文 Jamo 整组合成对齐；前导组合记号单独成组。
- **文本树/摘要**：深度优先线性化；跨节点范围逐段框选且可重建原文；多根（数组根）与深层嵌套
  路径；同内容不同切块摘要相同，内容改动摘要变化；规范化差异不改变摘要。
- **封存**：记录摘要、规范化偏移、引文与两侧上下文；跨节点选择可逐字重建；拆到两个节点的
  组合字符按两分段框出；选择内空白折叠；未知节点路径报错。
- **同版定位**：不同切块按封存偏移确证并逐节点框出；纯字符串输入同样可用。
- **跨版定位**：唯一完整引文按上下文总分确证；**重复整句 + 等同等分上下文**列出全部并列位置；
  上下文连续匹配在首个不一致字符处停止（单侧可为 0）。
- **删改缺口**：引文删除后只剩上下文时给出 `context-only-gap`（含零宽缺口与折叠空格处理）；
  多处等同等分缺口并列；`maxGap` 窗口内/外的残留分别命中或判缺失；引文与上下文都不存在时
  报 `missing`；跨版时引文周围空白被压缩仍能拿满上下文分。
- **特殊字符**：拆成两个节点的组合字符、跨版 NFD 目标、emoji 选择均可正确框选。
- 每条结果都带所用封存文书摘要；所有确证/候选位置的分段拼接均断言等于目标原始字符。

## 安全说明

本库只实现题面规定的**防御性**匹配与定位判断，不包含、也不会生成或执行任何利用、入侵、
攻击或规避载荷；不读取凭据、不联网、不上传任何材料。
