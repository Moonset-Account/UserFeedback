# 协同编辑序列中间件（稳定字符编号 + 父锚点 DFS + 按作者撤销/恢复）

一个零依赖的 Node.js（在 **Node.js v24.15.0** 实测）序列中间件，实现题面要求的全部语义：

- 每个字符拥有**全局稳定字符编号** `<操作编号>#<序号>`，锚点与删除目标都引用稳定字符编号；
- 插入操作携带**父锚点**与**可全序比较的操作编号** `<作者>:<作者内序号>`；同一锚点下的子项按操作编号升序、深度优先（前序）展开；
- 删除针对具体字符，多个作者可同时删除同一字符；
- 撤销某次插入只让**该插入产生的字符不可见**，后来以这些字符为锚插入的字符仍在原树位置参与展开；
- 撤销某次删除**只移除那次删除的作用**：同一字符若仍被其他有效删除覆盖，依旧不可见；
- 撤销/恢复（redo）本身也是带编号的操作，且都**引用原操作**；同一作者对同一原操作的若干 undo/redo，以其作者序号最大者为最新意图（支持反复切换、乱序到达）；
- 输入乱序时按依赖暂存（锚点字符 / 被引用原操作），依赖齐备后自动排空；同一操作集合在任意投递顺序下，各副本得到**相同文本与相同可见字符编号**。

仅使用 Node 内置能力（`node:test`、`node:assert`、`structuredClone`），无第三方依赖、无网络代码。

---

## 运行方法

```bash
# 题面指定的验证命令（在本仓库根目录执行）
node --test tests/*.test.mjs

# 等价的 npm 脚本（沙箱中 npm 可能需要授权；直接用上面的 node 命令即可）
npm test

# 运行端到端叙事演示（本地合成数据，打印关键场景的文本/编号/树/缓冲过程）
node examples/narrative.mjs
```

实测结果（Node `v24.15.0`，macOS）：

```
ℹ tests 43
ℹ pass 43
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms ~260
```

---

## 核心语义（实现与测试共同锁定的约定）

### 1. 编号与全序

| 标识 | 格式 | 例子 |
| --- | --- | --- |
| 操作编号 `opId` | `<author>:<seq>` | `alice:3` |
| 稳定字符编号 `charId` | `<opId>#<code-point-index>` | `alice:3#1` |

- `author` 为 `[A-Za-z0-9_-]{1,32}`，每个编辑客户端使用唯一作者 id；
- `seq` 为正整数，**同一作者每 mint 一个操作（insert/delete/undo/redo）就单调 +1**；
- 全序比较器 `compareOpId(a, b)`：先按作者 id 字典序升序，作者相同再按 `seq` 数值升序。
  这是中间件定义的确定性全序策略（题面只要求“可全序比较”），所有副本使用同一比较器，故排序与投递顺序无关。
- 字符索引按 **code point**（`Array.from(text)`）计算，emoji 等多码元字符算一个稳定字符。

### 2. 树与 DFS 展开

- 虚拟根锚点 `ROOT_ANCHOR = null` 表示文档顶层；
- 每个插入操作的每个字符都是一个树节点；该操作的全部字符以 `op.anchor`（某个 `charId` 或 `null`）为父锚点，在同一父节点的子列表中按 `(compareOpId(opId), index)` 排序——同一插入的字符形成下标连续的有序块；
- 渲染为**深度优先前序**：先输出当前节点自身字符，再依次递归展开排序后的子树；
- **不可见节点只跳过自身输出，仍然遍历其子树**。因此被撤销插入的字符即使隐藏，锚定在它上面的后续插入仍在该子树槽位中输出（见 `tests/undo-insert.test.mjs` 的 `XC` 场景）。

### 3. 可见性 = 插入有效性 × 删除效应组合

字符 `c` 当前可见当且仅当：

1. 创建 `c` 的插入操作处于**有效**状态（其最新 undo/redo 意图不是 `undo`）；且
2. 没有任何一个**有效删除操作**以 `c` 为目标。

每个删除操作独立记录“删除了哪些字符”；撤销删除 `D` 只是把 `D` 的效应关闭，不会触碰其他删除：

- 若字符同时被 Alice 的 `D1` 与 Bob 的 `D2` 删除，Alice 撤销 `D1` 后，因 `D2` 仍有效，字符保持隐藏；Bob 也撤销 `D2` 后字符才恢复（`tests/undo-delete.test.mjs`）。

### 4. 撤销 / 恢复与“作者最新意图”

undo/redo 是元操作：

```json
{ "kind": "undo", "id": "alice:3", "author": "alice", "seq": 3, "target": "alice:1" }
{ "kind": "redo", "id": "alice:4", "author": "alice", "seq": 4, "target": "alice:1" }
```

- `target` 始终引用**原业务操作**（insert 或 delete），undo 与 redo 都如此；
- 对每个被引用的原操作，取所有指向它的元操作中 **`seq` 最大**者的 `kind` 作为当前意图：`undo` → 原操作效应被抑制；`redo` 或无元操作 → 有效；
- 因而 undo→redo→undo 反复切换、以及元操作乱序到达（redo 先于 undo）都能收敛到同一状态；
- 本地 API 只允许撤销/恢复**本作者创建**的操作； intake 层还会校验元操作作者与目标操作作者一致（题面“每个人撤销自己的某次改动”的防御性判断）。

### 5. 乱序暂存与依赖

`applyOp(op)` 的依赖判定：

- `insert`：`anchor` 为 `null` 或对应 `charId` 已由某个已应用插入创建（**只要求存在，不要求可见**——被撤销的字符仍是合法锚点）；
- `delete`：`targets` 中每个 `charId` 都已存在；
- `undo`/`redo`：`target` 是已应用的 insert/delete 操作。

依赖不齐时操作进入 `pending` 并返回 `{ status: 'buffered', missing }`；每次新操作摄入后执行固定点排空（`flush()` 亦可显式触发）。重复 opId 幂等返回 `duplicate`；同 id 不同载荷抛冲突错误；形态非法抛 `TypeError/Error`。

渲染是对“已应用操作集合”的纯折叠（`buildModel(ops)`），不依赖摄入顺序，所以完整操作集合以任意排列送达，最终文本与编号完全一致。

### 6. 两类“编号”

- **稳定字符编号 `id`**：`<opId>#<index>`，终身不变，撤销/恢复不重建字符；
- **可见字符序号 `no`**：当前渲染文本中从 1 开始的位置号，由确定性 DFS 顺序算出，所有副本一致。`getVisibleChars()` 同时返回二者，收敛测试逐字符比对 `[no, id, value]`。

---

## 公开 API

包入口（`package.json` 的 `main`/`exports` 指向根 `index.js`，也可直接 `import ... from './src/index.js'`）：

```js
import {
  SequenceMiddleware,   // 有状态中间件（作者本地签发 + 远程摄入 + 查询）
  buildModel,           // 纯函数：ops -> { nodes, buckets, visibility, visible, text, intent, ... }
  resolveIntent,        // 纯函数：ops -> Map<targetOpId, 'undo'|'redo'>
  compareOpId,          // 操作编号全序比较器
  makeOpId, parseOpId,  // 操作编号构造/解析
  makeCharId, parseCharId,
  ROOT_ANCHOR,          // null
  normalizeOp,           // 线上操作校验 + 规范化（返回 detached 对象）
} from './index.js';
```

### `new SequenceMiddleware({ author })`

创建一个副本。`author` 为本副本的签发作者（默认 `'local'`，需匹配 `[A-Za-z0-9_-]{1,32}`）。每个协作客户端使用唯一 author id。

### 本地签发（返回的操作对象均为深拷贝）

| 方法 | 说明 |
| --- | --- |
| `insert(text, anchor?)` | 在 `anchor`（charId，默认 `null`=根）处插入字符串；也支持 `insert({ text, anchor })`。返回 insert op |
| `insertAfter(charId, text)` | 语义化别名：在某稳定字符之后插入 |
| `append(text)` | 便利方法：锚定当前最后一个可见字符（空文档用根），等价于在可见文本末尾追加 |
| `delete(charIdOrArray)` | 删除一个或多个具体字符；返回 delete op（多作者可删同一字符） |
| `undo(targetOpId)` | 为本作者的某个 insert/delete 签发 undo 元操作（编号递增、引用原操作） |
| `redo(targetOpId)` | 为本作者已撤销的操作签发 redo 元操作（同样引用原操作） |

本地签发前会做与远程一致的校验：空文本、未知锚点/目标、跨作者撤销等都会抛错。

### 复制摄入

| 方法 / 返回 | 说明 |
| --- | --- |
| `applyOp(op)` | 摄入一条操作。返回 `{ status:'applied', id, drained }` / `{ status:'buffered', id, missing[] }` / `{ status:'duplicate', id }`；非法或同 id 冲突抛异常 |
| `flush()` | 重试全部暂存操作，返回本次排空数量 |
| `getPendingCount()` / `getPendingIds()` | 暂存队列观察 |
| `exportOps()` | 导出已应用操作日志（深拷贝数组），用于传输/持久化 |
| `toJSON()` | `{ format:'collab-sequence-middleware/v1', author, seq, ops }` 快照 |
| `SequenceMiddleware.fromSnapshot(jsonOrString, { author? })` | 从快照恢复，并把本地序号推进到日志中本作者最大 seq 之后，避免继续签发时撞 id |

传输层不在本包范围内：协作服务只需把 `exportOps()` 的操作通过任意可靠/不可靠通道发给其他副本，对端调用 `applyOp` 即可（重复、乱序均可）。

### 查询

| 方法 | 返回 |
| --- | --- |
| `getText()` | 当前可见文本字符串 |
| `getVisibleChars()` | `[{ no, id, opId, author, index, value }]`，按 DFS 顺序；`no` 为 1-based 可见编号，`id` 为稳定字符编号 |
| `getVisibleNumbering()` | `Map<charId, no>`（仅可见字符） |
| `getChar(charId)` | 任意字符节点（含隐藏）`{ id, opId, author, seq, index, value, parent }` 或 `undefined` |
| `getTree()` | 嵌套 DFS 树 `[{ id, value, opId, author, index, parent, visible, children }]`，便于调试/渲染 |
| `getIntent(targetOpId)` | `'undo'` / `'redo'` / `null`（无元操作） |
| `getOperations()` | 已应用操作日志的深拷贝 |
| `render()` | 纯折叠模型（`buildModel` 的结果） |

### 最小多副本 + 乱序示例

```js
import { SequenceMiddleware } from './index.js';

const alice = new SequenceMiddleware({ author: 'alice' });
const op = alice.insert('Hello');                 // alice:1, char alice:1#0..#4
const bob = new SequenceMiddleware({ author: 'bob' });

// 模拟乱序：先把一条“依赖 alice:1#4”的 bob 插入发给 bob（会被暂存）
const bobOp = (() => {
  const b = new SequenceMiddleware({ author: 'bob' });
  for (const o of alice.exportOps()) b.applyOp(o);
  return b.insert(' world', `${op.id}#4`);
})();
bob.applyOp(bobOp);          // 此时 bob 还没收到 alice:1 -> buffered
for (const o of alice.exportOps()) bob.applyOp(o); // 依赖齐备 -> 自动排空
console.log(bob.getText());  // "Hello world"
```

---

## 测试与验证范围

测试全部位于 `tests/`，运行 `node --test tests/*.test.mjs` 即执行全部 `*.test.mjs`（`helpers.mjs` 是共享合成数据工具，不会被当作测试文件）。共 **43 个用例，全部通过**，覆盖：

| 文件 | 覆盖的题面要求 |
| --- | --- |
| `tests/ordering.test.mjs`（8） | 全序比较器严格性；charId 构造/解析；稳定编号与 1-based 可见序号；code point（emoji）；同锚点按编号升序且与到达顺序无关；同作者按 seq；多层 DFS 前序（`ADCEB` 手算期望）；多字符插入块连续性 |
| `tests/undo-insert.test.mjs`（5） | 核心场景：撤销 `AB` 插入后锚定在 `B` 上的 `X` 留在 `AB` 槽位、位于顶层 `C` 之前（`ABXC → XC`），树中隐藏节点与后代可见性；深链撤销；redo 恢复**相同**稳定 id 与编号；不相关插入不受影响；undo/redo 自身编号且引用原操作、seq 连续 |
| `tests/undo-delete.test.mjs`（5） | 单删除/撤销/redo 循环；**两作者同时删同一字符**，Alice 撤销自己的删除后 Bob 的删除仍生效，双方都撤销才恢复；一条删除多字符；撤销插入后再撤销删除不会错误复活；删除父字符后锚定后代的位置保持 |
| `tests/intent-buffering.test.mjs`（6） | 元操作乱序（redo seq3 先于 undo seq2、最新 undo seq4 决胜）；undo→redo 循环逆序投递；锚点缺失缓冲与级联排空；整条依赖链逆序投递（峰值暂存 ≥3，最终 `BC`）；删除/元操作依赖缓冲；缓冲期与应用后的重复投递幂等 |
| `tests/convergence.test.mjs`（6） | 7 个随机种子 × 80 步多作者日志，每个日志 1 个因果序参考副本 + 5 个独立随机排列副本，逐字符比对文本与 `[no,id,value]` 签名；完全逆序；全量重复投递；分块乱序 + 显式 flush；快照导出/JSON 字符串导入与 seq 续接；三副本实时风格交叉传播 + 撤销/删除交错的完整状态推演 |
| `tests/api-validation.test.mjs`（10） | 作者 id 校验；两种 insert 调用风格与错误；delete 单 id/数组/非法目标；跨作者撤销被拒、元操作不能作为撤销目标；`applyOp` 全量形状校验、id/author/seq 一致性、同 id 冲突；规范化脱钩与 targets 去重；`append` 端点语义；导出克隆隔离；`getTree` 可见性；`ROOT_ANCHOR` |
| `tests/stress.test.mjs`（3） | 包根入口冒烟；**30 个随机种子 × 70 步 × 3 种排列**的收敛扫描；240 步大会话 + 深度嵌套与大量 toggle 的逐字符一致性 |

合成数据由 `tests/helpers.mjs` 的确定性 PRNG（mulberry32，固定种子）生成：在一个内存总线上让 alice/bob/carol 三个副本按因果顺序互相广播，动作加权包含插入（随机文本、随机锚点含任意历史字符）、删除任意具体字符、对本作者业务操作的 undo/redo（依据当前意图随机切换）。随后把完整操作日志以独立随机排列喂给全新副本，用与渲染顺序无关的收敛签名断言。

`examples/narrative.mjs` 的实测关键输出（节选）：

```
== 1. Parent-anchor DFS ordering across authors ==
  before undo (alice replica)  text="ABXC"  [1:A(alice:1#0) 2:B(alice:1#1) 3:X(bob:1#0) 4:C(alice:2#0)]
== 2. Alice undoes her AB insertion; X anchored to B stays in slot ==
  after undo alice:1           text="XC"    [1:X(bob:1#0) 2:C(alice:2#0)]
== 3. Concurrent deletion of the same char; per-delete undo ==
  both deleted B (alice+bob)   text="ACD"
  Alice undoes her delete      text="ACD"   # Bob 的并发删除仍覆盖 B
  Bob undoes his delete        text="ABCD"
== 4. Out-of-order delivery with dependency buffering ==
  apply carol:1 -> buffered missing=anchor-char:bob:1#0
  apply bob:1   -> buffered missing=anchor-char:alice:1#0
  apply alice:2 -> buffered missing=target-op:alice:1
  apply alice:1 -> applied
  final ...                    text="BC"    # A 被撤销，B->C 锚点链保留
```

## 设计边界与假设（如实记录）

- 本包是**中间件/状态核心**，不含网络传输、持久化和 UI；副本间同步由调用方通过 `applyOp`/`exportOps` 完成（测试用内存总线与随机排列模拟）。
- 全序比较器采用 `(作者字典序, 作者内 seq)` 这一确定性策略；题面只规定“可全序比较 + 同锚点按编号升序”，未指定跨作者的具体 tiebreak。该策略在所有副本上一致即可保证收敛；若业务希望改用 Lamport 时间戳等其他全序键，只需替换 `src/order.js` 的 `compareOpId`（编号格式与解析保持兼容时）。
- 撤销权限按题面“每个人撤销自己的某次改动”在本地签发与 intake 两处强制元操作作者等于原操作作者；若未来需要管理员代撤，需要另行定义授权模型。
- 收敛前提是各副本最终收到**相同的完整操作集合**（题面“等依赖齐备后”）；对缺失操作无法推断其意图，这是任意复制系统的共同前提。
- 未安装任何依赖、未访问网络、未读取工作区外凭据；所有验证均基于本地合成数据与实际执行断言。
