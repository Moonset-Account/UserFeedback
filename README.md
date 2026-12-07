# 共享盲文终端 · 私密字段遮罩与可编辑显示模块

面向“共享盲文终端”场景的离线 Node.js（ESM）实现：根据输入的缩写表把行文
转换为 6 点盲文格；缩写支持跨词、最长匹配优先、标点结束匹配；公开模式下
每个受保护字段固定只显示**一个占位格**，无法从格数或路由键跳转位置反推
字段长度。模块提供可编辑的显示文档（切换公开/私密显示、插入字符、撤销一
笔编辑），并在所有状态下维护“公开格 ↔ 原文区间”的双向定位；落在占位格
上的路由键只能选中整个字段。

- 运行时：Node.js 24.15.0（仅使用内置模块，**零第三方依赖**，无需安装）
- 模块类型：ESM（`package.json` 中 `"type": "module"`）
- 全部数据为本地合成输入，不联网、不接触真实账户/设备/外部系统

## 运行方法

```bash
# 运行全部测试（题目指定命令；shell 会展开 tests/*.test.mjs）
node --test tests/*.test.mjs

# 或使用 npm 脚本（等价）
npm test

# 运行可执行的合成演示（打印公开/私密字形、路由选择、插入与撤销）
node examples/quickstart.mjs
```

最近一次在 Node `v24.15.0` 上的实测结果：

```
ℹ tests 36
ℹ pass 36
ℹ fail 0
```

## 目录结构

```
index.js                  公开 API 出口
src/braille.js            6 点格掩码/Unicode 盲文字形、默认合成字母表
src/abbreviations.js      缩写表、最长匹配/跨词/标点边界、convertToBraille
src/display.js            BrailleDisplay 可编辑显示模块、View 双向定位与路由
tests/braille.test.mjs    点字格编码与字形往返（8 项）
tests/abbreviations.test.mjs  缩写规则：最长匹配、跨词、标点边界等（14 项）
tests/display.test.mjs    遮罩、长度隐藏、双向映射、模式切换/插入/撤销/路由（11 项）
tests/session.test.mjs    多字段交错端到端会话与一致性（3 项）
examples/quickstart.mjs   可运行合成演示
```

## 核心语义（与题面逐条对应）

1. **行文 → 点字格**：每个格是一个 6 位点掩码 `mask`（dot n ↔ bit n-1），
   字形为 `String.fromCodePoint(0x2800 + mask)`（Unicode 盲文图案区）。
   字母掩码采用标准英文盲文点序；标点/回退映射是固定的合成 6 点表
   （见 `src/braille.js` 头部说明），本任务验证的是格序列、边界与定位
   规则，而非盲文 grade-2 正字法。
2. **缩写表与匹配规则**：
   - 扫描到每个位置时，尝试所有从该位置起始的缩写模式，取**最长模式**；
     等长时按表中插入顺序取先出现者（确定性）。
   - 模式是字面字符串，**可以包含空格**，因此可跨词匹配
     （如 `"to be"` 命中 `to be`，整个跨度只产出缩写自身的格组）。
   - **标点是硬边界**：任何匹配跨度内含 Unicode 标点（默认 `/\p{P}/u`，
     可注入自定义谓词）的模式一律无效；标点字符自身总是编码为独立格。
     空格/换行等空白属于词分隔符，不算标点，可以出现在跨词模式中。
   - 一次命中后按模式长度前进；未命中的字符（含大写、数字、标点）经
     字母表编码（大写 = 大写号 + 字母格；数字 = 数字号 + a–j 字母格）。
3. **受保护字段与公开遮罩**：字段用半开原文区间 `[start, end)` 声明
   （UTF-16 码元偏移，与 JS 字符串下标一致）。公开投影把文本切成
   “公开段 / 字段段”：
   - 每个公开段仍用**原缩写规则**转换；切段保证任何缩写都不能跨越字段
     边界——即**隐私边界截断缩写**（跨字段的长模式在公开视图中不会命中，
     段内更短的合法缩写照常生效）。
   - 每个字段产出**恰好一个**固定占位格（默认掩码 `0x3f` → `⠿`），
     与字段长度、字段内部是否含缩写完全无关；占位格内部虽记录整个字段
     区间供模块定位，但显示流中只有一格。
4. **不可从格数/路由位置反推长度**：公开格序列长度只取决于公开文字；
   两个公开骨架相同、秘密长度不同的文档产出逐字符相同的公开字形，且
   路由键停止位置（格下标序列）完全相同。路由逐格移动，跨过一个字段
   只消耗一步。
5. **可编辑模块与双向定位**：`BrailleDisplay` 同时维护 `public` 与
   `private` 两个不可变 `View` 快照，每次插入/撤销后整体重建（映射是
   派生数据，不存在增量失配）。`setMode` 只切换活动视图，不重建文档。
   - 格 → 原文区间：`view.cellToRange(i)` / `display.cellToRange(i, mode)`
   - 原文区间 → 格：`view.rangeToCells(s, e)` / `display.rangeToCells(s,e,mode)`
   - 原文偏移 → 格：`view.offsetToCell(o)` / `display.offsetToCell(o, mode)`
   - 缩写格组的所有格共享同一模式跨度；对该跨度（或其相交区间）查询会
     返回整个缩写格组。字段内部任意偏移在公开视图都解析到唯一占位格。
6. **路由键语义**：`view.route(i)` / `display.routeCell(i, mode)` /
   `display.pressRouteKey(i)` 返回路由选择：
   - 占位格 → `{ type:'field', select:'whole-field', fieldId, range:{start,end} }`
     ——**只能选中整个字段**，不提供字段内子区间；
   - 普通格 → `{ type:'text', select:'span', range, cellKind, pattern }`。
   - `moveRoute(index, delta)` 按格步进并夹取到流边界；`routeAll()`
     给出每个格一个路由停止点；`selectField(id)` 直接取某字段占位格。
7. **编辑与撤销**：`insertText(offset, chunk)` 作为一笔编辑压入快照栈，
   插入时按半开边界约定调整字段区间（在字段起点/终点边界插入的字符算
   字段外；严格插入字段内部则字段末端增长），随后重建两个视图与全部
   映射。`undo()` 恰好回退一笔并恢复文本与字段区间；空栈返回
   `{ ok:false, reason:'no-edit-history' }`。

## 公开 API

```js
import {
  BrailleDisplay,        // 可编辑显示模块（推荐入口）
  createBrailleDisplay,   // 工厂，等价 new BrailleDisplay(input)
  View,                   // 投影快照类型（一般通过 display.getView 获得）
  convertToBraille,       // 独立的“行文 + 缩写表 -> 点字格”转换
  AbbreviationTable,      // 缩写表（可复用、可注入自定义标点谓词/字母表）
  PLACEHOLDER_MASK,       // 默认占位掩码 0x3f（⠿）
  glyphForMask, maskFromGlyph, maskFromDots,
  defaultAlphabet, normalizeAlphabet,
  MODE_PUBLIC, MODE_PRIVATE,
} from './index.js';
```

### `new BrailleDisplay(input)`

| 选项 | 类型 | 说明 |
| --- | --- | --- |
| `text` | `string` | 当前行文（默认 `''`） |
| `fields` | `Array<{id,start,end,label?}>` 或 `Array<[start,end]>` | 受保护字段半开区间；id 可省（`field-0`…）；区间必须合法、互不重叠、id 唯一，否则构造抛错 |
| `abbreviations` | `Array<Entry>` 或 `AbbreviationTable` | 缩写表条目 |
| `alphabet` | `object` | 自定义字母表：`{ encode(ch): number[] }` 或 `{ 'a': 0x01, ... }` 字符→掩码/掩码数组映射 |
| `mode` | `'public' \| 'private'` | 初始活动模式，默认 `'public'` |
| `placeholderMask` | `number` | 占位格掩码，默认 `0x3f` |
| `isPunctuation` | `(ch:string)=>boolean` | 自定义标点边界谓词 |

缩写条目形状（三选一提供格内容）：

```js
{ pattern: 'the plan', cells: [0x1e, 0x0f] }      // 掩码数组（0..63）
{ pattern: 'go', braille: '⠗⠓' }                 // Unicode 盲文字符串
{ pattern: 'xyz', text: 'ab' }                     // 替换文本，经字母表编码
```

### 常用方法

```js
display.setMode('private');          // 切换活动模式，返回 display
display.mode;                        // 'public' | 'private'
display.render('public');            // 某视图的盲文字形字符串（默认活动模式）
display.publicView;                  // 公开 View 快照（始终存在、始终最新）
display.privateView;                 // 私密 View 快照
display.activeView;                  // 当前模式 View
display.getView('public');           // 按名取视图

display.cellToRange(3, 'public');    // 格下标 -> { start, end }
display.rangeToCells(6, 10, 'public'); // 原文区间 -> 格下标数组
display.offsetToCell(7, 'public');   // 原文偏移 -> 格下标

display.routeCell(3, 'public');      // 某格上的路由键选择
display.pressRouteKey(3);            // 对活动视图的等价入口
display.moveRoute(1, +1, 'public');  // 步进路由（夹取边界）
display.routeAll('public');          // 全部路由停止点
display.selectField('phone');        // 按字段 id 选中整个字段

display.insertText(21, 'Z');         // 一笔插入，返回编辑结果（含重建后的 view）
display.insert(21, 'Z');              // 别名
display.undo();                       // 回退一笔编辑
display.canUndo; display.historyDepth;

display.privacyReport();             // 属主视角审计：每字段占位格下标、displayedCells=1
```

`View` 上的同名方法：`cellAt(i)`、`cellToRange(i)`、`offsetToCell(o)`、
`rangeToCells(s,e)`、`route(i)`、`routeAll()`、`toBraille()`；属性
`cells`（格描述符数组）、`glyphs`、`text`、`mode`、`length`。

格描述符形状：

```js
{
  index: 3,
  mask: 0x3f,
  glyph: '⠿',
  kind: 'placeholder',        // abbreviation | punctuation | space | character | placeholder
  source: { start: 12, end: 20 }, // 指向当前 text 的半开原文区间
  fieldId: 'phone',           // 仅占位格（及私密视图中完全位于字段内的格）
  pattern: 'the plan',        // 仅缩写格
  role: 'first' | 'rest',     // 仅缩写格
}
```

### 独立转换

```js
import { convertToBraille } from './index.js';

const result = convertToBraille('to be, now', [
  { pattern: 'to be', cells: [0x09, 0x01] },
]);
result.cells;   // 格描述符（含 source 区间）
result.glyphs;  // 盲文字形串
result.matches; // [{ pattern, start, end, cellStart, cellEnd }]
```

## 验证范围与实测证据

测试全部使用仓库内合成数据（自造缩写表、ASCII/CJK 标点、多字段区间），
通过 `node:test` + `node:assert/strict` 执行，覆盖：

- **正常场景**：逐字符编码、字母/大写/数字/空格/标点掩码、掩码↔字形 64
  格往返、缩写替换、多种格规格（掩码数组/盲文字符串/替换文本）。
- **题面规则与边界**：最长匹配优先、等长次序、跨词（含空格）匹配、标点
  结束匹配（含模式自身带标点、跨标点失败、自定义标点谓词）、匹配后扫描
  续接、空文本、非法输入抛错。
- **隐私与交错**：每字段恰好一个固定占位格；不同长度秘密产生逐字符相同
  的公开字形与相同路由位置形状；隐私边界截断跨字段缩写（公开不命中、
  私密按原规则命中的对照断言）；多字段 + 标点 + 跨词缩写的端到端会话；
  相邻/非法/重叠/重复字段校验。
- **编辑与双向定位**：切换私密显示后公开视图快照与映射仍可用；在私密
  模式插入字符后两个视图重建且格↔区间往返成立；插入字段内部增长字段、
  插入字段边界的归属约定；`undo` 后文本/字段/字形/映射/路由选择逐格
  还原；多笔编辑逐笔撤销；路由步进夹取、占位格路由只返回整字段选择。
  每个视图都执行了通用不变量检查：每格可由其区间找回且区间查询包含该格、
  每个原文偏移都落在某个覆盖格内、全文区间映射回全部格。

复现实验（本仓库实际执行）：

```bash
$ node --version
v24.15.0
$ node --test tests/*.test.mjs
ℹ tests 36
ℹ pass 36
ℹ fail 0
```

`node examples/quickstart.mjs` 的实测输出展示了：公开字形中两个字段均为
`⠿`（contact 长度 3、phone 长度 8 都只占一格）；phone 占位格路由选择为
`{"type":"field","select":"whole-field","fieldId":"phone","range":{"start":12,"end":20}}`；
切换私密后 `Ada`/`555-0100` 展开为真实格；插入 `Z` 后映射到新格、
撤销后公开字形与映射完全恢复。

**限制（如实记录）**：本实现不连接任何真实盲文终端/账户/网络，不包含也
未运行任何攻击、利用或绕过载荷；盲文点字编码中字母点序为标准映射，标点
与未知字符为确定性合成映射，不声称符合完整 Braille 缩写等级表；题面未
规定具体 API 名称，本仓库以 `index.js` 导出的上述 API 作为公开契约，
并以自带 36 项测试作为行为规格与回归证据。
