# 二进制前缀自适应枚举计划器（Adaptive Prefix Enumeration Planner）

一条设备总线只有一个应答窗口：控制器每轮询问一个二进制前缀，总线对该前缀范围内的在线设备给出且仅给出三种观测：

- `empty`：范围内没有在线设备；
- `single`：范围内恰有一台设备，回包携带其完整地址；据此可直接排除同一前缀范围内的其余地址；
- `collision`：范围内至少两台设备，回包碰撞、地址不可解码。

已知可出现的地址表 `A` 与在线设备数量上下界 `minDevices ≤ |S| ≤ maxDevices`。
本仓库实现一个**精确的自适应询问树（决策树）优化器**：在所有合法上线集合
`S ⊆ A`（满足数量界）中，最小化最优树上的**最坏累计耗时**，并返回最慢实例
逐轮的前缀、上一轮前缀、共用位数、各代价分量与观测，供核查。

全部代码仅使用 Node.js 24 内置模块，**无第三方依赖、无网络访问**；所有验证数据均为本地合成的二进制地址表。

## 运行方法

要求 Node.js ≥ 24（开发与实测版本：`v24.15.0`）。

```bash
# 运行全部测试（tests/*.test.mjs，node:test）
node --test tests/*.test.mjs
# 或：npm test

# 运行内置合成演示（黄金用例：4 个 2 位地址，设备数 1..2）
node src/cli.js demo            # 文本报告：最优树 + 最慢实例逐轮观测
node src/cli.js demo --json     # 完整 JSON 报告

# 自定义合成用例
node src/cli.js --addresses 000,001,010,100 --min 1 --max 2 \
  --model trie-distance --window 1 --bit 1 --json
node src/cli.js --input case.json
```

`case.json` 的字段即下面 `planEnumeration(options)` 的参数。

## 公开 API

```js
import { planEnumeration } from './src/index.js';

const plan = planEnumeration({
  addresses: ['00', '01', '10', '11'], // 已知地址表（非空、互不相同的 0/1 串）
  minDevices: 1,                        // 设备数下界，默认 0
  maxDevices: 2,                        // 设备数上界，默认 addresses.length
  cost: { model: 'trie-distance', windowCost: 1, bitCost: 1 }, // 见下
  // cost 也可以是任意加法代价函数：(prefix, previousPrefix | null) => number
});

plan.optimalWorstCost;        // 最优询问树的最坏耗时（DP 精确值）
plan.tree;                    // 最优树节点（JSON 安全）：
                              //   内部节点 { leaf:false, query, queryPrefixId, cost,
                              //             branches:[{ observation, edgeCost, child }] }
                              //   叶子     { leaf:true, cost:0, mask }（mask 为在线集合位掩码）
plan.verification;            // { legalInstanceCount, exhaustiveMaxCost,
                              //   optimalMatchesExhaustive, slowestInstanceCount }
plan.slowest;                 // 一个最慢实例的逐轮核查轨迹：
                              // { instance:{mask,addresses}, totalCost,
                              //   rounds:[{ round,prefix,previousPrefix,sharedBits,
                              //            switchCost,windowCost,roundCost,
                              //            observation:{type,address},cumulativeCost }],
                              //   termination:{ reason, upperBoundDecisive, ... } }
plan.slowestTraces;           // 所有并列最慢实例的轨迹
plan.stats;                   // DP 状态数/查询评估数等性能统计
```

其他导出：`solveEnumeration`（返回带上下文的内部解）、`verifySolved` /
`walkInstance` / `evaluateTreeOnMasks`（在任意实例上执行树并核查）、
`buildPrefixContext` / `observationForMask` / `filterBeliefByObservation` /
`enumerateLegalMasks`（前缀 Trie 与三值观测原语）、代价工厂
`createTrieDistanceCost` / `createSuffixResendCost` / `createFlatRoundCost`、
基线 `buildSequentialTree` / `evaluateSequentialBaseline`、错误类型 `PlannerError`。

### 代价模型（对题面“代价取决于与上一个前缀共用的位数”的具体化）

题面只规定代价依赖共用位数，未给唯一公式，因此代价被设计为可注入的加法边代价，
优化器对任意 `c(p, prev)` 精确求解。默认模型 `trie-distance`：

```
roundCost(p, prev) = windowCost + bitCost * (|p| + |prev| - 2·lcp(p, prev))
```

- `lcp` 为两个前缀的最长公共前缀位数；首轮机 `prev = ""`（根前缀），故首询代价
  含整个前缀长度；
- 第二项是二进制 Trie 中两个前缀节点间的边数（即“未共用部分”的长度），是一个
  度量，满足三角不等式；每轮另有一个应答窗口固定开销 `windowCost`（默认 1）；
- 另有 `suffix-resend`（只计目的前缀超出公共部分的后缀长度
  `|p| - lcp(p,prev)`）与 `flat`（每轮固定代价，等价于最小化最坏轮数）两种预设，
  测试对三种模型都做了独立 oracle 比对。

## 算法

1. 由地址表构造二进制前缀 Trie，查询集合为根 `""` 与所有地址的全部前缀
   （`|Q| ≤ 1 + Σ|a|`），并预算每个前缀覆盖的地址位掩码。
2. 枚举全部合法在线集合掩码（数量受 `[minDevices,maxDevices]` 约束，
   `n ≤ 20` 的硬校验；精确搜索实际建议 `n ≤ 8`，见验证范围）。
3. 信念状态 = 与逐轮观测一致的合法掩码集合；状态键为“排序后的信念 + 上一前缀
   id”（切换代价只依赖相邻两轮前缀）。
4. 记忆化极小极大递推：
   `V(B,prev) = min_p max_O [ c(p,prev) + V(B_O,p) ]`，
   信念退化为单个合法集合时 `V=0`。每次“有信息”的询问都把信念切分为至少两个
   严格更小的子信念，故递归是 DAG。单观测类的无信息询问被跳过（在默认度量代价下
   可由三角不等式证明删除它不增代价）。
5. 数量界与单地址排除直接体现在信念收缩中：例如已确认 `maxDevices` 台设备后，
   其余候选地址被上界强制离线，信念立即唯一、最后一次询问被免除；
   `plan.slowest.rounds[*].termination` 与 `termination.upperBoundDecisive`
   会标注这一点。
6. 对最优树用**全部合法实例**逐条实际行走，断言每个实例都被正确识别、逐轮代价
   行求和等于轨迹总额、穷举最大代价等于 DP 最优值，并据此选出最慢实例轨迹。

### 可识别性防御

若地址表是**混合长度**且某个表地址恰好是另一些表地址的真前缀（例如
`101` 与 `1010/1011` 同时入表），在后者同时在线并碰撞时，三值观测可能永远无法
区分短地址是否在线——任何匹配短前缀的询问也命中其长后缀。此时不存在能枚举所有
合法集合的询问树，`planEnumeration` 会在搜索前用全观测向量分组并抛出
`PlannerError: ... not identifiable ...`，而不是返回错误计划。**等长地址表**
（题面“二进制地址表”的通常设定）通过查询完整地址即可单点隔离，恒可识别。

## 目录结构

```
package.json            # ESM、npm test 脚本、Node >=24
README.md               # 本说明
examples/golden.json    # CLI --input 可用的合成黄金用例
src/cost.js             # 共用位数 / Trie 距离 / 三种代价模型与归一化
src/prefix.js           # 地址校验、前缀 Trie、三值观测、合法掩码、可识别性检查
src/planner.js          # 精确记忆化 minimax 规划器 + 公开报告
src/simulate.js         # 单实例行走、全量核查、终止原因分类、轨迹序列化
src/baselines.js        # 顺序全地址链基线（前缀无关表上的可行对照）
src/index.js            # 公开 API 出口
src/cli.js              # 命令行 demo / 自定义用例
tests/oracle.mjs         # 独立参考 oracle（不导入 src）+ 合成数据生成器
tests/planner.test.mjs  # 观测原语、黄金用例、边界、交错/局部性、代价模型、README
tests/optimizer-oracle.test.mjs # 显式矩阵 + 种子随机 + n=8 规模与独立 oracle 对拍、基线支配
tests/cli.test.mjs      # 以子进程实际运行 CLI
```

## 验证范围与实测证据

- 实测命令与结果（本机 Node `v24.15.0`，macOS）：
  - `node --test tests/*.test.mjs`（等价 `npm test`）：**tests 45 / pass 45 / fail 0**，
    含 n=8 规模对拍的整轮墙钟约 3.6 秒；
  - `node src/cli.js demo`、`node src/cli.js demo --json`、
    `node src/cli.js --input examples/golden.json`、
    `node src/cli.js --addresses ... --min ... --max ...` 均实际运行通过，
    且 `tests/cli.test.mjs` 以子进程方式断言了关键输出与 JSON 结构。
- 测试全部基于本地合成二进制地址表与确定性种子随机数据，不接触真实账户、设备或网络。
- 已覆盖的合成场景：
  - 观测原语：空 / 单地址（携带地址）/ 碰撞，以及单地址回包对同范围其余地址的排除
    （手算过滤集合 `[1,5,9,13]` 断言）；
  - 手工可算黄金用例 `A=[00,01,10,11]`、`min=1,max=2`、默认代价：DP 最优最坏
    代价 **5**、根询问 `0`、最慢实例 `{00}` 的两轮轨迹
    `0→single(00),cost2` 与 `1→empty,cost3`（累计 5），并断言 10 个合法集合
    全部识别正确、两次运行树 JSON 完全一致；`{00,01}` 在一轮 `0→collision`
    后因上界 2 终止（`upperBoundDecisive=true`，观测仅余 4 个候选）；
  - 边界：`n=1` 含空集（最慢轨迹即空实例）、数量界钉死全集/空集时零询问
    （树为叶子、`optimalWorstCost=0`）、`maxDevices=1` 根单询问即完成、
    全界下空实例全程 `empty`、上界免除末问使同一表最优值从 9 降到 4
    （`CAP_TABLE=[000,001,010,100]`，`[1,2]` vs `[1,4]`，并存在多条
    `upperBoundDecisive` 轨迹）；
  - 交错与前缀局部性：聚簇 + 远端地址表 `[000,001,010,111]` 上，代价感知
    规划器严格优于顺序全地址链基线；三种代价模型（trie-distance /
    suffix-resend / flat）与任意自定义加法函数均通过独立 oracle 对拍；
    flat 模型下还断言加权最优值不小于纯轮数最优值；
  - 优化性对拍：**11 个显式矩阵用例**（含黄金、上限、混合长度可识别表、三种
    代价模型）+ **6 个种子随机固定长度表**（n=2..6，三种代价模型、多种数量界）
    + n=7（112 个合法集合）与 **n=8 四位表（238 个合法集合）** 规模用例，
    规划器最优值与不导入 `src` 的独立参考 oracle
    （`tests/oracle.mjs`，独立实现前缀/观测/记忆化极小极大）完全相等，且
    `planEnumeration` 内部对全部合法实例逐条行走核查
    （`optimalMatchesExhaustive=true`、身份识别无误、逐轮代价行求和等于总额）；
    前缀无关表上规划器最优值 ≤ 顺序链基线最大代价且基线也全部识别正确；
  - 防御与报错：空表/空地址/非法字符/重复地址/越界或倒置数量界/未知代价模型
    均抛 `PlannerError`；不可识别的嵌套混合长度表（如
    `[011,1011,1010,001,1001,0010,00,101]`）被明确拒绝并给出歧义示例；
  - 性能摸底（开发期脚本实测，脚本已清理，数字留档）：数组信念 DP 在
    n=6（63 合法集）约 40 ms；n=8（238 合法集，约 10.1 万 DP 状态）约
    1.5 秒；n=10（837 合法集，约 100 万 DP 状态、2200 万次查询评估）约
    25 秒。因此测试套件把 oracle 对拍上限放在 n=8 且整包 3.6 秒可完成；
    更大空间应收紧数量界或改用更强的状态压缩/剪枝。
- 未做的事：未连接任何真实总线/账户/设备，未使用网络或第三方依赖（仅 Node
  内置模块）；未实现也未运行任何攻击、利用或绕过载荷。本任务是离线组合优化
  与功能验证；上述结论均来自本仓库自带断言与实际命令执行。
