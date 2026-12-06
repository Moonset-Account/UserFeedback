# 保密搜索结果摘录组件

输入原文、受限阅读区间、查询命中与前后文长度，产出**可安全对外展示**的摘录：
受限段以固定占位符替换，高亮坐标只引用公开文本，公开接口不携带原偏移、
敏感段长度或隐藏命中数。内部审核另有独立映射，可把公开字符追溯回原文。

## 运行环境

- Node.js 24.15.0（仅使用标准库，无任何第三方依赖）

## 运行方法

```bash
node --test tests/*.test.mjs   # 或 npm test
```

使用组件：

```js
import { createExcerpt, createExcerptWithAudit } from "./index.mjs";

const excerpt = createExcerpt({
  text: "abcSECRETxyz",
  restricted: [{ start: 3, end: 9 }],   // 受限阅读区间（码点偏移，半开区间）
  hits: [{ start: 9, end: 12 }],        // 查询命中（码点偏移，半开区间）
  context: 1,                           // 前后文长度（码点数）
});
// excerpt = { text: "█xyz", highlights: [{ start: 1, end: 4 }] }
```

## 公开 API

### `createExcerpt(input)` → `{ text, highlights }`

对外接口。返回全新对象，**只**含两个字段：

- `text: string` — 可显示的摘录。受限段替换为固定占位符 `PLACEHOLDER`（"█"，
  单码点，与受限段长度、内容无关）；多个不相交片段以 `ELLIPSIS`（"…"）连接。
- `highlights: Array<{start, end}>` — 高亮坐标，**相对于 `text`**、按码点计数。

不携带原偏移、敏感段长度、隐藏命中数；返回对象不保留对内部数据的引用。

### `createExcerptWithAudit(input)` → `{ excerpt, audit }`

内部审核接口（**不得对外暴露**）。`excerpt` 与公开接口结果一致；`audit` 含：

- `audit.map: Array<number|null>` — 摘录第 i 个码点对应的原文码点索引；
  占位符码点映射到其受限段起始索引；省略号连接符为 `null`。
- `audit.segments` — 各合并后受限段的 `{publicStart, publicEnd, originalStart, originalEnd}`。
- `audit.placeholder` / `audit.publicLength` — 占位符与公开文本全长。

### 输入参数

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `text` | `string` | 原文（必填） |
| `restricted` | `{start,end}[]` | 受限阅读区间，码点偏移半开区间，可缺省 |
| `hits` | `{start,end}[]` | 查询命中，码点偏移半开区间，可缺省 |
| `context` | 非负整数 | 每个命中前后保留的码点数，缺省 0 |

非法输入（非整数、越界、`start > end`、负 `context` 等）抛出
`TypeError` / `RangeError`。

## 语义约定

- **码点计数**：所有偏移与长度按 Unicode 码点（`Array.from`）计，emoji 等
  代理对算 1 个码点；不处理字素簇（grapheme cluster）边界。
- **受限段合并**：相接（端点相等）或相交的受限段合为一段，替换为**一个**
  固定占位符；零长受限段忽略。
- **命中撤去**：命中与合并后的受限段**相交**（共享至少一个码点）即整段撤去
  高亮；仅在边界相接（半开区间端点相等）不算碰到，高亮保留。
- **前后文预算**：在公开文本上按码点计算（占位符算 1 码点），窗口超出文本
  边界时钳制；重叠或相接的窗口合并。
- **命中去重**：映射到公开坐标后，重叠或相接的命中合并为一个高亮，只显示一次。
- **不可区分性**：两份原文若仅在受限段内部的长度或文字不同，公开结果
  （`text` 与 `highlights`）逐项相等；受限段内的命中是否存在也不影响公开结果。

## 验证范围（tests/excerpt.test.mjs，20 个用例，全部本地合成数据）

- 正常场景：单命中 + 前后文、坐标相对摘录、省略号连接多片段。
- 受限段合并：相接合并、相交合并、不相接各自占位、零长忽略、覆盖全文。
- 命中撤去：重合/覆盖/内含/部分相交均撤去；边界相接保留。
- 前后文预算在公开文本上计算（占位符按 1 码点，而非原段长度）。
- 重叠/相接命中合并，只显示一次。
- 保密性：两份原文仅受限段内部不同 → 公开结果 `deepEqual`；受限段内
  隐藏命中有无 → 公开结果一致；公开结果键集合仅为 `{text, highlights}` /
  `{start, end}`。
- 审核映射：公开字符 → 原文码点索引，占位符 → 段起始，省略号 → `null`。
- Unicode：代理对按 1 码点计数，高亮坐标为码点坐标。
- 边界：无命中、空文本、零长命中、窗口钳制。
- 校验：各类非法输入抛出异常。

## 限制

- 按码点而非字素簇切分，组合字符（如肤色修饰符、ZWJ 序列）可能被截断。
- 审核接口含敏感信息，调用方须自行隔离，不得将其结果并入对外响应。
