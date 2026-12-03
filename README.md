# mask-patch — 多版本消息生产者的局部更新库

零依赖的 Node.js（ESM）库，用模式（schema）描述服务总线消息中的**嵌套记录、互斥分支（oneof）、字符串键映射、只按编号识别的扩展字段**，并基于**路径掩码补丁**做局部更新与补丁合成。

- 运行环境：Node.js `>= 24`（实测 `v24.15.0`），纯 ESM，无第三方依赖，不联网。
- 测试：`node --test tests/*.test.mjs`（或 `npm test`），当前 **65 个断言用例全部通过**。

---

## 1. 题面要求与实现对照

| 题面要求 | 实现位置 | 测试证据 |
| --- | --- | --- |
| 模式描述嵌套记录 | `src/schema.js`（`record.fields`） | `tests/apply.test.mjs` 嵌套深更新/整记录替换 |
| 模式描述互斥分支 | `src/schema.js`（`oneof.branches`）、`src/apply.js` 分支激活/清除 | oneof 切换、整分支替换、显式删旧分支、顺序交错 |
| 模式描述字符串键映射 | `src/schema.js`（`map.value`） | 普通键、含 `.`/`\` 的键、map-of-record 深路径与新建 |
| 只认识编号的扩展字段 | 记录上的数字键 `msg[101]` + 路径段 `#101`；`extensions` 可声明类型，未声明编号按不透明值保留 | 已声明/未声明扩展读写、切换分支后原样带回 |
| 补丁带路径掩码；列入掩码但缺值=删除；显式 `null` 按模式保存 | `applyPatch` 的 `mask` + `values` 约定 | 删除、`null`（nullable）、非空字段 null 拒绝 |
| 更换互斥分支只能清除原分支 | 写入门户分支 B 时引擎清除同一 oneof 的其他分支 | `oneof switch ... clears the old branch only` |
| 其他未知扩展原样带回 | 先 `structuredClone(base)`，只改掩码触及路径 | `all unknown extensions survive ... verbatim` |
| 一次补丁内父子路径并列 → 整笔拒绝 | `analyzeMask` 的前缀检测 → `PARENT_CHILD` | 两种顺序、多种形态共 5 组补丁 |
| 键转义后重名 → 整笔拒绝 | 解析为规范段序列后按规范键去重 → `KEY_COLLISION` | 括号拼写 vs 转义拼写互证 |
| 补丁合成：一次应用 == 按次序应用两次 | `composePatches`（静态折叠）、`composePatchesForBase`/`diffMessages`（基于已知消息的精确合成） | 手写折叠用例 + 500+120+120 组随机差分 |
| 需要先看到旧分支的情况可保留两步 | `composePatchesForBase` 重放两步并合成精确补丁；也可直接两次 `applyPatch` | `composePatchesForBase gives an exact one-shot patch for branch interleaving` |

---

## 2. 快速上手

```js
import { defineSchema, applyPatch, composePatches } from './src/index.js';

const schema = defineSchema({
  name: 'OrderEvent',
  fields: {
    eventId: { type: 'string' },
    version: { type: 'number' },
    remark: { type: 'string', nullable: true },          // 显式 null 合法
    customer: {
      type: 'record',
      fields: { name: { type: 'string' },
                address: { type: 'record', fields: { city: { type: 'string' } } } },
    },
    labels: { type: 'map', value: { type: 'string' } },  // 任意字符串键
    payload: {
      type: 'oneof',
      branches: {
        text:  { fields: { content: { type: 'string' } } },
        image: { fields: { url: { type: 'string' }, width: { type: 'number' } } },
      },
    },
  },
  extensions: { 101: { type: 'string' } }, // 可选：给编号扩展声明类型
});

const message = {
  eventId: 'evt-1', version: 1, remark: null,
  customer: { name: 'Ada', address: { city: 'Shanghai' } },
  labels: { env: 'prod', 'a.b': 'old' },
  payload: { text: { content: 'hello' } },
  101: 'ext', 999: { unknown: true }, // 999 未声明：未知编号扩展，原样保留
};

// 补丁：mask 列出所有触及路径；values 以“完全一致的路径字符串”为键。
// 地图键 "a.b" 用转义段 String.raw`labels.a\.b` 表示；
// 等价的括号写法是 'labels["a.b"]'（两种拼写绝不能出现在同一张 mask 中）。
const dotKeyPath = String.raw`labels.a\.b`;
const patch = {
  mask: [
    'version', 'remark',
    'customer.address.city',
    dotKeyPath,
    'payload.image.url',              // 切到 image 分支：旧 text 分支被清除
    'payload.image.width',
    '#101',                           // 编号扩展 101
  ],
  values: {
    version: 2,
    remark: null,                     // 显式空值：按 schema 保存为 null
    'customer.address.city': 'Beijing',
    [dotKeyPath]: 'new',
    'payload.image.url': 'https://img/x.png',
    'payload.image.width': 800,
    '#101': 'updated',
    // 注意：mask 中列出但 values 没有自身键的路径（本例没有）表示删除。
  },
};

const next = applyPatch(message, patch, schema); // 纯函数：message 不被修改
console.log(next.payload); // { image: { url: '...', width: 800 } }
console.log(next[999]);    // { unknown: true } —— 未知扩展原样带回

// 合成两个补丁：对同一消息，应用合成补丁一次 ≡ 依次应用 p1、p2。
const composed = composePatches(
  { mask: ['version'], values: { version: 3 } },
  { mask: ['version'], values: { version: 4 } },
  schema,
);
applyPatch(message, composed, schema).version; // 4
```

> 可运行的完整端到端示例见 [`examples/quickstart.mjs`](examples/quickstart.mjs)：`node examples/quickstart.mjs`。

---

## 3. 公开 API

### 3.1 `defineSchema(definition)` → `{ name, root }`

`definition` 结构：

```js
defineSchema({
  name: '可选的模式名',
  fields: {
    // 标量
    a: { type: 'string' },                 // 'string' | 'number' | 'boolean'
    b: { type: 'number', nullable: true },  // 显式 null 仅在 nullable:true 时合法
    c: { type: 'string', enum: ['x', 'y'] },
    // 嵌套记录（也可写 kind: 'record'，或直接 { fields: {...} }）
    d: { type: 'record', fields: { ... }, extensions: { 201: { type: 'string' } } },
    // 字符串键映射
    e: { type: 'map', value: { type: 'number' } },
    // 互斥分支：每个分支必须是记录
    f: { type: 'oneof', branches: {
      branchA: { fields: { ... } },
      branchB: { fields: { ... } },
    } },
  },
  extensions: { 101: { type: 'string' } }, // 根记录的编号扩展（可选）
});
```

消息的内存约定（均为普通 JSON 可序列化对象）：

- **记录**：普通对象，键为模式字段名。
- **映射**：普通对象，键为任意字符串（可为空串、含 `.`/`\`/空格等），值符合 `value` 模式。
- **互斥分支**：oneof 节点是普通对象，**至多含一个**分支名键，值为该分支记录，例如 `{ payload: { text: { content: 'hi' } } }`。
- **编号扩展**：记录上的整数数字键，如 `message[101]`（对象键实际为 `"101"`）。模式 `extensions` 可按编号声明类型；未声明编号视为不透明 `any`，读写均接受且在补丁应用时随克隆原样保留。

### 3.2 `applyPatch(base, patch, schema)` → 新消息

纯函数：内部 `structuredClone(base)`，**不修改** `base` 与 `patch`；任何校验失败都抛出 `PatchError`，不会返回半成品。

`patch` 格式：

```ts
type Patch = {
  mask: string[];                          // 编码后的路径字符串，所有触及地址
  values?: Record<string, unknown>;        // 键必须与 mask 中的某条字符串完全一致
};
```

取值规则（关键）：

1. 对每条 mask 路径 `p`，若 `values` **没有自有键** `p` → **删除**该地址（`delete`）。
2. 若 `values[p] === null` → **显式空值**：目标模式节点 `nullable: true` 时保存 `null`，否则整笔 `SCHEMA_VIOLATION` 拒绝。
3. 其他值按目标模式做类型/枚举/结构校验后写入（写入值会被克隆）。
4. `values` 中出现 mask 未列出的键 → `VALUE_WITHOUT_MASK` 拒绝。
5. mask 为空数组是合法恒等补丁（返回 base 的深拷贝）。

执行顺序：严格按 `mask` 数组顺序执行。普通不相交路径之间顺序无关；oneof 分支写入有跨路径副作用（见 4.3），因此顺序是语义的一部分。

### 3.3 路径语法（`src/path.js`）

路径是点分段序列，内部规范段为 `{ t:'n', n:string }`（字段/映射键/分支名）或 `{ t:'x', n:number }`（编号扩展）。

- 普通标识符：`customer.name`、`payload.text.content`。
- 转义段（规范编码器 `encodePath` 使用的形式）：反斜杠转义下一个字符，支持 `\.`（键含点）、`\\`（键含反斜杠）、`\[` `\]`、`\#`（键文本形似 `#123` 时避免被识别为扩展段）。例：键 `a.b` → `labels.a\.b`；键 `back\slash` → `labels.back\\slash`。
- 括号写法：`labels["a.b"]`，括号内为 JSON 字符串（支持 `\"`、`\\`、`\uXXXX`），与转义写法等价。
- 编号扩展：`#101`（根级）、`customer.#201`（嵌套记录上的 201 号扩展）。
- 空字符串键用 `[""]` 表示。

工具函数：`parsePath(str) → Seg[]`、`encodePath(segs) → str`（可逆，覆盖任意字符串键）、`canonicalKey(segs)`、`analyzeMask(mask)`（解析+冲突分析）。

### 3.4 拒绝码（`PatchError.code`，导出 `ERROR_CODES`）

| code | 触发条件 |
| --- | --- |
| `PATCH_NOT_OBJECT` / `MASK_NOT_ARRAY` / `MASK_PATH_NOT_STRING` / `VALUES_NOT_OBJECT` / `VALUE_WITHOUT_MASK` | 补丁信封形状错误 |
| `PATH_EMPTY` / `PATH_SYNTAX` | 空路径或路径词法错误（含坏转义、坏括号） |
| `PATH_DUPLICATE` | 同一 mask 字符串出现两次 |
| `KEY_COLLISION` | 不同拼写（如括号 vs 转义）规范化到同一地址 —— “键转义后重名” |
| `PARENT_CHILD` | mask 中存在一对祖先/后代路径（含 `a` 与 `a.b`、`payload` 与 `payload.text.x`、映射本身与映射条目等） |
| `PATH_UNKNOWN` / `PATH_TOO_DEEP` | 路径在模式中不可寻址（未知字段/分支、标量继续下钻、扩展段用于 map） |
| `SCHEMA_VIOLATION` | 值类型/枚举/可空性/记录结构/oneof 多分支不符，或 schema 缺失 |
| `BASE_INVALID` | base 不是普通记录对象（`null`/`undefined` 视为空消息） |
| `COMPOSE_INVALID_PATCH` | 合成接口收到非对象补丁 |

`PatchError` 还带 `path`、`index`、`details` 元数据，便于接收端记录拒绝原因。

### 3.5 补丁合成

```js
import { composePatches, composePatchesForBase, diffMessages } from './src/index.js';

// (a) 静态合成：不依赖具体消息，返回一个合法的单一补丁
const c = composePatches(firstPatch, secondPatch, schema);
// 语义：按先后顺序折叠操作——
//   同一路径：后操作覆盖（set/set 取后者；set→del 为删除；del→set 为写入；del→del 为删除）；
//   跨补丁的祖先/后代重叠：把后操作按同一套 schema 行走折叠进祖先的具体值；
//   输出 mask 为规范、无父子、无重名的反链，顺序反映最新事件位置。

// (b) 基于已知消息的精确合成（需要“看到旧分支”时使用）
const exact = composePatchesForBase(firstPatch, secondPatch, baseMessage, schema);
// 内部：mid = applyPatch(base, first)；final = applyPatch(mid, second)；
//       exact = diffMessages(base, final, schema)
// 保证 applyPatch(base, exact, schema) 与依次应用两次 deepEqual。

// (c) 结构 diff / 补丁综合原语
const d = diffMessages(beforeMessage, afterMessage, schema); // 叶子级、无冲突 mask
```

**合成等价性的边界（与题面许可一致）**：静态 `composePatches` 覆盖路径代数的全部折叠（标量/记录/映射/编号扩展的同址覆盖与祖先后代折叠）以及不依赖旧分支状态的 oneof 顺序切换；随机差分（见第 5 节）验证了 500 组纯写叶子补丁与 120 组全特性混合补丁在多个基消息上的 `一次应用 ≡ 两次次序应用`。当两段补丁的分支激活/清除交错使得结果依赖**当前活动分支**（或深层写建立的中间容器骨架）时，按题面允许保留两步：直接两次 `applyPatch`，或使用 `composePatchesForBase` 得到绑定该消息的精确单补丁。

---

## 4. 关键语义细则

### 4.1 删除 vs 显式 null

- mask 路径在 `values` 中缺键 = 删除该地址（幂等：地址本就不存在时不报错）。
- `values[p] = null` 是一个**值**：仅当模式节点 `nullable: true`（或不透明 `any`）时落为 `null` 并保留该自有键；否则整笔拒绝。
- 例：`{ mask:['remark'], values:{ remark:null } }` 得到 `remark === null` 且 `Object.hasOwn(msg,'remark') === true`；`{ mask:['remark'] }` 后该键不存在。

### 4.2 冲突即整笔拒绝（先校验、后产生结果）

`analyzeMask` 在任何写入前完成词法解析、精确重复、规范重名、父子前缀四类检查；随后 `resolvePath` 对每条路径做模式寻址预检；应用阶段的数值校验只发生在被丢弃的克隆上。因此拒绝时调用方消息与补丁均保持原样。

### 4.3 互斥分支切换

oneof 节点以“分支名键 → 分支记录”表示。对分支 B 的**写入**（写分支根或其任意后代）会在该操作完成后清除同一 oneof 节点内的其他分支键——即“更换互斥分支只能清除原分支”。补丁内多条路径按 mask 顺序执行，若同一补丁触及多个分支，按顺序最后写入的分支成为活动分支（确定性的 last-write-wins）。删除分支根（`payload.text` 缺值）清除该分支，oneof 节点保留为 `{}`；删除分支内叶子只移除该叶子，分支记录保留。

### 4.4 未知扩展与多版本生产者

- 基消息中所有未被掩码触及的属性都随深克隆保留，包括未在模式中声明的**编号扩展**（数字键，值为任意 JSON 数据）。
- 切换分支只会清除被切换离开的分支子树内部的数据；根记录与其他记录上的编号扩展、其他字段、其他映射/记录均原样带回（测试以 `deepEqual` 断言含 `[1,'x',{keep:true}]` 的不透明扩展）。
- 补丁只能寻址模式已知命名字段与 `#编号` 扩展段；基消息里的未知**命名**字段同样会被克隆保留，但不参与掩码寻址（本库承诺的扩展机制是编号字段，符合题面“只认识编号的扩展字段”）。

### 4.5 不可变性

`applyPatch` 与合成接口均不修改入参；写入结果中的值来自 `structuredClone`；使用 `Object.defineProperty` 落键，`__proto__` 等特殊键也作为普通自有数据属性处理。

---

## 5. 运行与验证范围（实测记录）

### 5.1 运行方法

```bash
node --version          # v24.15.0（本机实测）
node --test tests/*.test.mjs
# 或
npm test
# 单文件
node --test tests/apply.test.mjs
# 端到端示例
node examples/quickstart.mjs
```

无依赖安装步骤（不执行 `npm install`，库本身不 `import` 任何第三方包）。

### 5.2 实测结果

最终一次全量运行：

```
$ node --test tests/*.test.mjs
ℹ tests 65
ℹ pass 65
ℹ fail 0
ℹ duration_ms 132.4
```

`node --check` 对 `src/*.js` 全部通过；`node examples/quickstart.mjs` 正常输出（分支切换结果、转义键、扩展保留、`PARENT_CHILD`、合成等价 `true`、base-aware 合成 mask `['payload']`）。

### 5.3 测试清单（全部使用本地合成数据，`tests/fixtures.js` 集中构造模式与消息）

- `tests/path.test.mjs`（15）：标识符/扩展段解析、点与反斜杠转义、括号拼写、任意键往返（含空串、`[`、`#101`）、坏路径、精确重复、转义重名碰撞（两个方向）、父子前缀（两个方向）、非数组/非字符串、不同转义键不碰撞。
- `tests/apply.test.mjs`（35）：标量写/删、纯函数与基消息不变性、删除 vs 显式 null、非空 null 拒绝、类型/枚举校验、嵌套记录深改/整替换/深删、未知字段拒绝、普通与转义/括号映射键、map-of-record 深路径与新建、映射值校验、已声明/未声明编号扩展读写与类型校验、**扩展在无关更新与分支切换后逐字保留**、oneof 三种切换表达、删分支根/删分支内叶子、同补丁多分支顺序、旧分支交错复活、5 组父子拒绝、碰撞/重复/语法/寻址错误码、信封校验、原子性、null base、空 mask、值克隆隔离、幂等删除、oneof 双分支拒绝、记录内数字键按扩展处理。
- `tests/compose.test.mjs`（15）：同址 last-write、祖先整记录 SET 与后代深改折叠、祖先 DEL+后代 SET 重建、后代写被后到祖先整写覆盖、祖先 SET+后代 DEL 折叠、转义键重叠、扩展重叠、连续 oneof 切换合成、两次连续换分支；`diffMessages` 往返；`composePatchesForBase` 对分支交错的精确性；**确定性随机差分**：
  - 500 组 SET-only 叶子补丁 × 3 种基消息：`apply(base, compose(p1,p2))` 与两次次序应用 `deepEqual`；
  - 120 组全特性随机补丁（含分支根/整 oneof/整 customer/删除/编号扩展）经 `composePatchesForBase` 与两次应用 `deepEqual`，并验证 `diffMessages` 往返；
  - 120 组混合删除叶子补丁在完整夹具基消息上的静态合成等价；
  - 无 schema 的通用树折叠；以及题面“旧分支”交错场景的两步/base-aware 行为断言。

随机数使用固定种子（`mulberry32`），失败可复现。所有断言均由 `node:test` + `node:assert/strict` 实际执行；本说明中的数字来自上述真实运行，未执行的场景不会被记为通过。

---

## 6. 目录结构

```
workspace/
├── package.json            # type: module；npm test = node --test tests/*.test.mjs；零依赖
├── README.md
├── examples/
│   └── quickstart.mjs      # 可运行端到端演示
├── src/
│   ├── index.js            # 公开 API 出口
│   ├── errors.js          # PatchError 与 ERROR_CODES
│   ├── path.js             # 路径词法/规范段/转义编码/冲突分析
│   ├── schema.js          # defineSchema、规范化、路径寻址、值校验、diff 用比较
│   ├── apply.js           # applyPatch 引擎（有序执行、oneof 激活、克隆）
│   └── compose.js         # composePatches / composePatchesForBase / diffMessages
└── tests/
    ├── fixtures.js        # 共享合成模式、消息与补丁构造器
    ├── path.test.mjs
    ├── apply.test.mjs
    └── compose.test.mjs
```

## 7. 非目标与安全说明

- 本库只实现题面规定的防御性补丁判断与数据变换，不包含任何网络访问、凭据读取、依赖安装或攻击/利用载荷。
- 不做 wire 格式（Protobuf/JSON 序列化）编码；扩展字段以 JS 数字键 + 不透明 JSON 值建模，“原样带回”指内容深相等。
- 模式校验针对补丁写入值与掩码路径；`applyPatch` 不强制对整个基消息做全量模式校验（基消息可能来自更新版本生产者），如需可自行调用 `validateValue(schema.root, message)`（`src/schema.js` 导出的内部能力，经 `defineSchema` 规范化节点使用）。
