# interval-rate-join —— 资源树区间费率连接算子

按**使用区间**结算费率的本地 Node.js 算子：输入资源树、带生效/终止时刻与修订号的各版费率、
用量区间，输出每条用量连续的**半开切片**、每片**选中的费率来源**与**精确金额**。
零第三方依赖，仅使用 Node.js 24 内置能力（`node:test`、`node:assert`、BigInt）。

## 1. 业务语义（实现约定）

- **半开区间**：所有时间区间一律 `[start, end)`，端点时刻属于后一段。
  费率 `effectiveFrom` 含、`effectiveTo` 不含；`effectiveTo` 为 `null`/缺省表示开放-ended。
  时间支持 epoch 毫秒数、ISO 8601 字符串（`Date.parse`）或 `Date`；内部统一为 epoch 毫秒。
- **资源树逐层回退**：用量挂在某个资源节点上，选价链路为
  `用量节点 → parentId → … → 根`。某层在时刻 `t` 没有任何覆盖版本时，才继续向父层回退。
  支持森林（多个 `parentId: null` 的根）；构造时校验父节点存在并检测环。
- **同层重叠取最高修订号**：同一层多版费率在时间上重叠时，每个原子时刻取 `revision` 最大的
  版本；端点把区间切到原子段后逐段判定，因此“重叠区用新高修订、非重叠段用各自版本”自动成立。
  `revision` 相同的确定性兜底为后录入者优先（正常数据不应出现同层同修订号的重叠版本）。
- **显式暂停截住回退**：费率版本声明 `kind: 'pause'`（或 `paused: true` / `type: 'pause'`）即为
  暂停记录。命中暂停时切片状态为 `paused`，来源是该暂停版本，**立即停止向父层回退**，金额为 0。
- **暂停 ≠ 未配置**：整条祖先链都没有覆盖版本时状态为 `unconfigured`、`source: null`、金额 0。
  两种状态在切片 `status` 与汇总 `counts` 中分别统计、分别展示。
- **连续切片与来源保留**：以“用量区间 + 祖先链上全部费率端点”为候选切点，逐原子段决策，
  再把相邻且 `(status, 命中版本 id)` 完全相同的原子段合并为最大切片。因此：
  - 相邻切片**同价但来源不同**（不同版本或不同层）时，因来源 id 不同而**保留为两条切片**；
  - 无关层的端点落入被子层覆盖的区域时，切开的原子段决策相同，会重新合并回一条。
- **用量分摊与精确金额**：`usage.quantity` 定义为整条用量区间内的消耗总量（用量强度在区间内
  恒定），切片用量按 `durationMs / totalDurationMs` 比例分摊。金额链路全部用 BigInt 分数
  （`price × quantity × 切片时长 / 总时长`）精确计算，再按 `moneyDecimals`（默认 2）与
  `rounding`（默认 `halfUp`，可选 `halfEven`/`trunc`）舍入；输出金额为定小数字符串，
  并附 `amountRational: { numerator, denominator }` 精确分数供审计。`totalAmount` 为各切片
  舍入后金额之和（结算口径），`totalAmountExact` 为精确汇总后再舍入的口径。
- **乱序与历史修订**：费率、用量、资源数组均允许任意顺序；所有切分/竞争均基于排序后的端点与
  修订号。`IntervalBilling.insertRateVersion()` 支持事后补录一笔历史修订（修订号可高可低），
  只重算受影响用量，并通过切片身份 diff 只返回真正变化的切片。

## 2. 运行方法

环境：Node.js **24.15.0**（`package.json` 声明 `engines.node >= 24`），无需安装依赖。

```bash
# 运行全部测试（题面指定命令）
node --test tests/*.test.mjs

# 运行单个测试文件
node --test tests/incremental.test.mjs

# 运行本地合成数据端到端演示（打印切片/来源/金额与增量重算过程）
node examples/demo.mjs
```

> 沙箱中 `npm test` 可能被权限策略拦截；上述 `node --test` 命令本身即为题面要求的验证命令，
> 不依赖 npm 脚本或网络。

## 3. 公开 API

包入口 `src/index.mjs`（`package.json` 的 `main`/`exports` 指向它），全部为 ESM 命名导出：

```js
import {
  settleAll,            // 一次性整批结算（纯函数）
  IntervalBilling,      // 有状态算子：增量插入历史修订
  computeSlicesForUsage,// 单条用量的纯切片计算
  diffSettlements,      // 新旧结算切片级 diff
  sliceIdentity, sliceFingerprint,
  parseDecimal, formatFixed, roundRationalScaled,
  amountForSlice, allocatedQuantityForSlice,
  toEpochMs, toIso, buildTree,
} from './src/index.mjs';
```

### 3.1 输入数据模型

```ts
interface ResourceNode { id: string; parentId?: string | null; name?: string }

interface RateVersion {
  id: string;                 // 版本唯一 id（缺省自动生成 __rate_<seq>）
  resourceId: string;         // 挂载层节点 id，必须存在于 resources
  revision: number | string;  // 非负整数；同层重叠取最大
  effectiveFrom: number | string | Date; // [from, to)，含 from；epoch ms / ISO / Date
  effectiveTo?: number | string | Date | null; // 不含 to；null/省略 = 开放
  kind?: 'price' | 'pause';   // 缺省按是否有 price 推断；亦接受 paused:true / type:'pause'
  price?: string | number | bigint; // kind='price' 必填，十进制精确（如 '12.50'）
  unit?: string; reason?: string;
}

interface UsageInterval {
  id: string;
  resourceId: string;         // 用量发生节点（回退链起点）
  start: number | string | Date;
  end: number | string | Date; // 要求 start < end
  quantity: string | number | bigint; // 整条区间总用量
  unit?: string;
}

interface SettleOptions {
  moneyDecimals?: number;     // 默认 2
  quantityDecimals?: number;  // 分摊用量展示位数，默认 6
  rounding?: 'halfUp' | 'halfEven' | 'trunc'; // 默认 halfUp
}
```

### 3.2 `settleAll({ resources, rates, usages, options })`

纯函数，返回：

```ts
{
  ok: true,
  options: SettleOptions,
  settlements: Settlement[], // 按 (start, end, usageId) 升序
  totals: {
    usageCount, sliceCount,
    pricedSlices, pausedSlices, unconfiguredSlices,
    totalAmount, totalAmountExact, // 定小数字符串
  },
}
```

`Settlement`：

```ts
{
  usageId, resourceId,
  resourcePath: { id: string; name: string }[], // 根 -> 用量节点
  start, end, startIso, endIso, durationMs,
  quantity, quantityUnit,
  slices: Slice[],
  sliceCount,
  counts: { priced: number; paused: number; unconfigured: number },
  totalAmount: string,       // 各切片舍入金额之和
  totalAmountExact: string, // 精确汇总舍入口径
}
```

`Slice`：

```ts
{
  sliceId: string, index: number,
  start: number, end: number, startIso: string, endIso: string, durationMs: number,
  status: 'priced' | 'paused' | 'unconfigured',
  source: Source | null,     // unconfigured 时为 null
  unitPrice: string | null,  // 命中版本的规范化十进制价；暂停/未配置为 null
  quantity: string,          // 按时长分摊后的用量（quantityDecimals 位）
  amount: string,            // 本切片结算金额（moneyDecimals 位）
  amountRational: { numerator: string; denominator: string }, // 未舍入精确分数
}
```

`Source`（选中的来源）：

```ts
{
  rateId, revision, kind: 'price' | 'pause',
  resourceId, layerId, layerName,
  layerPath: { id, name }[], // 根 -> 费率挂载层
  price: string | null, unit: string | null, reason: string | null,
  effectiveFrom: number, effectiveTo: number | null,
  effectiveFromIso: string, effectiveToIso: string | null,
}
```

最小示例：

```js
import { settleAll } from './src/index.mjs';

const H = 3600_000;
const result = settleAll({
  resources: [
    { id: 'db', parentId: null, name: '数据库平台' },
    { id: 'app', parentId: 'db', name: '应用实例' },
  ],
  rates: [
    { id: 'root-v1', resourceId: 'db',  revision: 1, effectiveFrom: 0, effectiveTo: 100 * H, price: '1.00' },
    { id: 'child-pause', resourceId: 'app', revision: 1, effectiveFrom: 40 * H, effectiveTo: 50 * H, kind: 'pause' },
  ],
  usages: [
    { id: 'u1', resourceId: 'app', start: 0, end: 100 * H, quantity: 100 },
  ],
});
// u1 的切片：[0,40) priced<-root-v1 40.00；[40,50) paused<-child-pause 0.00；
//           [50,100) priced<-root-v1 50.00；totalAmount = '90.00'
```

### 3.3 `IntervalBilling`（有状态 + 增量接口）

```js
const engine = new IntervalBilling({ resources, rates, usages, options });
engine.settle();                       // 全量结算并刷新缓存，返回 settleAll 同形结果
engine.getSettlement('u1');            // 取单条结算（未算过则按需计算并缓存）
engine.addUsage({ id: 'u2', ... });    // 追加用量，返回该条 Settlement

const resp = engine.insertRateVersion({ // 事后插入一笔费率版本（可乱序/历史修订）
  id: 'db-rev2-hist', resourceId: 'db', revision: 2,
  effectiveFrom: 10 * H, effectiveTo: 90 * H, price: '2.00',
});
```

`insertRateVersion` 的影响判定与返回：

1. **候选用量**：用量节点的祖先链包含新费率挂载层（即挂载层子树内，含自身），
   且用量区间与新费率区间按半开规则相交（`u.start < rate.to && rate.from < u.end`，
   端点相切不算相交）。其他子树/不相交用量完全不重算，其缓存对象保持不变。
2. 对候选用量重算切片，并与缓存中的旧结算做身份 diff
   （切片身份 = `start|end|status|source.rateId`；身份相同再比计费指纹）。
3. 返回：

```ts
{
  insertedRate: RateVersion,         // 归一化后的新费率
  candidateUsageIds: string[],       // 通过子树+相交筛选的用量
  affectedUsageIds: string[],        // 其中 diff 确实发生变化的用量
  changed: boolean,
  changes: Array<{ usageId: string; type: 'added'|'removed'|'modified'; before?: Slice; after?: Slice }>,
  affectedSlices: Slice[],           // 仅新增/修改后的新切片（“只重取受影响切片”）
  recomputed: Array<{                // 每个候选用量的完整 diff
    usageId: string; changed: boolean;
    unchangedSlices: Slice[]; addedSlices: Slice[]; removedSlices: Slice[];
    modifiedPairs: { before: Slice; after: Slice }[]; changes: unknown[];
  }>,
}
```

**父层改价跳过被子层盖住的部分**：父层新修订只可能改变“当前由该父层版本命中”的切片。
子层（更近的层）有计价版本覆盖的时段，其切片身份与指纹不变，会进入 `unchangedSlices`，
不会出现在 `affectedSlices` 中（测试 `tests/incremental.test.mjs` 以端点交错的历史修订
验证了这一点，并断言无关子树用量的缓存引用未被触碰）。

### 3.4 其他导出

- `computeSlicesForUsage({ resources, rates, usage, options }) => Slice[]`：单条用量纯切片。
- `diffSettlements(oldSettlement, newSettlement)`、`sliceIdentity(s)`、`sliceFingerprint(s)`：
  切片级 diff 工具。
- 精确算术：`parseDecimal`、`formatFixed`、`roundRationalScaled`、`amountForSlice`、
  `allocatedQuantityForSlice`；时间：`toEpochMs`、`toIso`；树：`buildTree`。

## 4. 目录结构

```
workspace/
├── package.json            # ESM 包元数据与 test/demo 脚本（无依赖）
├── README.md               # 本文件
├── src/
│   ├── index.mjs           # 公开 API 出口
│   ├── exact.mjs           # BigInt 十进制/有理数、舍入、金额与分摊计算、时间归一化
│   ├── tree.mjs            # 资源树构建、父链/路径/子树判定与环校验
│   └── billing.mjs         # 区间切分、逐层回退、修订竞争、合并、结算与增量引擎
├── examples/
│   └── demo.mjs            # 本地合成数据端到端演示
└── tests/
    ├── helpers.mjs         # 共享合成数据与乱序工具（非 *.test.mjs，不会被当作测试文件）
    ├── exact.test.mjs      # 精确算术与舍入（14 项）
    ├── semantics.test.mjs  # 半开边界/回退/暂停/竞争/同价异源/乱序等价（14 项）
    ├── scenario.test.mjs   # 主合成场景手工核算 + 舍入配置（10 项）
    ├── incremental.test.mjs# 历史修订与只重取受影响切片（8 项）
    └── validation.test.mjs # 输入校验与错误路径（9 项）
```

## 5. 验证范围与实测证据

验证全部基于**本地合成数据**实际执行，未联网、未访问真实目标、未安装任何依赖。

- 命令：`node --test tests/*.test.mjs`（Node.js `v24.15.0`，Darwin）
- 实测结果（2026-12-05 执行）：**55 项测试全部通过，0 失败**。
  分文件：`exact.test.mjs` 14/14、`semantics.test.mjs` 14/14、`scenario.test.mjs` 10/10、
  `incremental.test.mjs` 8/8、`validation.test.mjs` 9/9。
- `node examples/demo.mjs` 实际运行通过，关键输出与手工核算一致，例如主场景 u1
  `[0,10) db rev1 10.00 → [10,40) mysql rev1 150.00 → [40,50) paused 截停 0.00 →
  [50,60) mysql rev1 50.00 → [60,100) mysql rev2(重叠胜出) 240.00`，合计 `450.00`；
  增量演示中插入父层 rev2 历史修订后仅返回 4 条父层切片，`[20h,80h)` 子层切片保持不变，
  uC 合计由 `340.00` 变为 `360.00`。

已覆盖的题面要求与边界/交错情形：

1. 正常链路：根/产品/实例三层回退、子层覆盖父层、森林中无根费率节点。
2. 半开边界：起止点相切（`[0,10)` 与 `[10,20)`）、完全重合、首尾相接两版、
   `effectiveTo: null` 开放区间、ISO 字符串输入与 ISO 输出。
3. 同层重叠：高修订在重叠区胜出、非重叠段各用各版；高修订先到/低修订后到两种乱序；
   全量数组乱序（资源/费率/用量同时 shuffle）与原序结果 `deepEqual`。
4. 暂停语义：`kind:'pause'` 与 `paused:true` 别名；暂停截住父层高价；
   同一结算内 `paused` 与 `unconfigured` 分别成切片、分别计数。
5. 来源保留：同价（数值相同）不同层/不同版本的相邻切片保持两条且来源各自独立；
   无关层端点造成的伪切分被合并。
6. 精确金额：BigInt 分数链路、除不尽分摊的 `halfUp/halfEven/trunc`、大金额不丢精度、
   逐片舍入求和与精确总额的差异、JSON 序列化安全。
7. 增量交错：事后插入高/低修订号历史版本；端点交错插入父层修订时只返回父层变化切片、
   子层覆盖切片指纹不变；插入暂停；填补空白段；未先 `settle()` 直接插入；
   逐条乱序插入后 `settle()` 与一次性 `settleAll` 深度一致；无关子树缓存引用不变；
   `addUsage` 不影响既有结算。
8. 防御性校验：区间非法、缺 price、引用不存在节点、父节点缺失、树环、重复 id、
   非法时间/revision、负价/负量、未知用量查询，均抛出带字段信息的错误。

未覆盖/取舍说明（如实记录）：

- 本算子是**库/算子**而非带持久化的计费系统：不内置数据库存储、事务、并发锁与审计落库；
  增量缓存保存在 `IntervalBilling` 实例内存中。
- 用量 `quantity` 的分摊采用“区间内用量强度恒定、按时长比例分摊”的明确假设；
  若业务上用量是分段瞬时值，需要在上游先拆成多条用量区间再传入。
- 未做大规模性能压测；当前实现为清晰起见采用端点集合 + 逐段扫描（合成规模下毫秒级完成全部 55 项测试）。
- 本任务不涉及任何安全攻击面；代码仅实现题面规定的费率判断与输入校验。
