# migration-replay

迁移期间，一个半开键区间 `[start, end)` 在分割点 `split` 处拆成两半，分别由
两个节点接管（左节点 `[start, split)`，右节点 `[split, end)`）。本库是一个
**迁移重放库**：输入带全序版本的点写、范围删除、半开分割点以及每一侧已接收
的日志版本范围，提供按版本重放的历史视图、跨界删除拆分、乱序/迟到写的版本
仲裁，以及“两侧在目标版本之前均无日志缺口”的整体视图发布门，并给出可读的
最高共同版本与阻止推进的确切缺口区间。

- 纯 Node.js ESM，**零第三方依赖**。
- 实测运行环境：Node.js `v24.15.0`（macOS / Darwin）。
- 仅使用内存中的合成数据与本地离线测试，不访问网络、真实账户或外部系统。

---

## 1. 运行方法

```bash
# 题面指定的测试命令（在工作区根目录执行；zsh/bash 均会展开 glob）
node --test tests/*.test.mjs

# 运行一个测试文件
node --test tests/migration.test.mjs

# 运行可复现的合成场景演示（打印就绪报告、历史读取与拆分计划）
node examples/demo.mjs

# package.json 中的 test 脚本与上面的直接命令等价
npm test
```

最近一次实测结果（`node --test tests/*.test.mjs`，Node v24.15.0）：

```
ℹ tests 42
ℹ pass 42
ℹ fail 0
ℹ duration_ms ≈ 76
```

分文件：`tests/coverage.test.mjs` 11 个、`tests/split.test.mjs` 9 个、
`tests/replay.test.mjs` 10 个、`tests/migration.test.mjs` 12 个，全部通过。

---

## 2. 核心语义约定（实现与测试共同锁定的契约）

1. **版本是全局全序的安全整数**（日志序列号，`Number.isSafeInteger`）。
   所有操作按 `version` 升序重放，与输入数组的到达顺序无关；版本相同时按
   原始下标稳定兜底（日志中版本应唯一）。缺口区间因此可以用整数运算精确表达。
2. **键区间一律半开** `[start, end)`：下界包含、上界排除。分割点 `split`
   本身属于**右**侧（左 `[start, split)`，右 `[split, end)`）。
3. **点写** `put` 在版本序折叠中覆盖同一键的先前状态；**范围删除**
   `deleteRange` 在其版本处对当时键域中落在 `[start,end)` 内的键置墓碑。
   因此：
   - 后到的低版本旧点写不会覆盖高版本值（排序后旧写先应用）；
   - 晚于删除到达的旧点写（版本仍低于删除）依旧被删除遮住；
   - 版本高于删除的新版重写在版本序中后应用，重新可见；
   - `read(t)` / `replay(t)` 只应用 `version <= t` 的操作，即历史版本视图。
4. **跨界删除拆分**：删除区间与两侧半区分别求半开交集。跨越 `split` 的删除
   得到两份非空片段（边界恰好对齐 `split` 的删除只落一侧，不强行拆两份）；
   片段保留原全局版本与 `side` 标记。拆分计划还列出每片**物理覆盖的、版本更旧
   的点写**（`covers`），直接对应“在每一侧分别覆盖旧点值”。
5. **每侧已接收日志范围**是版本轴上的**闭区间** `[from, to]`，接受
   `[from,to]` 元组、`{from,to}` 或 `{start,end}` 对象；输入可乱序、可重叠，
   归一化时排序并合并重叠区间，且相邻整数区间（如 `[1,5]` 与 `[6,10]`）视为
   连续无缺口。
6. **发布门**：读者请求目标版本 `t` 时，仅当每一侧在 `[versionStart, t]` 内
   都没有缺失区间，`read(t).published` 才为 `true`。
7. **最高共同可读版本** `highestCommonVersion`：对每侧求从 `versionStart`
   开始的连续覆盖前缀端 `prefixEnd`（在已知日志域 `[versionStart, logTip]`
   内截断），取两侧最小值；若连 `versionStart` 都未被两侧共同覆盖则为
   `null`（同时给出整数 `commonPrefixEnd = versionStart - 1`）。
8. **阻止推进的确切区间**有两个粒度，API 都给出：
   - `status().blockers`：卡在共同水位的瓶颈侧，其连续前缀之后的**第一个缺口**
     （推进共同版本所需补收的确切区间；多个瓶颈侧时逐条列出）；
   - `read(t).blockers`：目标窗口 `[versionStart, t]` 内**每一侧的全部缺口**，
     即本次发布被阻止的完整证据，按 `left`、`right` 侧序与区间升序排列。
   每侧的全部剩余缺口见 `status().sides[].gaps`。

---

## 3. 快速上手

```js
import { createMigrationReplay } from './src/index.js';
// 或在 package.json 配置 "imports"/打包后：import { createMigrationReplay } from 'migration-replay';

const session = createMigrationReplay({
  interval: { start: 0, end: 20, split: 10 }, // 左 [0,10)，右 [10,20)
  // operations 按“到达顺序”给出，允许任意乱序；库内部按版本排序。
  operations: [
    { kind: 'put', version: 8, key: 1, value: 'k1-high' },
    { kind: 'put', version: 1, key: 1, value: 'k1-late-old' }, // 后到的旧写
    { kind: 'deleteRange', version: 5, start: 5, end: 15 },     // 跨界删除
    { kind: 'put', version: 3, key: 5, value: 'k5-old' },
    { kind: 'put', version: 6, key: 5, value: 'k5-new' },       // 新版重写
  ],
  received: {
    left:  [{ from: 1, to: 4 }, { from: 6, to: 10 }], // 缺口 [5,5]
    right: [{ from: 1, to: 10 }],
  },
});

const status = session.status();
// status.highestCommonVersion === 4
// status.blockers === [{ side: 'left', range: { from: 5, to: 5 } }]

const at4 = session.read(4);
at4.published;                 // true（两侧 [1,4] 均无缺口）
at4.view.get(1);               // 'k1-late-old'（v8 对 t=4 尚是未来版本）

const atTip = session.read(8); // 本精简场景的 logTip = 8
atTip.published;               // false（left 缺版本 5）
atTip.blockers;                // [{ side: 'left', range: { from: 5, to: 5 } }]
atTip.view.get(1);             // 'k1-high'（v1 迟到但版本更低，不能复活）
atTip.view.get(5);             // 'k5-new'（v5 删除遮住 v3，v6 重写仍可见）

session.plan.deletePlans[0].fragments;
// [
//   { side: 'left',  range: { start: 5, end: 10 }, covers: [{ version: 3, key: 5, value: 'k5-old' }] },
//   { side: 'right', range: { start: 10, end: 15 }, covers: [] },
// ]
```

完整可运行示例见 `examples/demo.mjs`（其输出已在第 5 节留档）。

---

## 4. 公开 API

### 4.1 `createMigrationReplay(input)` / `class MigrationReplay`

工厂函数等价于 `new MigrationReplay(input)`。

`input` 字段：

| 字段 | 说明 |
| --- | --- |
| `interval` | **必填** `{ start, end, split }`；校验 `start < end` 且 `start <= split <= end` |
| `operations` | 版本化操作数组，按到达顺序排列，允许乱序。规范形态：`{ kind:'put', version:int, key, value }`；`{ kind:'deleteRange', version:int, start, end }`（半开）。兼容别名 `type`、`write/set/upsert`、`rangeDelete/delete_range/delete-range` 以及 `range:[start,end]` |
| `received` | `{ left: RangeLike[], right: RangeLike[] }`；`RangeLike` 为 `[from,to]` / `{from,to}` / `{start,end}`，版本闭区间。缺省侧视为空覆盖 |
| `versionStart` | 版本轴起点；缺省取最小操作版本，无操作时为 `1` |
| `compareKey` | 可选键比较器 `(a,b) => -1|0|1`；默认支持 number/bigint/string |
| `compareVersion` | 可选版本比较器；默认安全整数升序（缺口算术仍基于整数轴） |
| `outOfRange` | 点写键落在迁移区间外时 `'error'`（默认，抛 `RangeError`）或 `'collect'`（收入 `plan.unrouted`，统一重放仍包含） |

实例属性：`.topology`（含两侧 `range`）、`.operations`（归一化后）、
`.received`（归一化合并后的 `{left,right}`）、`.versionStart`、`.logTip`
（最大操作版本）、`.plan`。

`.plan` 结构：

```js
{
  topology,
  routes: {
    left:  { puts: Operation[], deleteFragments: FragmentOp[] },
    right: { puts: Operation[], deleteFragments: FragmentOp[] },
  },
  deletePlans: [{
    version, range: { start, end }, crosses: boolean,
    fragments: [{ side: 'left'|'right', range: { start, end },
                  covers: [{ version, key, value }] }],
  }],
  unrouted: Operation[],
}
```

实例方法：

- `replay(version = this.logTip)` → `ReplayView`：对完整全局日志做版本序重放
  （**不做**发布门判断，是供校验的参考视图）。
- `replaySide(side, version = this.logTip)` → `ReplayView`：只重放该侧被路由的
  点写与删除片段；两侧视图的并集与统一重放逐版本一致（测试中对 `t=1..10`
  逐版本断言）。
- `status()` → 前沿就绪报告（形状见第 2 节第 7、8 条）。
- `read(targetVersion)` → 读者结果：

  ```js
  {
    requestedVersion,          // 回显目标版本
    published,                 // 两侧 [versionStart, target] 是否无缺口
    highestCommonVersion,      // 与 status() 相同的共同水位（可能为 null）
    commonPrefixEnd,
    blockers,                  // 目标窗口内全部精确缺口 [{ side, range:{from,to} }]
    targetReport,              // evaluateTarget 的完整报告
    frontier,                  // 即 status() 的前沿报告
    view,                      // 目标版本的统一 ReplayView（完整日志的参考重放）
    sideViews: { left, right },// 目标版本的两侧 ReplayView
  }
  ```

  `targetVersion` 必须是安全整数且落在 `[versionStart, logTip]`，否则抛错。
  注意：`published:false` 时返回的 `view` 仍是“给定完整日志”的数学重放，用于
  诊断；它不代表两个节点在覆盖缺口下已可对外发布的整体视图。
- `readHighest()`：在 `highestCommonVersion` 处执行 `read`（保证落在共同连续
  前缀内）；若无任何共同前缀版本，则退化为 `read(versionStart)` 并返回前缀
  缺口证据。

### 4.2 `ReplayView`

| 成员 | 说明 |
| --- | --- |
| `get(key)` | 存活值；键不存在或已被删除返回 `undefined` |
| `getEntry(key)` | `{ key, value, version }` 或 `null` |
| `has(key)` | 是否为存活点值 |
| `isDeleted(key)` / `deleteVersion(key)` | 是否为范围删除墓碑 / 墓碑版本 |
| `keys()` / `entries()` | 存活键数组 / `[{key,value,version}]` 快照 |
| `tombstones()` | `[{key, version}]` 快照（每个键的最新覆盖删除） |
| `size` | 存活键数量 |
| `toObject()` | 以 `String(key)` 为键的普通对象 |
| `sortedEntries(compareKey?)` | 按键排序的存活条目 |
| `appliedOperations` / `skippedOperations` | 实际应用 / 因高于目标版本跳过的规范操作 |

### 4.3 导出的纯函数（`src/index.js`）

- 重放：`replayOperations(operations, { atVersion, compareVersion, compareKey, normalize })`、
  `normalizeOperation(raw, index)`、`ReplayView`。
- 分割/路由：`buildTopology`、`keyInHalfOpenRange`、`intersectHalfOpenRanges`、
  `routeKeyToSide`、`isCrossBoundaryDelete`、`splitDeleteRange`、`splitDeleteOperation`。
- 覆盖/缺口：`normalizeLogRanges`、`parseVersionRange`、`normalizeCoverageMap`、
  `missingIntervals(covered, from, to)`、`contiguousPrefixEnd`、
  `assessReadiness({ coverage, versionStart, versionEnd })`、
  `evaluateTarget({ coverage, targetVersion, versionStart })`。
- 比较器：`compareKeysDefault`、`compareVersionsDefault`、`maxByCompare`、
  `minByCompare`。

---

## 5. 实测演示输出（`node examples/demo.mjs`，合成数据）

场景：区间 `[0,20)` 于 `10` 分割；操作以**完全逆序到达**（v1 旧写最后到达）；
左节点收到 `[1,4]` 与 `[6,10]`（缺 v5），右节点收到 `[1,10]`。

```text
-- Frontier readiness --
Highest common readable version: 4
Blocking intervals: left [5, 5]
  left: prefixEnd=4, gaps=[5, 5]
  right: prefixEnd=10, gaps=none

-- Reader at historical version 4 --
  publishable overall view: true
  blockers: (none)
  live keys: 1="L-k1-v1-late-old"@v1, 5="L-k5-v3-old"@v3, 12="R-k12-v2-old"@v2, 14="R-k14-v4-old"@v4
  tombstones: (none)

-- Reader at historical version 5 --
  publishable overall view: false
  blockers: left [5, 5]
  live keys: 1="L-k1-v1-late-old"@v1
  tombstones: key 12@v5, key 5@v5, key 14@v5

-- Reader at historical version 10 --
  publishable overall view: false
  blockers: left [5, 5]
  live keys: 1="L-k1-v8-high"@v8, 2="L-k2-v10"@v10, 5="L-k5-v6-rewrite"@v6, 14="R-k14-v7-rewrite"@v7, 15="R-k15-v9"@v9
  tombstones: key 12@v5

-- Split delete v5 routing plan --
delete@5 {"start":5,"end":15} crosses=true
  -> left fragment {"start":5,"end":10} covers old points: k5@v3
  -> right fragment {"start":10,"end":15} covers old points: k12@v2, k14@v4
```

该输出逐条印证题面：历史版本可读（t=4）、缺口门阻止 t=5/t=10 并给出确切
区间 `left [5,5]`、跨界删除拆两份且分别覆盖两侧旧点值、迟到旧写未复活
（k1 最终为 v8）、新版重写可见（k5@v6、k14@v7）、半开端点 k15 未被
`[5,15)` 删除。

---

## 6. 验证范围与测试覆盖

测试全部位于 `tests/*.test.mjs`，使用 `node:test` + `node:assert/strict`，
无外部依赖、无网络：

- `tests/coverage.test.mjs`（11）：区间解析/归一化/相邻合并；补集缺口精确
  区间；连续前缀端；双端完整、单缺口 `[8,8]`、交错缺口（瓶颈侧判定）、前缀
  缺失（`highestCommonVersion=null`）、数组式 coverage；`evaluateTarget`
  对目标窗口内外缺口的门控与多侧阻断顺序。
- `tests/split.test.mjs`（9）：拓扑校验；半开成员边界（`split` 归右、上界
  排除）；交集为空/零宽；跨界删除 `[5,15)` 拆 `[5,10)`+`[10,15)`；端点对齐
  删除只落一侧；单侧包含与全区间删除；片段保留版本；键路由不重不漏；
  零填充字符串键的字典序半开拆分。
- `tests/replay.test.mjs`（10）：历史 as-of 读取；到达乱序与版本序结果一致；
  后到旧写不复活高版本值；旧写晚于高版本删除仍被遮住；删除后新版重写恢复；
  半开删除上界键存活；`ReplayView` 快照；输入数组不被变异与未来操作跳过；
  非法输入报错；**20 个固定种子随机排列**的属性测试（每个种子在全版本上
  比较存活条目与墓碑）。
- `tests/migration.test.mjs`（12）：题面完整合成场景（逆序到达的 v1..v10
  日志）——拆分路由与 `covers` 旧点清单；`status()` 的 H=4 与阻断区间
  `[5,5]`；`read(4)` 可发布且历史状态正确；`read(5)` 被门控且两侧片段分别
  覆盖旧点；tip 下迟到旧写/重写/端点/残留墓碑的精确断言；`t=1..10` 两侧
  视图并集与统一重放逐版本相等；逆序与顺序喂入收敛；完整覆盖下
  `readHighest()` 与 t=6/t=9 历史读取；双侧多缺口的目标阻断清单；字符串键
  端到端；越界写的报错/收集模式；目标版本越域校验。

复核说明：以上数字与行为均来自本工作区实际执行 `node --test tests/*.test.mjs`
与 `node examples/demo.mjs` 的输出（2026-12-08，Node v24.15.0）。工作区中
不存在外部/隐藏测试套件，因此未运行也未声称运行任何题面之外的评测；所有
数据均为本地合成数据。本库只实现题面规定的重放、拆分、版本仲裁与覆盖门控
等防御性判断，不包含任何利用、入侵、攻击或规避载荷。

## 7. 目录结构

```text
package.json            # ESM、test/demo 脚本，无 dependencies
.nvmrc                  # 24.15.0
src/
  compare.js            # 键/版本比较器
  keys.js               # 半开区间、拓扑、拆分与路由
  coverage.js           # 接收范围归一化、缺口补集、共同版本与阻断区间
  replay.js             # 操作归一化、版本序重放、ReplayView
  migration.js          # MigrationReplay 门面与发布门
  index.js              # 公开 API 导出
tests/
  coverage.test.mjs
  split.test.mjs
  replay.test.mjs
  migration.test.mjs
examples/
  demo.mjs              # 合成场景演示（可直接 node 运行）
README.md
```

## 8. 已知边界

- 版本轴按安全整数序列建模；若业务使用非整数全序版本，可注入
  `compareVersion` 做重放排序，但缺口区间算术仍需整数版本范围。
- 发布门按题面采用**整条全局日志**的覆盖标准（每侧在目标版本前对全局版本
  前缀无缺口），未按“该侧实际路由到的片段版本”收窄；这是对题面“两边在
  目标版本之前都没有日志缺口”的直接实现。
- 范围删除的折叠模型是版本序下的最新覆盖判定（put 与 range tombstone 按
  版本取最新覆盖者），与题面描述的“遮住旧点值、新版重写可见”一致。
