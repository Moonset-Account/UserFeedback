# 因果一致的采集偏好合并模块

只在用户**明确允许**时才打开诊断/遥测采集的偏好合并库。事件来自同一账号的多台设备，
带有设备内序号与"已见事件向量"（向量时钟），模块按用途（purpose）合并所有已送达的决定，
并保证相同事件集在任意乱序、拆批、重复输入下产生完全一致的采集开关与决定依据。

零依赖，纯 ESM，运行于 Node.js 24.15.0（仅使用内置 `node:test` / `node:assert`）。

## 事件模型

```ts
type ConsentEvent = {
  account:  string;            // 账号，账号之间完全隔离
  purpose:  string;            // 采集用途，合并的最小维度
  decision: 'allow' | 'deny';  // 只有显式 allow 才能打开采集
  device:   string;            // 发出事件的设备 id
  seq:      number;            // 该设备内单调递增的正整数序号
  seen:     Record<string, number>; // 向量时钟：本事件已观察到的各设备最大序号
};
```

`seen` 只列"已观察到的他人/自身历史"，事件自身的 `(device, seq)` 在比较因果关系时
由模块自动折入（有效时钟 = `seen ∪ {device: seq}`）。

## 合并语义

1. **默认关闭**：没有任何 allow 时采集开关恒为 `false`，单独的 deny 永远不会开启采集。
2. **挂起（suspend）**：事件 `seen` 中引用的任一前序尚未送达时，事件先挂起，
   不参与任何开关计算；前序补齐后由内部 pump 自动放行（含多跳链一次调用内全部释放）。
   前序永久缺失则永久挂起，可通过 `getSuspended()` 查看缺失项。
3. **按用途合并、并行取拒绝**：对每个 `(account, purpose)`，只有当存在一个 allow，
   其有效向量时钟对每个仍有效的 deny 都满足**严格 happened-before**
   （`clock(deny) < clock(allow)`）时才开启。时钟相等或不可比即因果并行，
   并行的 deny 使开关保持关闭。
4. **恢复条件**：新的同意必须覆盖它已知且仍有效的**全部**拒绝（以及所有其他有效拒绝）
   才能恢复该用途；之后到达的、未被该 allow 观察到的并行 deny 会再次关闭采集。
5. **产品升级拆分用途**：构造时传入 `inheritance` 映射
   （`{ 旧用途: [新用途...] }`，自动求传递闭包）：
   - 旧用途的 allow **永远不会**自动扩展到新用途；
   - 旧用途的 deny 按继承表对新用途生效（`inheritedDenies` 中可查来源）；
   - 新用途上的 allow 必须在因果上覆盖这些继承来的 deny 才能开启。
6. **确定性**：开关判定只依赖已送达事件集合；赢家平局、basis 列表、挂起列表均按
   稳定规则排序。乱序、拆批、重复投递（同 `(account, device, seq)` 同内容）结果一致；
   同序号不同内容抛 `TypeError`。

## 公开 API

```js
import { PreferenceMerger } from './lib/preference-merger.mjs';

const merger = new PreferenceMerger({
  inheritance: { telemetry: ['crash', 'usage'] }, // 可选，用途拆分继承表
});

// 单条投递，返回 { status: 'delivered' | 'suspended' | 'duplicate', event }
merger.ingest(event);

// 批量投递（顺序无关），返回 { delivered, suspended, duplicate } 计数
merger.ingestBatch(events);

// 解析单个用途的采集开关
merger.getState(account, purpose);
// -> {
//   account, purpose,
//   enabled: boolean,            // 采集开关
//   winner:  string | null,      // 生效的 allow 事件 id（account\u0000device\u0000seq）
//   allows: string[],            // 本用途全部已送达 allow 的 id（排序）
//   denies: string[],            // 本用途全部已送达 deny 的 id（排序）
//   inheritedDenies: [{ id, fromPurpose }], // 由旧用途继承来的 deny
//   basis:  string[],            // 开关所依据的全部决定事件 id（排序）
//   suspendedCount: number,      // 该账号当前挂起事件数
// }

merger.getAccountState(account); // 该账号所有已知用途的 state 列表
merger.listPurposes(account);     // 排序后的用途列表
merger.getSuspended(account);     // 挂起事件及其 missing 前序（实时重算）

// 快照与恢复（可结构化持久化）
const snapshot = merger.toJSON();
const restored = PreferenceMerger.fromJSON(snapshot);
```

同时导出纯函数助手：`compareClocks(a, b)`（-1/0/1）、`clockLE(a, b)`、
`effectiveClock(event)`、`buildInheritanceClosure(table)`、`eventKey(event)`。

## 运行方法

```bash
node --test tests/*.test.mjs
```

不需要 `npm install`，没有任何第三方依赖。

## 验证范围

全部为本地合成数据，无联网、无外部服务、无凭据访问。测试文件：

- `tests/preference-merger.test.mjs`（27 个用例）
  - 纯函数：向量时钟比较/偏序、继承表传递闭包与环容忍、有效时钟折叠；
  - 默认关闭、仅 deny 不开启、显式 allow 开启；
  - 挂起/放行：缺失前序挂起、乱序补齐、自身设备历史缺口、永久缺失、链式 pump；
  - 并行 allow/deny 取拒绝、未支配全部 deny 不开启、新同意覆盖全部拒绝后恢复、
    后续并行 deny 再次关闭、赢家平局与投递顺序无关；
  - 升级拆分：旧 allow 不扩展、旧 deny 继承、继承 deny 的覆盖规则、多跳继承、
    无关用途不串扰；
  - 账号隔离（含挂起状态）、重复幂等、同序号冲突拒绝、非法输入 `TypeError`、
    批量计数、快照往返。
- `tests/determinism.test.mjs`（3 个模糊用例，固定种子可复现）
  - 40 轮随机：30% 事件随机复制 + 全量洗牌 + 随机 1–4 条拆批，
    对两个账号三个用途的完整状态（含 basis、winner、挂起列表）做深比较；
  - 随机前缀投递：部分知识下的 basis 只能是最终 basis 的子集，补齐后精确收敛；
  - 抽掉一个关键前序制造不可解缺口：10 次重洗的挂起集合与所有开关逐轮深比较一致。

## 边界与设计说明

- 事件 id 为 `account\u0000device\u0000seq`；同一账号同一设备序号必须连续可达，
  向量时钟引用某设备序号 `n` 即要求该设备 `1..n` 全部送达（向量时钟契约）。
- 挂起事件对任何查询不可见，因此开关只会随前序补齐而获得更多依据，
  不会基于未确认的因果信息做决定。
- 继承只传递 deny，不传递 allow；继承闭包在构造时一次性计算，环不会自继承。
- 本模块只实现题面规定的防御性同意判定，不含任何采集、上报或网络行为。
