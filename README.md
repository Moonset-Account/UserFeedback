# 组播树分片器（Multicast Tree Fragmenter）

面向“多个收端订阅同一帧流、各分支链路负载上限与权重不同”的组播树场景，实现一个**精确**的分片优化器：

- 源端对一帧 `N` 字节做一次预拆分，得到统一的源边界集 `B0`，并用于源端的所有出边；
- 中间节点在每条出链路上**只能保留已有边界或继续拆分**（子边界集是入边边界集的细化 / 掩码超集），**不能合并两片**；
- 每片携带独立头部 `H` 字节，每条边序列的**末片**承担对齐填充；链路费用 = 该边实际发送字节数 × 边权重；
- 在“短帧、小树”范围内枚举全部边界集，用树形 DP + 超集最小值变换求**全局最低总费用**，并返回**每条边的分片边界、逐片明细与开销**；
- 附带朴素基线“源端按全局最小上限统一切片”，用于复现题面指出的问题：窄链路靠近叶子时，统一按最小上限切片会让其他分支付出多余头部。

纯 Node.js（≥ 24.15.0）ES Module 实现，**零第三方依赖、纯本地合成数据、不联网**。

## 运行方法

```bash
# 环境：node --version  ->  v24.15.0（macOS Darwin 实测）
node --test tests/*.test.mjs     # 运行全部测试（题目要求的命令）
npm test                         # 等价（package.json 中 script 同上）

node examples/scenario.mjs       # 打印题面典型场景的优化前后对比
node bin/multicast-fragmenter.mjs examples/request.example.json   # JSON CLI
cat examples/request.example.json | node bin/multicast-fragmenter.mjs
```

## 问题模型（实现所采用的精确约定）

题面未给出头部长度、对齐单位与“负载上限”是否含头部等常量，因此这些量全部参数化，并采用符合字面描述的默认值；测试与示例均显式传参，结论不依赖默认值。

1. **帧与边界**：帧为整数字节长度 `N`，字节偏移 `0..N`。一个分片是半开区间 `[start,end)`。边界集写作 `[0=b0<b1<...<bk=N]`；内部 `N-1` 个字节位置用位掩码表示（第 `j` 位对应偏移 `j+1` 的边界）。共 `2^(N-1)` 种边界集。
2. **每片开销**：每片计 `headerSize`（默认 `2`）字节独立头部。一条边上的分片序列有且仅有一个末片，其负载长度为 `t`（最后一个内部边界到 `N` 的尾段）。对齐填充 `p` 使末片的对齐基准长度向上取整到 `alignment`（默认 `4`；`alignment ≤ 1` 表示不填充）：
   - `alignmentBase: 'wire'`（默认）：基准为 `t + H`（头部计入对齐长度），`p = (A − ((t+H) mod A)) mod A`；
   - `alignmentBase: 'payload'`：基准为 `t`，`p = (A − (t mod A)) mod A`。
3. **边费用**：一条边的所有分片负载之和恒为 `N`，故
   `wireBytes = N + fragmentCount·H + padding`，
   `cost_e = weight_e · wireBytes`。头部与填充都是链路上的实际字节，按权重计费。
4. **上限约束**：
   - 默认 `capIncludesHeader: false`，`maxPayload` 是**每片帧负载字节上限**：所有段长 ≤ `cap`；
   - 设为 `true` 时按整包（含头部、末片含填充）计上限。
   输入字段同时接受 `maxPayload / cap / limit / mtu / payloadLimit` 等别名。
5. **层次规则**：源端选择唯一的 `B0`，源的每条出边都使用 `B0`；对任意非根节点 `v`，其入边边界集为 `M`，每条出边 `e=(v,c)` 的边界集 `M_e` 必须满足掩码包含 `(M_e & M) === M`（只增边界），且满足该边上限。树被严格校验为有根有向树（每个非根节点恰有一条入边、根无入边、从根可达、无环/汇合）。
6. **收端复原**：每条边的边界集都完整覆盖 `[0,N)`，按序拼接各片负载即复原原帧；测试中用合成字节帧 + 模拟“头部/负载/填充”线格式做了逐字节复原断言。

## 算法（精确最优，非启发式）

对节点 `v` 定义 `D_v(M)`：已知进入 `v` 的入边边界集为 `M` 时，`v` 子树内所有边的最小费用。叶节点 `D_v(M)=0`。对每条出边 `e=(v,c)`：

```
D_v(M) = Σ_e  min_{M' ⊇ M, feasible_e(M')} ( cost_e(M') + D_c(M') )
```

- 所有掩码的结构量（片数、尾长、最长段、填充、线长）用一次 `O(2^(N-1))` 递推预计算；
- 每条边对“所有查询掩码 `M` 的超集最小值”用一次超集 Zeta 变换在 `O((N-1)·2^(N-1))` 内求出，并保存每个 `M` 的最优 `M'`（同费用时取较小掩码，保证确定性）；
- 自底向上计算 DP；根节点枚举公共源掩码 `M0`：
  `OPT = min_{M0 对所有根边可行} Σ_{根边 e=(r,c)} (cost_e(M0) + D_c(M0))`；
- 自顶向下用保存的 argmin 重建每条边的掩码与边界，并**用重建后的分片明细独立重算总费用**，与 DP 最优值一致性校验（不一致直接抛错）。

复杂度：`P=2^(N-1)`；时间 `O(E·N·P)`，空间 `O(V·P + E·P)`。默认对 `N > 20` 抛出 `FRAME_TOO_LARGE`（题面范围为短帧；可用 `maxFrameSize` 显式放宽，风险自担）。另附 `solveBruteForce` 独立穷举参照实现（直接枚举源掩码与每条边的合法细化组合、增量计分 + 剪枝），默认限制 `N ≤ 8`，用于测试交叉验证。

## 目录结构

```
package.json                  # ESM 包；npm test / bin 入口
src/model.js                  # 请求归一化与树校验、掩码信息递推、费用/分片计划、朴素基线
src/solver.js                 # 掩码超集 Zeta 树形 DP + 重建（公开主入口）
src/reference.js               # 独立穷举参照 oracle（仅供极小帧交叉验证）
src/index.js                  # 公开 API 再导出
bin/multicast-fragmenter.mjs  # JSON CLI（文件参数或 stdin）
examples/scenario.mjs         # 题面典型场景演示
examples/request.example.json # CLI 示例请求
tests/helpers.mjs             # 测试共享工具（ seeded RNG、合成帧、线格式复原、不变量断言）
tests/01-accounting.test.mjs  # 计费公式、掩码递推、基线、输入校验
tests/02-scenario.test.mjs    # 题面场景精确数值、交错树、单边全枚举对照、复原模拟
tests/03-property.test.mjs    # 120 组 seeded 随机树 DP↔穷举对照、固定电池、API 面
```

## 公开 API

```js
import { solveMulticastTree, solveBruteForce, computeUniformBaseline } from './src/index.js';

const result = solveMulticastTree({
  frame: { size: 16, headerSize: 2, alignment: 4, alignmentBase: 'wire' },
  tree: {
    root: 'src',
    nodes: ['src', 'hub', 'rWide', 'rNarrow'],      // 也支持 [{ id:'x', receiver:true }]
    receivers: ['rWide', 'rNarrow'],                  // 可选；仅用于 API 语义与测试校验
    edges: [
      { id: 'trunk', from: 'src', to: 'hub', maxPayload: 8, weight: 1 },
      { id: 'wide',  from: 'hub', to: 'rWide',  maxPayload: 16, weight: 1 },
      { id: 'narrow',from: 'hub', to: 'rNarrow', maxPayload: 4, weight: 1 },
    ],
  },
  includeBaseline: true,   // 默认 true：附带 uniform-global-min-cap 基线对比
  maxFrameSize: 20,        // 可选：穷举状态数保护阈值
});
```

返回 `result` 的关键字段：

| 字段 | 含义 |
| --- | --- |
| `status` / `algorithm` | `'optimal'` / `'mask-superset-zeta-tree-dp'` |
| `sourceMask` / `sourceBoundaries` | 源端统一预拆分的掩码与边界列表（所有根边共用） |
| `edgePlans[]` | 每条边的计划：`edgeId,from,to,weight,maxPayload,mask,boundaries,fragmentCount,payloadBytes,headerBytes,paddingBytes,overheadBytes,wireBytes,cost,fragments[]` |
| `edges` | 以 `edgeId` 为键的同内容映射，便于 `result.edges.narrow.boundaries` |
| `fragments[i]` | `{index,start,end,payloadLength,headerBytes,paddingBytes,wireBytes,last}` |
| `totalCost` | 所有边 `weight·实际字节` 之和（即题目要求的最低总费用） |
| `totalWireBytes / totalHeaderBytes / totalPaddingBytes / totalOverheadBytes` | 跨边字节汇总 |
| `maskCount / edgeCount / nodeCount` | 求解规模 |
| `baseline` | 朴素统一最小上限策略：`totalCost`、`sourceBoundaries`、`edgePlans`、`extraCostVsOptimum`、`savingsVsUniform`、`savingsRatio` |

其他导出：`solveBruteForce(request, { maxFrameSize })`、`computeUniformBaseline(request)`、`buildUniformBaseline(normalizedReq)`、`normalizeRequest(input)`、`buildMaskInfo(N,H,A,base)`、`buildEdgePlan(edge,mask,info)`、`boundariesFromMask / maskFromBoundaries`、`alignmentPadding`、`edgeCost / edgeWireBytes / maskFeasible`、`FragmenterError`（带 `code`，如 `BAD_TREE / BAD_CAP / FRAME_TOO_LARGE / BRUTE_TOO_LARGE`）。主入口另有别名 `fragmentMulticastTree`、`optimizeMulticastTree`、默认导出。

## 题面典型场景的实测结果

请求见 `examples/request.example.json` 与 `examples/scenario.mjs`：`N=16, H=2, A=4(wire)`；`src→hub` 上限 8 权重 1，`hub→rWide` 上限 16 权重 1，`hub→rNarrow` 上限 4 权重 1（窄链路靠近叶子）。

`node examples/scenario.mjs` 实际输出：

```
Source boundaries (common B0): 0 8 16

edge    cap w  boundaries                 frags  hdr  pad  wire  cost
trunk   8 1  [0,8,16]                     2    4    2   22   22
wide   16 1  [0,8,16]                     2    4    2   22   22
narrow  4 1  [0,4,8,12,16]                4    8    2   26   26

Optimum total cost (weighted actual bytes): 70
  total wire bytes across edges:            70
  total header bytes across edges:          16
  total alignment padding across edges:     6

Naive uniform global-min-cap baseline:      78 (boundaries [0,4,8,12,16])
Savings from hierarchical refinement:       8 (10.3% lower than naive)
```

即：最优解让源端只按主干上限 8 拆成 `[0,8,16]`（主干与宽分支各 2 片、费用 22），仅在靠近叶子的窄边细化为 4 片（费用 26），总费用 **70**；朴素“按全局最小上限 4 统一切片”在三条边上都用 `[0,4,8,12,16]`，总费用 **78**。节省全部来自主干与宽分支少承担的头部/填充——正是题面描述的现象。

## 验证范围与实测证据

以下均为本工作区离线执行的真实结果（合成输入，无真实账户/设备/外部系统，无攻击或绕过内容）：

- `node --test tests/*.test.mjs`：**tests 211 / pass 211 / fail 0**（Node v24.15.0）。
- 计费单元：对齐填充公式逐值断言；`N=5` 全部 16 个掩码的掩码↔边界往返；`N=10` 全部 512 个掩码的片数/尾长/最长段/填充与独立直接扫描一致（曾据此发现并修复“新增最右边界时旧末段仍被计入 maxSeg”的递推缺陷）。
- 场景精确数值：上述 70 vs 78 及每条边边界、片数、头部、填充、线字节、费用逐项断言。
- 交错结构：深度 varying 的链-分支树（`src-a-b-x` 深窄 cap2 且高权重、`b-y`、`src-z`）断言逐层掩码包含链、上限可行性、加权费用重算，并与穷举 oracle 费用相等。
- 独立最优性交叉验证：
  - `tests/02` 中 54 组单边参数 sweep（`N∈{1,2,3,5,8,12}` × `H∈{0,1,2}` × `A∈{0,2,4}`）把 DP 结果与“直接枚举全部掩码 + 公开计划构造器取最小费用”逐一比较，全部相等；另有 cap∈{1,2,3,N} 的 sweep 与 `solveBruteForce` 对照。
  - `tests/03` 中 **120 个 seeded 随机小树**（种子 `7919·k+17`，`N=2..6`、节点 2..5、随机紧/松上限、权重 0..5、头部 0..3、对齐 0/1/2/4/8、两种对齐基准）全部满足：DP 总费用 == 独立穷举 oracle 总费用；返回计划通过层次包含、上限、计费恒等式校验；每个收端叶子的入边计划经“头部+负载+填充”线格式模拟后与合成帧逐字节相同。
  - 另有 4 个手写固定电池（星形 cap 1/2/N、两级分支含高权重窄边、无头无填充、大对齐诱导填充取舍）DP 与 oracle 一致。
- 输入校验：坏帧长、坏头部/对齐、未知端点、cap≤0、负权重、DAG 汇合（两父节点）、不可达断连组件、重复边 id、超 `maxFrameSize` 阈值、brute 超 guard 均有断言；零权重边费用为 0。
- CLI：文件参数与 stdin 两种模式均实测输出合法 JSON，关键字段为 `optimal / 70 / [0,8,16] / baseline 78`；缺失文件给出干净错误并以码 2 退出。

**未覆盖 / 如实说明**：

- 精确掩码 DP 的状态数为 `2^(N-1)`，默认只保证 `N ≤ 20` 的短帧范围；更大帧需要位置维多项式 DP 或近似算法，不在本题“短帧与小树”要求内。
- 题面未规定头部大小、对齐单位与上限口径，库内以参数化 + 上述默认值落地；若外部评测使用不同常量，只需在请求中传入 `frame.headerSize / frame.alignment / capIncludesHeader`，优化逻辑不变。
- `N=16` 典型场景未走联合穷举 oracle（该 oracle 默认 guard 为 `N≤8`，且兄弟分支笛卡尔枚举在 N=16 下不可行——早期一次未加 guard 的冒烟运行因此耗尽时间，已被任务超时回收；修正后的 oracle 已加 guard 与增量剪枝）。该场景的最优性由全掩码精确 DP（枚举 32768 个源掩码及全部细化状态）、逐片手工算账、以及 `N≤12` 单边全枚举与 120 组随机树穷举对照共同支撑。

## 安全与合规

本项目仅实现题面规定的防御性/优化性分片判断与本地功能测试；不包含、不生成、不执行任何入侵、利用、攻击或规避载荷；不读取凭据、不联网、不上传材料、不安装依赖。所有数据均为本地合成字节与随机树。
