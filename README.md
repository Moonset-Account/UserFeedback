# 网关主题首段改写规则的发布前终止性核查

网关把消息主题的**首段**按规则替换成 **0~2 个新段**，其余主题段保持原序，
随后在同一网关继续匹配；进入转发（`forward`）或丢弃（`drop`）状态即停止。
本包在规则发布前核查：对每个允许的起始主题，**所有可选规则路径**是否都能
最终停在转发或丢弃状态。任一存在无限改写或卡死的起点，整组规则即不可发布。

## 为什么不能只做“相同主题重复”检测

规则可以反复给主题**增加层级**。例如 `(q0, a) -> (q0, [a, b])` 配合
`(q0, b) -> (q0, [])`：

```
a -> a/b -> a/b/b -> a/b/b/b -> ...
```

栈（主题层级）无限增长，**任何两个完整主题都不相同**，朴素的“配置完全重复”
检测永远发现不了循环。本实现把系统建模为**下推系统**（有限网关状态 + 栈式主题），
用帧摘要不动点做可判定的完整分析，而不是枚举可能无限的具体主题。

## 算法概述

节点 = `(非终止网关状态 q, 字典段 a)`，即一个“待处理帧”。在有限节点空间上求：

- `R(q,a)`（最小不动点）：从帧 `(q,a)` 出发、该帧最终弹空时可达的非终止状态集合；
- `T(q,a)`（最小不动点）：是否存在某条路径进入转发/丢弃；
- `S(q,a)`（最小不动点）：是否存在某条分支在帧内卡死（无规则可用或主题耗尽）；
- 帧依赖边 `n -> m`：`n` 的某条改写路径需要先处理子帧 `m`；
- `D(q,a)`（**最大不动点**）：从“全部为真”出发，反复删除“所有依赖边都指向
  必终止节点”的节点；最终仍为真的节点恰好是能在依赖图上走到环、即存在
  **无限改写路径**的帧。

对整条起始主题，再按帧聚合所有分支：

- 任一帧 `D` 为真 => `non-terminating / divergent`（不可发布）；
- 否则任一分支 `S` 为真或主题在非终止状态耗尽 => `non-terminating / stuck`；
- 所有分支都进入转发/丢弃 => `terminating`（可发布）。

对发散裁决额外给出两层**可展开的循环解释**：

1. `abstractCycle`：依赖图上的抽象帧环及闭合规则；
2. `concreteExpansion`：迭代式 DFS 找到的具体展开，区分
   - `exact-repeat`：配置精确重复的零增长循环；
   - `suffix-growth`：同一处理帧在更深栈位重现、层级净增加的循环
     （主题永不完全相同的情形），并给出 `before/after/path/depthGain`。

环判定只在当前路径的**活动祖先帧**上进行：同帧同栈长为精确重复，同帧且祖先
栈长更小为无限嵌套；同帧但祖先栈长更大只是外层弹空后露出的内层子帧，不是循环。

## 公开 API

### `checkTermination(config)`

输入：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `segmentDictionary` | `string[]` | 有限段名字典（必填、非空；别名 `dictionary`） |
| `rules` | `object[]` | 规则列表，见下 |
| `startTopics` | `(string \| string[])[]` | 允许的起始主题；字符串按 `/` 切段，也可直接传段数组 |
| `initialState` | `string?` | 起始网关状态，缺省取第一个非终止状态 |
| `terminalStates` | `string[]?` | 终止状态，缺省 `['forward','drop']` |

每条规则：

```js
{
  id: 'r1',                                   // 可选，缺省 r<下标>
  gatewayState: 'q0',                         // 适用的网关状态（别名 state）
  headSegment: 'a',                           // 匹配的主题首段（别名 head/match）
  nextGatewayState: 'q1',                     // 改写后的网关状态（别名 nextState）
  replacementSegments: ['b', 'c'],            // 0~2 个新段（别名 replacement/replaceWith，
                                              // 也支持 "b/c" 字符串）
}
```

替换段超过 2 个、规则或起点引用字典外段名、空字典/空起点、`initialState`
为终止状态等情况会抛出带中文信息的 `TypeError`/`RangeError`。

返回：

```js
{
  publishable: false,                 // 所有起点都终止才为 true
  initialState: 'q0',
  terminalStates: ['forward', 'drop'],
  results: [
    {
      verdict: 'non-terminating',     // 'terminating' | 'non-terminating'
      publishable: false,
      reason: 'divergent',            // 'all-branches-terminal' | 'divergent' | 'stuck'
      topic: 'a',
      loop: {                         // reason === 'divergent' 时存在
        abstractCycle: { frame: [...], closingRuleId, edge },
        concreteExpansion: {
          kind: 'suffix-growth',      // 'suffix-growth' | 'exact-repeat'
          path: [{ ruleId, state, topic }],
          before: { state, topic },
          after: { state, topic },
          depthGain: 1,
        },
        note: '...',
      },
      // reason === 'stuck' 时为 stuckAt: { state, topic, path }
    },
  ],
  summaries: { nodeCount, divergentFrames: [{ state, head }] },
}
```

另有命名导出 `DEFAULT_TERMINAL_STATES` 与默认导出 `checkTermination`。

### 最小示例

```js
import { checkTermination } from './src/termination.mjs';

const report = checkTermination({
  segmentDictionary: ['a', 'b'],
  initialState: 'q0',
  startTopics: ['a'],
  rules: [
    { gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0',
      replacementSegments: ['a', 'b'] },                // 持续增加层级
    { gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0',
      replacementSegments: [] },
  ],
});
// report.publishable === false
// report.results[0].reason === 'divergent'
// report.results[0].loop.concreteExpansion.kind === 'suffix-growth'
```

## 运行方法

要求 Node.js **v24.15.0**（题目指定）。无任何第三方依赖。

```bash
# 单元测试（题目指定的入口）
node --test tests/*.test.mjs

# 随机交叉对拍：朴素迭代 DFS 参考实现 vs 帧摘要实现
node tests/cross-check.mjs          # 400 个 2 状态×3 段随机系统
node tests/cross-check-large.mjs    # 500 个 4 状态×4 段随机系统（含性能断言）
```

> 本机默认 `node` 若是无内置 test runner 的旧版本（如 v16），可使用仓库自带的
> 零依赖兼容垫片运行同一套单元测试，不接触网络、不安装依赖：
>
> ```bash
> node --experimental-loader ./tests/_shims/loader.mjs tests/run-shim.mjs
> ```
>
> 垫片只在旧版 Node 上把 `node:test` 重定向到本地最小实现；在 v24.15.0 上请
> 始终使用原生 `node --test`，垫片不会被加载。

## 验证范围（全部基于本地合成数据，离线执行）

`tests/termination.test.mjs`（26 个用例）覆盖：

1. **正常终止**：弹空进入 `forward`/`drop`、终止状态上的规则不再触发、自定义终止状态；
2. **题目核心**：层级持续增长且主题从不完全相同（`a -> a/b -> ...`）仍判发散，
   并给出 `suffix-growth` 的可展开解释；另用独立手工模拟器交叉验证 50 步内主题互不重复；
3. **精确重复循环**：零增长的 `a -> b -> a` 识别为 `exact-repeat`；
4. **多可选规则的普适性**：一条终止 + 一条发散 => 不可发布；分别进 `forward`/`drop` => 可发布；
   一条终止 + 一条卡死 => 不可发布（`stuck`）；
5. **卡死边界**：首段无规则、最后一段弹空停在非终止状态（主题耗尽）、尾段无规则；
6. **规则交错**：跨网关状态的帧相互嵌套才构成的环（单看每条规则都不像循环）；
   暂时增长但最终全部弹空终止的系统不被误判；两符号替换在不同分支上分别终止/发散的精确聚合；
7. **多起点逐点裁决**与字符串/段数组两种主题写法等价；
8. **输入校验**：替换段 >2、字典外段名、空字典/空起点/非法段名、终止状态作为 `initialState`；
9. **性能烟雾测试**：有限状态/字典下快速收敛，结论与手工推演一致；
10. 发散解释必须同时含抽象环与引用真实规则 id 的具体展开，卡死轨迹可逐步人工复核。

随机交叉验证（`cross-check*.mjs`，共 **900 个独立随机规则系统**）：参考实现
不使用任何摘要/不动点逻辑，直接在具体配置上做迭代 DFS（路径局部帧环检测，
区分精确重复、后缀增长、内层子帧与弹空卡死），与 `checkTermination` 的裁决
**逐系统全部一致**，且终止/发散/卡死三类结果在样本中均有充分覆盖。

## 边界与限制（如实记录）

- 具体展开 DFS 设有探索上限（默认 4000 个配置）。理论上 `D` 的最大不动点
  判定是完备的；只有在极少数分支极多的系统上具体轨迹可能未在预算内给出，此时
  `concreteExpansion` 为 `null`，但 `abstractCycle` 仍给出抽象环，`note` 会如实说明。
- 主题段名与状态名均为非空字符串；主题字符串以 `/` 分隔，空段会被忽略或在数组
  形式下报错。
- 本包只做题目规定的防御性终止性判定，不含任何利用、入侵或绕过载荷，也不访问
  网络或真实系统。
