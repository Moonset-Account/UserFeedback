# stream-tree-query

一个面向**有序流式节点事件**的树查询模块。采集算子依次产生开节点、文本、闭节点事件，
本模块让调用方按 **祖先条件、紧邻前兄弟条件、直接子节点存在性** 组合选择节点，并保证
输出始终是稳定的**文档顺序**。

- 纯 ESM，零依赖，仅使用 Node.js 内置能力。
- 运行环境：Node.js 24（在 24.15.0 上验证）。

## 事件模型

事件是普通对象，按文档顺序到达：

| 事件 | 形状 | 说明 |
| --- | --- | --- |
| 开节点 | `{ type: 'open', name, attrs? }` | `name` 为非空字符串，`attrs` 为普通对象 |
| 文本 | `{ type: 'text', value }` | `value` 为字符串；不影响元素结构与兄弟邻接 |
| 闭节点 | `{ type: 'close', name? }` | `name` 可省略；提供时必须与当前打开节点一致 |

## 决策时机与“不得超越”不变量

- **不依赖后代的条件**（自身、祖先、紧邻前兄弟）在节点**打开时**即可决定。
- **子节点存在性 `hasChild`** 只有在节点**闭合后**才能确定，因此这类节点在闭合前保持
  **待定（pending）**。
- 所有节点按打开顺序进入一个有序队列。输出只从队首释放：只要队首仍待定，即便其后的节点
  已经确定命中，也**不能超越**队首提前输出。内层节点可能先闭合、先确定，但必须等外层待定
  节点闭合后，再按文档顺序统一释放。
- 当**根节点闭合**、队列清空后，模块释放保留的已决上下文（节点帧与自增 id 复位），处理器
  可直接处理下一棵树。

## 公开 API

模块入口：`src/stream-query.mjs`

### `createStreamQuery(selector)`

创建一个流式查询处理器，返回：

- `process(event | events)`：喂入单个事件或事件数组，返回**本批次**新可释放的命中节点快照
  （扁平数组，文档顺序）。之前返回过的快照不会重复。
- `save()`：返回一个**可 JSON 序列化**的普通游标对象，不含任何选择器逻辑。
- `load(cursor)`：用游标恢复处理器状态（恢复时仍需向 `createStreamQuery` 传入相同选择器），
  返回处理器自身；非法游标抛出 `StreamQueryError`。
- `state`：`{ openDepth, pending, nextId }` 只读状态，便于测试与观测。

### `queryStream(selector, events)`

便捷方法：一次性处理整段事件流，返回全部命中节点（文档顺序）。

### `ABSENT`

符号哨兵，用于 `prevSibling`，表示“该元素必须没有紧邻前兄弟”（即其父的第一个元素子节点，
根节点同样满足）。

### `StreamQueryError`

非法选择器、畸形事件、开闭不匹配、非法游标时抛出。

## 选择器形状

选择器可以是字符串（等价于 `{ name }`）或对象，字段均可组合、全部可选：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `name` | `string` | 节点名相等 |
| `attrs` | `object` | 每个键值都要与节点 attrs 相等 |
| `self` | 函数 \| 描述符 | 作用于节点自身的谓词 |
| `ancestor` | 函数 \| 描述符 | 任一打开的祖先满足即可 |
| `prevSibling` | 函数 \| 描述符 \| `ABSENT` | 紧邻的前一个**元素**兄弟（文本不计） |
| `hasChild` | 函数 \| 描述符 | 至少一个直接**元素**子节点满足 |

描述符对象形如 `{ name?, attrs? }`；函数谓词接收节点快照：

```ts
type NodeSnapshot = { id: number; name: string; attrs: object; depth: number };
```

`id` 为本次文档内单调递增的打开顺序编号，`depth` 以根为 0。

## 用法示例

```js
import { createStreamQuery, queryStream, ABSENT } from './src/stream-query.mjs';

// 一次完成
const hits = queryStream(
  { name: 'item', ancestor: { name: 'root' }, hasChild: { name: 'b' } },
  events,
);

// 分块 + 游标续跑（分块可停在任意两个事件之间）
const processor = createStreamQuery({ name: 'b', prevSibling: ABSENT });
const first = processor.process(events.slice(0, 10));
const cursor = processor.save();           // 可 JSON.stringify 持久化

const resumed = createStreamQuery({ name: 'b', prevSibling: ABSENT });
resumed.load(cursor);                      // 相同选择器 + 保存的游标
const rest = resumed.process(events.slice(10));
const all = [...first, ...rest];           // 与一次完成的结果完全一致
```

## 运行方法

```bash
node --test tests/*.test.mjs
# 或
npm test
```

## 验证范围

全部使用**本地合成数据**，不接触真实账户、设备或外部系统，不包含任何攻击/利用/绕过内容。
`tests/stream-query.test.mjs` 覆盖：

1. 纯名称选择器的稳定文档顺序（id 严格递增）。
2. `attrs` 简写、描述符对象与函数谓词。
3. 祖先条件沿打开祖先链匹配。
4. 紧邻前兄弟：描述符匹配、`ABSENT`、连续同名兄弟。
5. 文本事件不计为兄弟、不扰乱邻接与顺序。
6. `hasChild` 在闭节点时决定，并与祖先等条件组合；嵌套命中场景。
7. **核心不变量**：先打开的待定节点不被后来确定的命中超越——内层先闭合确定，外层仍待定，
   最终按文档顺序输出。
8. 被拒绝的待定队首不会永久阻塞其后条目，队列按序排空。
9. 在样本的**每一个事件边界**切分，分块（经 JSON 游标续跑）与一次完成的输出逐一相等；
   同时覆盖逐事件喂入。
10. 多轮续跑中游标经 JSON 往返后状态保持。
11. 40 棵确定性随机合成树、6 类选择器、随机步长分块的模糊对照，断言任意分块恒等于一次完成，
    且输出 id 始终严格递增。
12. 根闭合释放上下文（深度/待决归零、id 复位）后可处理第二棵树。
13. 快照形状、空输入/无命中、畸形事件与开闭不匹配、非法游标的防御性报错。

### 样本结构

测试样本同时包含**嵌套同名匹配**与**连续同名兄弟**：

```
root
├─ item#1
│  ├─ item#2          嵌套同名
│  │  └─ b
│  └─ b
├─ item#5            ┐ 连续同名兄弟
│  └─ item#6         │   （item#1 / item#5 / item#8）
│     └─ b           ┘
└─ item#8
   └─ b
```

## 限制与取舍

- 游标只保存数据状态，不保存选择器；恢复时需重新传入相同选择器（函数谓词本就无法序列化）。
- 节点帧在根闭合前保留，以便待定祖先在子节点命中后决策；根闭合即整体释放。
- `hasChild` 仅判定直接**元素**子节点，文本节点不参与。
