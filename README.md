# 有向关系图方向隐藏选择器

在公开一张有向关系图时，部分边的方向属于隐私，可以付费把它们改成**无向边**。
读者掌握两类公开约束：

1. 每个节点的**入度范围** `[min, max]`；
2. 一批边在任何可行补全中都必须构成**无环**子图。

一个**补全（completion）**为每条无向边选择一个方向。补全可行当且仅当：

- 每个节点的入度都落在其声明范围内；
- `acyclicEdgeIds` 指定的边在该定向下无有向环（自环也算环）。

对于每条**保护边**，公开方要求：在所有可行补全构成的空间里，既存在让它保持原方向的
补全，也存在让它反向的补全（不同保护边可以引用不同补全）。本模块在最多 **14 条**
可隐藏边的前提下，求满足全部保护边双向可行的**最小总代价隐藏集**，并为每条保护边
返回正、反两套可独立核验的完整定向。

## 目录结构

```
src/index.js          核心实现，零第三方依赖
tests/selector.test.mjs  本地合成数据测试（node:test）
package.json
```

## 运行方法

要求 Node.js 24.15.0（开发环境版本；代码仅使用 Node 20+ 的标准能力）。

```bash
node --test tests/*.test.mjs
# 或
npm test
```

不安装任何依赖、不访问网络，全部使用工作区内的合成输入离线运行。

## 公开 API

### `selectHiding(input) -> result`

输入：

```js
{
  nodes: ['a', 'b', 'c'],
  edges: [
    { id: 'e1', source: 'a', target: 'b',
      hideable: true, protected: true, cost: 1 },
    { id: 'e2', source: 'b', target: 'c' },          // 固定有向边
  ],
  indegreeBounds: {
    a: { min: 0, max: 1 },   // max 可省略，默认 Infinity；min 默认 0
    b: { min: 1, max: 1 },
  },
  acyclicEdgeIds: ['e1', 'e2'],
}
```

字段说明：

- `edges[].hideable`：该边允许被改为无向；`cost` 仅对可隐藏边有效（非负有限数，默认 0）。
- `edges[].protected`：该边必须在隐藏后双向可行；保护边若不可隐藏，直接判为不可行。
- `indegreeBounds`：节点入度闭区间，缺省 `min=0, max=Infinity`。
- `acyclicEdgeIds`：必须无环的边集合，作用于该集合在补全后的诱导子图。

成功返回：

```js
{
  status: 'optimal',
  cost: 11,                         // 隐藏集总成本
  hiddenMask: 3,                    // 内部位掩码（可隐藏边按输入顺序编号）
  hiddenEdgeIds: ['e1', 'e2'],
  feasibleCompletionCount: 3,       // 全部可行补全数量
  enumeration: { hideableEdgeCount: 2, masksEvaluated: 4 },
  protectedAmbiguity: [{
    edgeId: 'e1',
    forward: { mask: 0, indegree: { ... },
               completion: { e1: { from: 'a', to: 'b', reversed: false }, ... } },
    reverse: { mask: 3, indegree: { ... },
               completion: { e1: { from: 'b', to: 'a', reversed: true }, ... } },
  }],
}
```

`completion` 覆盖图中**每条边**，可直接交给 `validateCompletion` 复核。每个 witness 的
`mask` 都是最优隐藏掩码的子掩码，即 witness 只允许翻转被隐藏的边。

三种非成功状态（题面要求对原始图不合规单独报告）：

| `status` | 含义 |
| --- | --- |
| `'original-infeasible'` | 未修改的原始图本身违反入度范围或无环约束；附 `violations`（含具体节点/入度/界，或环上的边与节点）与 `originalCompletion` |
| `'infeasible'`, reason `'protected-edge-not-hideable'` | 保护边不可隐藏，方向永远唯一 |
| `'infeasible'`, reason `'no-feasible-hiding-set'` | 不存在让全部保护边双向可行的隐藏集；`diagnostics` 逐条列出每条保护边正/反向补全是否存在 |

结构非法输入（未知节点、重复边 id、界非法、超过 14 条可隐藏边等）抛出异常。

### `validateCompletion(input, completion) -> { ok, violations, indegree? }`

独立审计函数，与选择器内部逻辑分开实现：检查补全是否覆盖全部边、方向端点是否合法，
再复算入度范围与无环约束。`ok:false` 时 `violations` 区分
`incomplete / invalid-endpoint / invalid-direction / unknown-edge / indegree / cycle`。

### `enumerateFeasibleCompletions(input) -> [{ mask, orientation, indegree }]`

显式枚举全部 `2^H` 个定向并返回可行项，便于外部审计与教学演示。

## 算法

1. **规范化与原始图检查**：掩码 0 表示所有可隐藏边保持原方向；若它已违反约束，
   直接返回 `original-infeasible`。
2. **全量枚举**：`H ≤ 14`，枚举 `2^H ≤ 16384` 个定向掩码，逐个复算入度并对
   无环边集合做迭代 DFS（含自环检测），得到全部可行掩码。
3. **子集 SOS DP**：对每条保护边 `i`，维护两个长度 `2^H` 的指示数组
   （位 `i=0` / 位 `i=1` 的可行掩码），做子集和变换后，可在 O(1) 内判断任意候选
   隐藏集 `S` 下是否存在该边正向/反向的可行补全（等价于可行掩码是 `S` 的子掩码）。
4. **最优选择**：枚举所有必须包含全部保护边的隐藏集，按总代价、隐藏边数、
   数值掩码三级确定且可复现的次序取最优。
5. **证据生成**：为每条保护边各取一个正、反向可行子掩码，展开为覆盖全图的完整定向。

复杂度：时间 `O(2^H · (H + V + E))`，空间 `O(P · 2^H)`（`P` 为保护边数）。

## 验证范围（tests/selector.test.mjs，19 个测试）

- 单保护边 + 代价帮手：单独隐藏保护边不可行，必须连带隐藏帮手，断言最小代价与双向 witness。
- 多条平行保护边：每条边正反向均有 witness，但不存在同时反转全部边的补全——
  明确验证"不同边可用不同补全"的语义。
- 帮手代价权衡、无环约束锁死方向（`no-feasible-hiding-set` 诊断）。
- 原始图违规单独报告：入度越界、二边环、自环三类 `original-infeasible`。
- 保护边不可隐藏、无保护边时空集零成本。
- 14 条可隐藏边上界：完整枚举 16384 个掩码，断言计数与总代价。
- 入度范围的闭区间边界（恰好等于 min/max 可接受）。
- 同代价同基数隐藏集的确定性平局规则（较小数值掩码）。
- `validateCompletion` 对篡改 witness（错误方向、非法端点、缺边）的拒绝。
- 结构化非法输入抛错。
- **随机化独立暴力交叉验证**：60 个确定性 LCG 生成的合成实例（2–4 节点、2–5 边、
  随机界与无环集合），测试内重新实现一套独立穷举搜索，逐项比对选择器的状态、
  最优代价、最优掩码、可行补全计数，并用 `validateCompletion` 复核每个 witness。

所有断言均基于本地离线执行的真实结果，未接触真实账户、设备或外部系统，
也不包含任何攻击、利用或绕过类载荷。
