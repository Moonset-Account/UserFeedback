# 半双工保密会话转录记录器

让半双工会话两端核对自己签认的是同一轮对话：按完整逻辑消息的顺序、方向与字节长度生成逐轮摘要，配合发送权仲裁、分片重组与握手回执完成确认。

- 运行环境：Node.js 24.15.0（仅使用 `node:crypto` 等内置模块，无第三方依赖）
- 实现：`src/transcript-recorder.mjs`
- 测试：`tests/transcript-recorder.test.mjs`

## 运行方法

```sh
node --test tests/*.test.mjs
# 或
npm test
```

## 模型与规则

- **消息标识**：逻辑消息由 `(round, msgSeq)` 标识，带方向（`A2B` / `B2A`）。消息可分片到达，分片携带字节偏移 `offset`；`final: true` 的分片确立消息总长度（`offset + bytes.length`）。当 `[0, totalLength)` 被分片并集无缝覆盖时消息收齐。
- **发送权仲裁**：每轮开始时发送权归 `initialTurn`（默认 `A2B`，可配置）。只有当前持有方的分片被接受；持有方通过显式 `yieldTurn` 让出发送权后，另一方才能发送。
- **逐轮摘要**：`SHA-256(round || 每条完整消息的 msgSeq|direction|byteLength)`，消息按 `msgSeq` 排序。摘要只依赖完整逻辑消息，**与流片切法、到达顺序无关**。
- **重发**：完全相同（或完全被既有分片覆盖且内容一致）的分片重发被接受，返回 `duplicate`，不影响摘要。
- **锁轮（终态）**：以下情况锁住该轮，之后该轮一切操作返回 `locked`：
  - 分片内容与既有分片在重叠区域矛盾（`fragment-content-conflict`）
  - `final` 确立的总长度冲突、分片超出已确立总长度（`fragment-content-conflict`）
  - 未移交发送权就换方向（`direction-change-without-yield`）
  - 非持有方执行让出（`yield-by-non-turn-holder`）
  - 同一 `msgSeq` 出现方向冲突（`message-direction-conflict`）
  - 轮完成后到达新数据（`new-message-after-complete` / `new-data-after-complete`）
- **握手回执**：`submitReceipt` 引用“截至上一条完整消息”的摘要。
  - 存在跨分片未收齐的消息时，回执只被**缓存**（`cached`），**不能使该轮完成**——即使它恰好匹配当前摘要。
  - 每当有消息收齐，会用缓存回执重新尝试完成：缓存回执匹配新的“截至上一条完整消息”摘要且无未收齐消息时，该轮完成（`complete`）。这覆盖了对端已收齐、本地仍在收片的场景。
  - 无未收齐消息但回执摘要不符时返回 `mismatch`，回执仍被缓存。
- **轮间隔离**：每轮状态独立，一轮被锁不影响其他轮。
- **轮完成后**：仅接受完全相同分片的重发；任何新数据锁轮（防御性解释，见下）。

## 公开 API

```js
import { TranscriptRecorder, Direction, Status } from './src/transcript-recorder.mjs';

const rec = new TranscriptRecorder({ initialTurn: Direction.A2B }); // initialTurn 可省略
```

| 方法 | 说明 | 返回 |
| --- | --- | --- |
| `ingestFragment({round, direction, msgSeq, offset, bytes, final?})` | 录入分片。`bytes` 为 `Uint8Array`；`final` 默认 `false` | `{status, round, reason?}`，消息收齐若顺带完成该轮则附 `roundComplete: true` |
| `yieldTurn({round, direction})` | 持有方显式让出发送权 | `{status, round, turn?}` |
| `submitReceipt({round, digest})` | 提交握手回执（对端摘要 hex） | `{status, round, digest?}` |
| `digest(round)` | 当前“截至上一条完整消息”的逐轮摘要 hex | 未知轮返回 `null` |
| `isLocked(round)` / `isComplete(round)` | 轮状态查询 | 未知轮返回 `false` |
| `roundState(round)` | 调试快照：`turn / locked / lockReason / complete / pendingMessages / completeMessages / cachedReceipts` | 未知轮返回 `null` |

`Status` 取值：`accepted` / `duplicate` / `locked` / `cached` / `mismatch` / `complete`。

非法参数（未知方向、负偏移、非整轮号/消息序、非字节内容、空回执摘要）抛出 `TypeError` / `RangeError`。

### 最小示例

```js
const rec = new TranscriptRecorder();
rec.ingestFragment({ round: 1, direction: 'A2B', msgSeq: 0, offset: 0, bytes: new TextEncoder().encode('hello'), final: true });
rec.yieldTurn({ round: 1, direction: 'A2B' });
rec.ingestFragment({ round: 1, direction: 'B2A', msgSeq: 1, offset: 0, bytes: new TextEncoder().encode('ack'), final: true });
rec.submitReceipt({ round: 1, digest: rec.digest(1) }); // -> { status: 'complete', ... }
```

## 验证范围（tests/transcript-recorder.test.mjs，24 例，全部实测通过）

- **正常场景**：交替发送 + 让出 + 回执完成；分片乱序到达重组；多条消息分片交错到达；消息乱序收齐摘要仍按 `msgSeq` 确定；零长度消息。
- **分片无关性**：同一消息整片 vs 4 片乱序切分，摘要逐位相同。
- **摘要承诺**：消息顺序、方向、字节长度、轮号任一变化都改变摘要。
- **重发与矛盾**：完全相同分片重发幂等且不改摘要；重叠一致分片可接受；重叠矛盾、`final` 长度冲突、超出总长度均锁轮且锁为终态。
- **发送权**：未移交就换方向锁轮；首轮违反初始发送权锁轮；非持有方让出锁轮；多次交替正常推进；同一 `msgSeq` 方向冲突锁轮。
- **回执与跨分片交错**：未收齐时回执只缓存不完成（含“回执恰好匹配当前摘要”的边界）；收齐后缓存回执生效完成；收齐后摘要变化使旧回执失效、需新回执；无未收齐但摘要不符返回 `mismatch`。
- **隔离与边界**：轮间隔离；轮完成后重发可、新数据锁；非法输入抛错；未知轮查询返回空态。

## 设计说明（对题面的解释性决策）

- 摘要按题面只承诺完整消息的**顺序、方向、字节长度**（不含内容字节）；内容一致性由分片矛盾检测（锁轮）保证。
- “截至上一条完整消息的摘要”实现为：当前所有已收齐消息（按 `msgSeq` 排序）的摘要；只要存在未收齐消息，回执一律只缓存。
- 让出发送权是控制事件，不进入摘要；允许在自有消息未收齐时让出（题面未禁止）。
- 轮完成后接受完全相同分片的重发，新数据视为协议违规锁轮（防御性选择）。
