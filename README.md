# 稀疏矩阵乘 · 有序累加执行器

纯 Node.js（24.15.0）实现，无任何第三方依赖、不联网。核心只有一个模块
`src/sparse-matmul.mjs`，测试在 `tests/*.test.mjs`。

设计要点与题面对应关系：

| 题面要求 | 实现 |
| --- | --- |
| 先预留输出结构，再拿到系数 | `planCandidates(left, right)` 只读坐标，接受不带 `value` 的片段 |
| 坐标片段任意次序到达 | 物理到达顺序不影响规范结果；`seq` 才是排序依据 |
| 每条片段带原始序号 | 片段上的 `seq`，同一操作数内必须唯一 |
| 乘法与顺序累加由调用方提供 | `ops.multiply / ops.initial / ops.accumulate`（可选 `ops.isZero`） |
| 重复坐标分别参与 | N 条左片段 × M 条右片段产生 N·M 项，绝不合并 |
| 同一输出按 内维 k → 左序号 → 右序号 累加 | 规范顺序 `canonical`，并写入每个贡献的 `index` |
| 次序允许改变时结果也变 | `termOrder: 'arrival'` 或自定义比较器；测试用浮点抵消与字符串拼接实测 |
| 一列范围单独执行 | `options.columnRange`，半开区间 `[from, to)` |
| 拼接字符串累加验证跨块一致 | `verifyBlockConsistency(full, blocks)` + 字符串 ops 测试 |
| 数值抵消验证跨块一致 | `+1e16 / -1e16` 抵消用例的跨块对比测试 |
| 区分结构缺项与算出的零 | `result.cell(row, col)` 返回四种 `status` |

## 运行

```bash
node --test tests/*.test.mjs
```

`package.json` 中的 `npm test` 指向同一条命令；本次验证直接使用的是
`node --test tests/*.test.mjs`（`npm test` 未被实际执行）。

不需要 `npm install`。测试数据全部是仓库内合成数据（`tests/fixtures.mjs` 与
`tests/reference.test.mjs` 内的确定性 LCG 生成器），不读取任何外部或凭据文件。

## 公开 API

`src/sparse-matmul.mjs` 导出四个函数。

### 片段形状

```js
left  = { i, k, value, seq }   // i：输出行，k：内维编号，seq：原始序号
right = { k, j, value, seq }   // k：内维编号，j：输出列，seq：原始序号
```

- `i / k / j` 为非负整数；`seq` 为非负整数，且在同一操作数的数组内唯一。
- `planCandidates` 不要求 `value`；`execute` 要求每条片段都有 `value`（可以是
  `undefined` 以外的任意值，由调用方的 ops 决定如何运算）。

### `planCandidates(left, right)`

只依据坐标得到每行的候选列。结构缺项（该行没有任何可组合的坐标）也在结果中
保留，`candidateColumns` 为空数组。

```js
planCandidates(
  [{ i: 0, k: 0, seq: 0 }, { i: 0, k: 1, seq: 1 }],
  [{ k: 0, j: 0, seq: 10 }, { k: 1, j: 2, seq: 11 }],
);
// { rows: [{ row: 0, candidateColumns: [0, 2] }] }
```

重复坐标只让某个列成为“候选一次”，重复条目本身在执行阶段各自参与。

### `execute(left, right, ops, options?)`

`ops` 必选：

```js
{
  initial: (coordinates) => accumulator,        // 每个输出坐标一次
  multiply: (leftValue, rightValue, meta) => term,
  accumulate: (accumulator, term, meta) => newAccumulator,
  isZero?: (value) => boolean,                  // 缺省用 value === 0
}
```

`meta` 含 `row, col, k, leftSeq, rightSeq, index, left, right, leftIndex,
rightIndex`。`index` 就是该贡献在本次累加中的位置（从 0 开始），
`left/right` 是原始片段对象，`leftIndex/rightIndex` 是它们在输入数组中的物理下标。

`options`：

- `columnRange: [from, to]`：半开区间。只在该列范围内执行与规划候选列。
- `termOrder`：
  - 缺省 / `'canonical'`：`k` 升序，然后左 `seq`，然后右 `seq`；
  - `'arrival'`：先按左片段、再按右片段在数组中的物理下标；
  - 自定义比较器 `(a, b) => number`，参数为含 `k / leftSeq / rightSeq /
    leftIndex / rightIndex` 的成对项；返回 0 时回退到规范顺序以保证确定性。

返回值：

```js
{
  columnRange,                 // 执行时的列范围，或 null
  rows: [{ row, candidateColumns }],   // 结构：先给出的候选列
  cells: [{ row, col, value, isZero, contributions }],
  cell(row, col) -> 见下
}
```

每个 `cell` 的 `contributions` 逐条记录 `index, k, leftSeq, rightSeq,
leftValue, rightValue, term, accumulatorAfter`，即“可解释的贡献顺序”。

### `result.cell(row, col)`

| `status` | 含义 |
| --- | --- |
| `'computed-nonzero'` | 候选存在、实际算出了非零值 |
| `'computed-zero'` | 候选存在、按调用方 `isZero`（缺省 `=== 0`）判定为 0 |
| `'structural-missing'` | 结构上不存在该候选坐标（从未进入 `cells`） |
| `'outside-range'` | 该列被本次 `columnRange` 排除，因此没有被计算 |

`computed-zero` 与 `structural-missing` 从不混同：前者在 `cells` 中有记录、
带贡献列表；后者只在 `rows` 的候选结构里体现（或根本不在任何行中）。

### `mergeBlocks(blocks)`

把若干独立执行的结果（通常是互不相交的列范围）合并为一个结果：行排序、
候选列取并集、`cells` 按行主序排列。若两个块出现同一坐标的 cell，直接抛
`overlapping blocks`，不做静默覆盖。若所有块都有列范围且相邻衔接，合并结果的
`columnRange` 覆盖整体区间，否则为 `null`。

### `compareResults(expected, actual, options?)` / `verifyBlockConsistency(full, blocks, options?)`

逐项对比候选结构、cell 值、`isZero` 标记与贡献顺序，返回
`{ ok, issues, cellCounts }`。`options.equals` 可替换值相等判定（缺省 `Object.is`）。
`verifyBlockConsistency(full, blocks)` 等价于
`compareResults(full, mergeBlocks(blocks), options)`。

## 关键语义示例（来自实际执行）

输入：

```js
left  = [ {i:0,k:0,value:2,seq:0}, {i:0,k:0,value:5,seq:3},
          {i:0,k:1,value:7,seq:1}, {i:1,k:0,value:1,seq:2} ]
right = [ {k:0,j:1,value:3,seq:11}, {k:0,j:1,value:4,seq:10},
          {k:1,j:0,value:6,seq:12}, {k:1,j:1,value:8,seq:13} ]
```

结构先行：`{ rows: [{row:0, candidateColumns:[0,1]}, {row:1, candidateColumns:[1]}] }`。

输出 (0,1) 有 5 条贡献（重复的 k=0 坐标各自参与）：

```
k=0 左seq=0  右seq=10  term=8
k=0 左seq=0  右seq=11  term=6
k=0 左seq=3  右seq=10  term=20
k=0 左seq=3  右seq=11  term=15
k=1 左seq=1  右seq=13  term=56   → 合计 105
```

## 验证范围（均为实际执行结果）

运行命令：`node --test tests/*.test.mjs`，最近一次实测 **48 个测试全部通过**
（`tests 48 / pass 48 / fail 0`，耗时约 80–90 ms）。

| 文件 | 覆盖内容 |
| --- | --- |
| `tests/plan.test.mjs` | 结构先行规划：不需要系数；重复坐标只作为一次候选；与到达次序无关；空操作数；缺字段/负坐标/重复 `seq` 校验 |
| `tests/execution.test.mjs` | 重复坐标逐条参与；规范顺序（k → 左 seq → 右 seq）；打乱到达次序结果不变；用 `1e16 / -1e16 / 1` 实测“次序改变结果改变”（规范 1，arrival 0，自定义逆序 0） |
| `tests/cells.test.mjs` | 结构缺项 vs 算出零；零乘积仍是贡献；`value` 缺失在规划可接受、执行必拒；ops 契约校验；`meta` 与实际累加顺序；字符串拼接轨迹；内维优先于序号 |
| `tests/blocks.test.mjs` | 半开列范围；块内 `outside-range`；跨块合并与整段执行一致；漏块、换序、重叠块分别被识别/拒绝；字符串轨迹跨块拼接；数值抵消跨块一致 |
| `tests/interleaving.test.mjs` | 重复内维坐标 N·M 展开；多内维交错时各 cell 顺序隔离；任意重排不改贡献；零积 / 默认零判定；无候选行；空执行 |
| `tests/reference.test.mjs` | 独立的朴素双重循环参考实现对拍：唯一坐标 40 轮、重复坐标 40 轮、乱序 20 轮、0–6 每个切分点跨块 20 轮；`compareResults` 结构/值/零区分；自定义相等 |

测试断言均来自真实运行输出；上表“实测”数字即本次测试运行结果。

## 明确未覆盖 / 边界说明

- 未做大规模稀疏矩阵的性能测量，也未与大矩阵库对拍；只验证了正确性与顺序语义。
- 浮点累加本身有舍入误差，本实现不声称改变这一点；规范顺序只是让结果可复现。
  测试中“次序改变结果改变”的用例依赖 IEEE-754 舍入（`1 + 1e16` 丢失 1），
  这是有意展示调用方累加接口对顺序的敏感性。
- `seq` 在同一操作数内必须唯一（实现按此校验）。若外部数据以不唯一的序号标识
  片段，应先归一化为唯一序号，否则无法保证“左序号 → 右序号”的确定性次序。
- 自定义 `termOrder` 若返回 0，会回退到规范顺序，因此不会因为比较器不稳定而
  产生与到达次序相关的非确定结果。
