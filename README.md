# 遥测分段递推执行引擎（Telemetry Recurrence Engine）

用 Node.js（目标运行时 **Node.js 24.15.0**，仅用标准 ESM + BigInt，零依赖）实现的
成段仿射递推执行算子。每个时间段保存一条规则 `(a, b, mod, steps)`：

```
x_{k+1} = (a * x_k + b) mod mod      # mod 可能是合数；a 不保证可逆
```

支持：

- **多次区间查询**：同一引擎上反复做正向读数查询与逆向“全部起值”查询；
- **任意时刻正推**：单段可达上万亿（甚至更大）步，用仿射对二进制快速幂 `O(log steps)`，
  绝不逐步迭代；
- **逆向求全部起值**：给定结束读数，求某个较早时刻的所有可能读数，
  结果以紧凑的**等差集合（AP 并集）** `{ first + k·step | 0 ≤ k < count }` 表示，
  `first/step/count` 均为 BigInt，`count` 可以是 `gcd(a, mod)` 量级的巨大整数；
- **跨段区间**：各段模数可以不同，按时间切分为同段块逐块组合/反演，
  段间边界的读数域（前一段模数）会被正确投影；
- **中途替换段系数**：`replaceSegment` / `updateSegment` 后所有后续跨段查询立即使用新规则，
  没有需要失效的缓存；
- **无解 / 多解**：用 `d = gcd(A, m)` 判定线性同余可解性，`d` 个解天然构成一个 AP；
  任何返回的起值正推都严格等于给定结束值（测试与随机预言机逐条断言）。

## 运行方法

```bash
# 目标运行时 Node.js 24.15.0（Node >= 18 均可运行测试）
node --test tests/*.test.mjs

# 或：
npm test

# 更大规模的本地随机预言机复核（4000 组随机合成场景 + 穷举族 + 规模/替换）
node scripts/verify.mjs

# 演示
node examples/basic.mjs
```

> 本仓库的 `tests/*.test.mjs` 通过 `tests/harness.mjs` 双模式运行：
> 在 Node ≥ 18 上直接委托内置 `node:test`（即上面的规定命令，输出标准 TAP）；
> 在没有 `node:test` 的旧运行时上使用同一批断言的内置迷你 runner。
> 这样同一份测试文件在两种运行时上都能提供真实执行证据。

## 公开 API

入口：`import { TelemetryEngine, ArithmeticProgression, ... } from './src/index.mjs'`
（也可从 `./src/telemetry-engine.mjs` 或仓库根 `./index.mjs` 导入；
`package.json` 声明了 `main` 与 `exports`）。

所有整数入参接受 `number`（安全整数）或 `bigint`（推荐用于万亿以上）；
所有 AP 字段与引擎返回的读数均为 `bigint`。非法参数抛 `TypeError` / `RangeError`。

### `new TelemetryEngine(segments?)`

`segments` 是数组，每项为

```js
{ a: number|bigint, b: number|bigint, mod: positive integer, steps: non-negative integer }
// 也接受别名字段 modulus/m、n/count
```

段按时间顺序排列；`steps: 0` 的段允许存在（占位/替换用），不产生实际步。

### 变更与元数据

| 方法 | 说明 |
| --- | --- |
| `addSegment(seg)` / `appendSegment(seg)` | 追加段，返回新段下标 |
| `replaceSegment(index, seg)` | 整体替换某段（系数/模数/步数），返回 `this` |
| `updateSegment(index, patch)` | 局部 patch（如只改 `b`），返回 `this` |
| `removeSegment(index)` | 删除段，返回 `this` |
| `segmentAt(i)` / `segments()` | 返回字段为 BigInt 的防御性副本 |
| `totalSteps()` | 全部步数之和（BigInt） |
| `locate(time)` | 定位绝对时刻：`{ time, index, segment, stepsBefore, offset }` |
| `readingDomain(time)` | 该时刻读数的规范域上界（见“语义约定”） |
| `size` / `mutationVersion` | 段数 / 变更版本号 |

### 正向算子

```js
engine.forward(start, at)
// 等价于 engine.forwardInterval(0, at, start)
// 返回 R_at：从时刻 0 的初值 start 出发，经过 0..at 步后的读数（BigInt）。

engine.forwardInterval(from, to, value)
// 区间正向算子：已知时刻 from 的读数 value（不必在规范域内），求时刻 to 的读数。
```

实现把 `(from, to]` 按段边界切分成若干同段块；每块用
`affinePower(a,b,m,q)` 得到 `f^q = (A x + B) mod m`，
再按时间顺序逐块作用。跨段时每块使用该段自己的模数。

### 逆向算子

```js
engine.inverseToStart(to, end)
// = engine.inverseInterval(0, to, end)
// 返回 ArithmeticProgression[]：时刻 0 的全部规范起值，使正推到 to 等于 end。

engine.inverseInterval(from, to, end)
// 区间逆向算子：已知时刻 to 的结束读数 end，求时刻 from 的全部可能读数。
// 返回 AP 并集（数组，可能为空数组 = 无来源）。

engine.query({ from = 0, to, start })   // 正向
engine.query({ from = 0, to, end })     // 逆向
```

### `ArithmeticProgression`（别名 `AP`）

```js
const ap = new ArithmeticProgression(first, step, count); // 三者均 BigInt
ap.first; ap.step; ap.count; ap.size; ap.last;
ap.has(x);            // O(1) 精确成员判定（BigInt）
for (const v of ap) … // 惰性迭代；不要对万亿 count 直接耗尽
ap.toArray(limit?)    // 仅用于小集合/测试
AP.unionToArray(aps)  // 并集排序后的 BigInt 数组（仅用于小集合/预言机）
ap.toJSON(); ap.toString();
```

### 底层数学函数（也已导出，便于复用/复核）

- `affinePower(a, b, m, steps) -> { A, B }`：仿射映射 n 次幂（二进制平方，`O(log n)`）。
- `composeAffine(after, before, m)`：模 `m` 下仿射复合 `after ∘ before`。
- `solveAffineCongruence(A, B, m, y) -> AP | null`：解 `A x + B ≡ y (mod m)`，
  返回 `[0,m)` 内全部 `d = gcd(A,m)` 个解组成的单个 AP（`first=x0, step=m/d, count=d`），无解为 `null`。
- `modInverse(a, m)`（要求 gcd=1；`m=1` 返回 `0`）、`gcdBig(a,b)`、`mod(n,m)`、`asBigInt(x)`、
  `canonicalizeAPs(aps)`（AP 并集精确规范化/紧凑化）。
- `createOperator(segments)`：返回 `{ engine, forward, forwardInterval, inverse, inverseInterval, replaceSegment, addSegment }` 函数式算子。

## 语义约定（重要）

1. **时间索引**：时刻 `t` 表示已经过 `t` 步；第 `k` 步（`k=1..T`）属于满足
   `cumEnds[i-1] < k ≤ cumEnds[i]` 的段 `i`，该步使用段 `i` 的模数。
   `R_t` 是第 `t` 步之后的读数。
2. **读数域**：`t ≥ 1` 时 `R_t` 必属于产生它的那段的 `[0, mod)`；
   时刻 0 的初值是自由整数，但第一步就对首条实际生效段的模数取余，
   所以初值按该模数取规范代表元 `[0, m)` 即可覆盖全部等价类
   （`readingDomain(0)` 返回首个有步段的模数；全零步引擎退化为时刻 0 恒等）。
3. **逆向答案是规范域内的有限 AP 并集**。每个 AP 描述一条同余类网格；
   若需要整数轴上的全部周期解，把 AP 按其 `step` 双向周期延拓即可。
   例如单段 `a=0,b=7,m=10^9,n=10^15` 对 `end=7` 返回
   `AP{first:0, step:1, count:1000000000}`：一个 AP 紧凑表示规范域 `[0,10^9)`
   内的全部十亿个起值（该规则第一步起就恒为 7，与初值无关）。
4. **结束值越界**：`to ≥ 1` 且 `end` 不在结束段读数域 `[0, mod)` 内时，逆查询返回 `[]`
   （该读数不可能由引擎产生）。零长度区间 `from === to` 是恒等算子，返回 `[AP(end,1,1)]`。
5. **跨段反演的域投影**：从右向左逐块反演时，每块的同余解先投影到其左端点的真实读数域
   （即左侧相邻段的模数域；查询起点则用 `readingDomain(from)`），
   因此“右段模数更小、左段模数更大”时不会漏掉同一同余类在更大域中的多个代表，
   反之也不会把左段不可能产生的值误当来源。

## 逆向代数（摘要）

对一个同段块，其整块映射为 `F(x) = (A x + B) mod m`（`A=a^q mod m`，
`B=b·Σ_{i=0}^{q-1}a^i mod m`，由仿射对快速幂一并算出）。

对目标 AP `P = {p + j·d : 0 ≤ j < c}`：

1. 令 `G = gcd(A,m)`。目标值可达当且仅当 `G | (y - B)`；
   对 `y_j = p + jd`，条件化为线性同余 `d·j ≡ B-p (mod G)`，
   其合法下标 `j` 本身构成一个 AP（步长 `G/gcd(d,G)`）。
2. 对每个合法目标，源满足 `(A/G)·x ≡ (y-B)/G (mod m/G)`；
   因 `gcd(A/G, m/G)=1`，可用扩展欧几里得求逆，得到源余数序列
   `x ≡ X0 + t·δ (mod M)`（`M=m/G`）——这是模 `M` 上的等差段。
3. 若该模等差段走过完整周期（长度 `≥ M/gcd(δ,M)`），整个余弦塌缩为单个普通 AP
   `x ≡ X0 (mod gcd(δ,M))`；否则按不同余数输出列 AP，再由 `canonicalizeAPs`
   做精确去重与紧凑合并（小集合直接枚举并按最大等距游程重写；大符号集合只做安全结构合并，绝不枚举万亿元素）。

整个过程**不假设 `a` 或 `A` 可逆**；不可逆时由 gcd 分支自然产生多解 AP 或无解。

## 复杂度

设查询区间切出 `k` 个同段块，每块步数 `q_i`，逆向时每轮维护 `p` 个 AP 片：

- 正向：`O(Σ k · log q_i)` 次 BigInt 模乘；
- 逆向：`O(Σ k · p · (log m + log q_i))`，外加 AP 规范化；
  AP 片数由 gcd/同余结构决定，与步数 `q_i` 的大小无关；
- 段替换是 `O(1)` 字段更新，查询始终基于当前段表实时计算，无陈旧缓存。

## 目录结构

```
package.json              # 无依赖；npm test = node --test tests/*.test.mjs
index.mjs                 # 根入口（re-export src/index.mjs）
src/index.mjs             # 公开 API 与别名导出
src/telemetry-engine.mjs  # 全部实现：AP、仿射幂、同余求解、AP 传播、TelemetryEngine
tests/harness.mjs         # node:test 委托 / Node16 本地迷你 runner 双模式门面
tests/helpers/oracle.mjs # 逐步直算的独立暴力预言机 + 确定性随机生成器
tests/forward.test.mjs    # 正向/原语/替换/校验（14 个测试）
tests/inverse.test.mjs   # 逆向边界、无解多解、万亿步、跨段（16 个测试）
tests/cross-segment.test.mjs # 200 随机引擎 + 稠密穷举 + 交错替换 + 规模（7 个测试）
scripts/verify.mjs       # 4000 组随机战役 + 穷举族 + 规模/替换独立复核
examples/basic.mjs        # 三段（含万亿步）演示
```

## 验证范围与实测证据

所有验证均为**本地离线、仅合成数据**，不接触网络、凭据、真实账户或外部系统，
未安装任何依赖。

本会话 shell 的默认 `node` 是 `/usr/local/bin/node` **v16.13.0**
（该运行时没有 `node:test`，直接执行 `node --test` 得到 `node: bad option: --test`；
题面指定的 Node.js 24.15.0 虽已安装在 `~/.nvm/versions/node/v24.15.0`，
但本会话的 Bash 权限策略拒绝执行工作区之外的该二进制，因此无法在此会话内直接跑出
`node --test` 的 TAP 输出）。作为等价的真实执行证据，同一份 `tests/*.test.mjs`
通过 `tests/harness.mjs` 的回退 runner 在 Node v16.13.0 上实际执行，断言全部使用
真实的 `node:assert/strict`，结果为：

- `node tests/forward.test.mjs` → **14/14 通过**；
- `node tests/inverse.test.mjs` → **16/16 通过**；
- `node tests/cross-segment.test.mjs` → **7/7 通过**，其中随机预言机日志
  `28788 forward + 4800 inverse cases verified`（200 个种子随机引擎，
  每个引擎在所有时刻、随机区间/端值上与逐步直算预言机比对，并对每个返回源做正推回环）；
- `node scripts/verify.mjs` →
  `verify.mjs OK: 4000 randomized campaigns + exhaustive family + scale/replacement`，
  `assertions executed: 35993; elapsed ~0.37s; node v16.13.0`；
- `node examples/basic.mjs` 正常输出三段（含 `10^12` 步段）的正推读数、
  逆向 AP 及其首元素回环，以及替换中间段为常数规则后的跨段重查结果。

覆盖的题面要求与边界包括：

- 单段上万亿 / `10^18` 步：与独立标量快速幂 + 等比数列闭式比对；`a=0` 时一个 AP
  紧凑表示 `10^9` 个来源且查询毫秒级；
- 合数模数 + 非可逆 `a`：`m=12,a=4` 多解 `{1,4,7,10}`（AP `{1,3,4}`）、无解分支；
  `gcd(A,m)` 驱动的任意多解；
- 同段多步幂后的逆向（`f^2=4x mod 6` 等）；
- 跨段不同模数、段边界域投影（左域更大/更小两种方向）、前导/中间/尾随零步段；
- 中途 `replaceSegment` / `updateSegment` / `removeSegment` 后跨段查询与新暴力模型一致，
  并在 12 轮“查询 ↔ 替换 ↔ 再查询”交错循环中持续精确；
- 多个区间查询重复结果一致（纯函数式、无缓存串扰）；
- `m=1`、负系数/负端值、越界时间/模数/下标、非法类型等错误路径；
- 稠密小模数族对**所有区间 × 所有可能端值**的逆向集合与暴力枚举逐元素相等。

在 Node.js 24.15.0 上运行规定命令 `node --test tests/*.test.mjs` 时，
harness 会自动委托内置 `node:test`，三份测试文件即上述同一套断言。
