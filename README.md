# 脉冲 → 整数单位协议适配器（带余数结转）

计量设备上报的是**整数脉冲**，下游只接受另一种**整数单位**。本适配器对每路设备使用
有理数换算比 `ratio = num/den`，把脉冲换算成物理量并累计；对外只发整数，累计值按
**四舍六入、恰在一半取偶数（round-half-to-even / 银行家舍入）** 取整，未发出的分数部分
作为**余数结转到下一步**。

零依赖，仅使用 Node.js 内置能力（ESM + `BigInt`），在 Node 24.15.0 上验证。

## 目录

```
src/rational.mjs   精确有理数（BigInt 分数）+ 半取偶舍入 + 余数
src/adapter.mjs    PulseAdapter 协议适配器（量程、冲正、挂起、多路交错）
tests/             node:test 测试（14 个用例，全部为本地合成数据）
examples/demo.mjs  分步可核对的演示脚本
```

## 运行

```bash
node --test tests/*.test.mjs   # 或 npm test（不安装任何依赖）
node examples/demo.mjs         # 打印每一步的源累计/下游累计/剩余分数
```

## 公开 API

### 有理数：`src/rational.mjs`

| 导出 | 说明 |
| --- | --- |
| `rat(n, d=1n)` / `rat({n,d})` | 构造归一化有理数（分母恒正、gcd=1，零为 `0/1`），分母为 0 抛 `RangeError` |
| `add(a,b)` `sub(a,b)` `mul(a,b)` `negate(a)` | 精确有理运算，返回新分数，不修改入参 |
| `scaleInt(a, count)` | 有理数 × 整数脉冲数 |
| `roundHalfEven(a)` | 最近整数；恰在一半时取偶数（正负两侧均适用，如 `1/2→0`、`3/2→2`、`-3/2→-2`） |
| `remainder(a)` | 取整后剩余分数 `exact - rounded`，符号跟随精确累计量 |
| `eq(a,b)` `sign(a)` `isZero(a)` `ratToString(a)` | 比较/符号/判零/可读字符串 |

### 适配器：`src/adapter.mjs`

```js
import { PulseAdapter } from './src/adapter.mjs';

const adapter = new PulseAdapter();
const result = adapter.receiveBatch([
  { type: 'range',    channel: 'A', seq: 0, ratio: { n: 2, d: 3 } },
  { type: 'pulse',    channel: 'A', seq: 1, pulses: 7 },
  { type: 'reversal', channel: 'A', seq: 2, ref: 1 },
]);
```

入站消息（每路 `channel` 维护独立、从 0 开始的连续 `seq`）：

- `{type:'range', channel, seq, ratio:{n,d}}`：更换量程（换算比）。**此前积累的物理量
  原样保留**，新比率只作用于之后的脉冲；首条脉冲前必须先设置比率。
- `{type:'pulse', channel, seq, pulses}`：整数脉冲（允许负数，表示修正方向的脉冲）。
  处理时把**当前比率快照**记入该消息台账。
- `{type:'reversal', channel, seq, ref}`：按消息编号冲正旧脉冲，**始终使用该脉冲当时
  快照的比率**，与当前量程无关；对同一 `ref` 的重复冲正是幂等空操作。

`receiveBatch(batch)` 返回 `{emitted, suspended, ignored, errors}`：

- `emitted`：本次实际下发的消息，形如
  `{id, channel, kind, sourceSeq, ref, delta, cumulative}`。
  下游按 `cumulative += delta` 应用；`delta` 可为负。**只有取整结果发生变化时才发消息**，
  已发消息永不改写。
- `suspended`：因前序缺失而挂起的消息（`seq` 大于该路期望值）。缺口补齐后按序自动排空，
  恢复时每条仍只发自身的**净调整**，不回填、不改写历史消息。
- `ignored`：重复投递（`seq` 已在台账中）与重复冲正。

其它方法：

- `getState(channel)`：`{ratio, nextSeq, exact, emitted, remainingFraction, pendingSeqs, ledgerSize}`。
- `getSteps()`：每一步的可核对记录（`exact` 源累计、`emitted` 下游累计、
  `remainingFraction` 剩余分数、`ratioUsed`、`adjustment/contribution` 等）。
- `getEmitted()`：全部已下发消息（全局发射序）。
- `renderTrace()`：人类可读的分步表格。

## 核心规则与取舍

1. **精确性**：源累计量是 BigInt 有理数，任何中间步骤都不做浮点近似。
2. **取整与结转**：下游累计 = `roundHalfEven(exact)`；剩余分数 = `exact - 下游累计`，
   自动并入下一次取整。半单位对正负值对称：`+1/2→0`、`+3/2→2`、`-1/2→0`、`-3/2→-2`。
3. **量程更换**：只替换当前比率，`exact` 不变；新脉冲用新比率，旧脉冲台账比率不变。
4. **冲正**：`exact += -(原脉冲数 × 原比率)`；台账标记 `reversed`，重复冲正直接忽略。
   若冲正后取整值未变，则净调整为零、不发任何消息。
5. **挂起与恢复**：按路检测 `seq` 缺口；挂起消息不改变任何累计量。缺口补齐后按序处理，
   每条消息独立决定是否产生净调整，已发消息内容与编号均不变。
6. **多路交错**：各路台账、期望序号、余数相互独立；同一批次内可任意交错，全局发射序
   按实际处理顺序分配。

## 验证范围（本地合成数据，无网络、无外部依赖）

`tests/rational.test.mjs`（7 个用例）

- 有理数归一化（符号、约分、零、零分母拒绝）与精确四则运算。
- 银行家舍入：普通分数、正半单位（`1/2, 3/2, 5/2, …`）、**负半单位**
  （`-1/2, -3/2, -5/2, …`）以及非半数负分数。
- 余数符号与结转：`+1/2` 与 `-1/2` 两侧余数继续参与下一轮取整。

`tests/adapter.test.mjs`（7 个场景）

- A：余数结转、半取偶、负脉冲、量程更换后旧物理量保留、冲正使用旧比率、重复冲正、
  每条已发消息满足 `cumulative[i] = cumulative[i-1] + delta[i]`。
- B：缺前序挂起 → 补齐后恢复，恢复只发净调整、历史消息不新增不改写；迟到的量程消息
  同样挂起；重复投递被忽略。
- C：两路在同批次与跨批次交错，独立台账与独立余数；一路挂起不影响另一路推进。
- D：端到端负脉冲跨越正负两侧的半单位（`1/2 → -1/2 → -1 → -1/2`）。
- E：未设比率先报脉冲、未知 `ref` 冲正、冲正指向量程消息、零分母、消息信封非法等
  防御性校验。
- F：冲正影响被余数吸收（净调整为零、不发消息）后，重复冲正仍幂等。
- G：冲正与挂起缺口交错——冲正补齐缺口，挂起脉冲随后排空，两条净调整各自
  不可变，且满足累计量递推关系。

实测结果：`node --test tests/*.test.mjs` → **14 个用例全部通过**；
`node examples/demo.mjs` 输出的每一步均可手工复算。

## 明确未覆盖 / 边界声明

- 未实现持久化与崩溃恢复：挂起队列、台账与累计量仅存在于内存。
- 冲正引用尚缺口/未到达的消息会抛错（而不是挂起冲正本身），调用方应先补齐前序。
- 序号空间按 JavaScript 安全整数与每路独立序列约定；脉冲与序号未做超出
  `Number.MAX_SAFE_INTEGER` 的压力测试，内部累计量本身使用 BigInt 无精度损失。
