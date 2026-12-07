# 访客凭证：每周当地时段 + 自定义时区变更表（签发 / 校验）

用 Node.js（实测版本 **v24.15.0**）实现的纯离线 ESM 模块。访客凭证约定一组
**每周重复的当地挂钟时段**；时区变更表由调用方以「UTC 转换点 + 转换前后偏移」
传入。模块负责把当地时段精确换算为查询周内**真正可用的 UTC 半开区间**，并对每次
准入给出所依据的**当地开始日期**与**秋季重复小时序号**。

> 本仓库只使用本地合成数据与 Node 内置测试运行器；不联网、不访问真实账户/设备/
> 外部系统、不安装任何依赖，也不包含任何攻击或绕过载荷。

## 目录

```
index.mjs                     公开 API 入口（re-export）
package.json                  type: module，test/demo 脚本（无第三方依赖）
src/
  date-utils.mjs              日期键/时钟解析、朴素墙钟 ms 与 ISO 星期
  interval.mjs                半开区间合并/扣除/裁剪、带 sources 的片段合并
  timezone.mjs                 时区变更表：offsetAt、墙钟区间→UTC 段、时刻描述
  schedule.mjs                周时段/节假日/闭馆规范化与实例展开
  credential.mjs              issueCredential / computeUsableIntervals / checkAdmission
tests/
  interval.test.mjs           区间运算单元测试（9 个用例）
  timezone.test.mjs            时区几何：春跳/秋回/任意偏移/边界（13 个用例）
  credential.test.mjs         签发、区间、准入、节假日、闭馆、有效期、交错周（30 个执行用例，含三种 fallChoice 的参数化展开）
examples/demo.mjs             合成数据端到端演示：node examples/demo.mjs
```

## 运行方法

```bash
# 要求 Node.js >= 20（开发与实测环境为 Node.js v24.15.0，macOS）
node --test tests/*.test.mjs   # 题面指定命令：运行全部 tests/*.test.mjs
npm test                       # 等价脚本
node examples/demo.mjs         # 可选：查看合成场景的可读输出
```

测试零依赖，仅使用 `node:test` 与 `node:assert/strict`。所有时间断言都用
`Date.UTC(...)` / 显式偏移构造，**不受运行机器本地时区影响**。

## 核心语义约定

1. **偏移符号**：`offsetMin = 当地时间 − UTC`（分钟）。UTC+8 为 `480`，UTC−5 为
   `-300`；支持任意整数分钟偏移（包括 30 分钟级切换）。
   - `wallMs = utcMs + offsetMin * 60000`
   - `utcMs  = wallMs − offsetMin * 60000`
2. **半开区间**：所有可用区间、闭馆区间、有效期均为 `[start, end)`——起点时刻
   可用/计入，终点时刻不可用/不计入；转换点 `at` 本身采用 `afterOffsetMin`。
3. **查询周**：`{ weekStart: 'YYYY-MM-DD' }`，建议传周一日期键。周模式按每个时段
   实例的**开始本地日期**枚举 `weekStart` 起连续 7 天（周一…周日）；跨午夜时段
   延伸到次晨的部分完整保留。也支持 `{ from, to }` 绝对 UTC 区间查询（自动按两端
   本地日期向外扩一天以覆盖跨午夜实例，并把结果裁剪到 `[from, to)`）。
4. **日期键**：节假日与 `weekStart` 一律使用本地日历字符串 `'YYYY-MM-DD'`
   （会校验真实日历，拒绝 `2026-02-31`）。内部用 `Date.UTC` 分量承载朴素墙钟。
5. **ISO 星期**：时段 `weekday` 采用 `1=周一 … 7=周日`。

### 时区变更表几何（本实现的关键）

调用方传入：

```js
{
  initialOffsetMin: -300,          // 首个转换点之前的偏移（缺省取第一条 before）
  transitions: [
    { at: '2026-03-08T07:00:00Z', beforeOffsetMin: -300, afterOffsetMin: -240 }, // 春跳
    { at: 1793... ,               beforeOffsetMin: -240, afterOffsetMin: -300 }, // 秋回
  ],
}
```

`at` 接受 epoch ms / `Date` / ISO 字符串；表无需排序，构造时按 UTC 转换点排序。

把 UTC 轴按转换点切成恒定偏移分段，对每个分段把目标本地墙钟区间仿射映射到 UTC
并与该分段求交，得到该墙钟时间在该偏移制度下**真实存在**的 UTC 段：

- **秋季回拨（`after < before`）**：墙钟重复区间
  `[t + after·K, t + before·K)`（典型为当地 01:00–02:00）有两次表示：
  - 第一次（旧偏移，早的 UTC）：`[t − Δ·K, t)`，序号 **1**；
  - 第二次（新偏移，晚的 UTC）：`[t, t + Δ·K)`，序号 **2**；
  其中 `Δ = before − after`（分钟，典型 60）。
  签发时 `fallOccurrence` 选择 `'first' | 'second' | 'both'`（默认 `'both'`），
  未授权的那一次在映射后被精确扣除；普通小时不受影响。
- **春季前跳（`after > before`）**：被跳过的墙钟区间
  `[t + before·K, t + after·K)` 两侧映射交集均为空，**跳过的分钟不产生任何使用权**。
  跳空在 UTC 轴上表现为转换点处墙钟跃迁（相邻可用段在 UTC 上首尾相接，但可用
  总时长正好减少被跳过的 Δ 分钟），不会伪造出对应“不存在的本地时间”的区间。
- **跨午夜时段与节假日**：时段规格 `{ weekday: 5, start: '22:00', end: '06:00' }`
  （或 `end <= start` 时自动视为跨到次日；也可显式 `crossesMidnight`）。每个实例
  归属其**开始日本地日期**；该日期在 `holidays` 中则整个实例剔除——即使其大部分
  时间落在次日。准入结果同时给出 `local.date`（准入当下的墙钟日期）与
  `basis.localDate`（时段开始/归属日期）。
- **临时闭馆优先扣除**：`closures: [{ start, end, reason? }]` 是**绝对 UTC** 区间，
  在本地映射之后直接从 UTC 片段中扣除（可跨过时区转换点）；准入时命中闭馆优先
  返回 `temporarily_closed`。
- **凭证有效期**：`validFrom`（含）/`validTo`（不含）为绝对 UTC，参与区间求交
  与准入判定。

## 公开 API

### `createTimezone(table) → Timezone`

```ts
createTimezone({
  transitions: Array<{ at: number|Date|string; beforeOffsetMin: number; afterOffsetMin: number }>,
  initialOffsetMin?: number,
}): {
  transitions: NormalizedTransition[];
  initialOffsetMin: number;
  offsetAt(utcMsOrDateOrIso): number;            // 当时生效偏移（转换点取 after）
  offsetPieces(): Array<{ start:number; end:number; offsetMin:number }>;
  mapWallInterval(wallStartMs, wallEndMs, opts?: { fallOccurrence?: 'first'|'second'|'both' }):
    Array<{ start:number; end:number; offsetMin:number }>;
  describeAt(at): { utcMs; offsetMin; wallMs; local:{date,time,weekday,hour,minute};
                   repeatedHour:boolean; occurrence:1|2|null; fold:object|null };
}
```

### `issueCredential(spec) → Credential`

```js
import { issueCredential } from './index.mjs';

const cred = issueCredential({
  id: 'vc-001',                 // 可选，缺省自动生成
  subject: 'visitor-...',       // 可选，仅业务标注
  timezone: tzTable,            // 时区表配置对象，或 createTimezone() 的返回值
  windows: [
    { id: 'weekday-1', weekday: 1, start: '09:00', end: '17:00' }, // 周一
    { id: 'fri-night', weekday: 5, start: '22:00', end: '06:00' },    // 周五跨午夜
    // start/end 也接受 startMinute/endMinute 数字；'24:00' 合法
  ],
  holidays: ['2026-10-31', { date: '2026-11-01', name: '...' }], // 本地日期键
  closures: [
    { id: 'c1', start: '2026-11-01T05:30:00Z', end: '2026-11-01T06:30:00Z', reason: '维护' },
  ],
  fallOccurrence: 'both',       // 'first' | 'second' | 'both'，默认 'both'（签发时固定）
  validFrom: '2026-01-01T00:00:00Z', // 可选，绝对 UTC，含
  validTo:   '2027-01-01T00:00:00Z', // 可选，绝对 UTC，不含
  issuedAt:  Date.now(),        // 可选
  metadata: { /* 任意业务元数据 */ },
});
// 凭证被 Object.freeze；并附带 cred.intervals(query) 与 cred.check(at) 便捷方法。
```

### `computeUsableIntervals(credential, query) → Result`

```js
const result = computeUsableIntervals(cred, { weekStart: '2026-10-26' });
// 或 computeUsableIntervals(cred, '2026-10-26')
// 或 computeUsableIntervals(cred, { from: '2026-11-01T00:00Z', to: '2026-11-08T00:00Z' });

result = {
  credentialId, fallOccurrence, query: { type:'week', weekStart, dates:[...] },
  intervals: [                 // 合并相交/相接、扣除闭馆与有效期后的最终可用 UTC 区间
    {
      start: 1761967200000, end: 1761970800000,
      startIso: '2026-11-01T04:00:00.000Z', endIso: '2026-11-01T05:30:00.000Z',
      durationMinutes: 90,
      localDate: '2026-11-01', weekday: 7,
      sources: [{ windowIndex: 4, windowId:'sun-allday', localDate:'2026-11-01',
                  weekday: 7, crossesMidnight:false, startWall:'00:00', endWall:'24:00' }],
    },
  ],
  segments: [ /* 未合并的原子段，字段同 intervals 元素，便于核对春跳/秋回分段 */ ],
  excludedInstances: [ { reason:'holiday', localDate, windowIndex, ... } ],
  closures: [ /* 规范化后的闭馆表（含 ISO） */ ],
};
```

### `checkAdmission(credential, at) → AdmissionResult`

`at` 接受 epoch ms / `Date` / ISO 字符串。

```js
const r = checkAdmission(cred, '2026-11-01T06:45:00Z');
// r = {
//   allowed: true, reason: 'ok',
//   at, atIso, offsetMin: -300,
//   local: { date:'2026-11-01', time:'01:45', weekday:7 },  // 准入当下的当地墙钟
//   repeatedHour: true, occurrence: 2, fall: { ordinal:2, ... },
//   basis: {
//     localDate: '2026-11-01',   // ★ 依据的当地日期 = 时段开始日（跨午夜规则）
//     weekday: 7, windowIndex: 4, windowId: 'sun-allday', crossesMidnight:false,
//     currentLocalDate:'2026-11-01', currentLocalTime:'01:45',
//     repeatedHour:true, occurrence: 2, fall:{...},
//     selectedFallOccurrence?    // 仅被选择规则拒绝时出现
//   },
//   matchedInterval: { start, end, startIso, endIso },
// }
```

拒绝时 `allowed=false`，`reason` 取值：

| reason | 含义 |
| --- | --- |
| `credential_not_yet_valid` / `credential_expired` | 不在凭证绝对有效期内 |
| `temporarily_closed` | 命中绝对时间闭馆区间（优先于排期判定），附 `closure` |
| `holiday` | 命中时段开始日的节假日（跨午夜只看开始日），附 `basis` |
| `fall_occurrence_not_selected` | 当下处于秋季重复小时，但该次序号未被签发选择授权，附 `basis.occurrence` 与 `selectedFallOccurrence` |
| `outside_weekly_schedule` | 不在任何真实存在的周时段 UTC 表示内（含春跳不存在的墙钟） |

### 其他导出

`mergeIntervals`、`subtractIntervals`、`mergePieces`、`subtractPieces`、
`clipPieces`、`intervalContains`、`createTimezone`、`isTimezone`、
`normalizeWindow(s)`、`normalizeHolidays`、`normalizeClosures`、
`buildWindowInstance`、`parseDateKey`、`parseClockToMinutes`、
`dateKeyFromWall`、`addDaysKey`、`isoWeekdayOfDateKey`、`formatWall`、`toIso`、
`MINUTE_MS / HOUR_MS / DAY_MS`。

## 快速示例（合成数据）

```bash
node examples/demo.mjs
```

其中一组断言式展示：虚构时区表里 `2026-11-01T06:00Z` 秋回（−240→−300），
周日 `01:00–02:00` 重复小时：

- `fallOccurrence:'first'` → 可用 UTC 恰为 `2026-11-01T05:00Z–06:00Z`；
  `05:30Z` 准入 `occurrence=1`，`06:30Z` 被拒 `fall_occurrence_not_selected`（序号 2）。
- `'second'` → `06:00Z–07:00Z`，序号判定反之。
- `'both'` → 两段都可用，合并区间 `05:00Z–07:00Z`（120 分钟）。

春季 `2026-03-08T07:00Z` 前跳（−300→−240），周日 `01:00–04:00` 被映射为
`06:00–07:00Z` 与 `07:00–08:00Z` 两段，可用时长 120 分钟（名义 180 − 跳过 60）；
完全位于 `02:00–03:00` 跳空内的时段产出空区间。

## 验证范围与实测证据

验证全部基于本地合成数据与实际执行（非纸面推断）：

- 命令 `node --test tests/*.test.mjs`（Node v24.15.0）实测结果：
  **tests 52 / suites 13 / pass 52 / fail 0 / skipped 0**。
- `node examples/demo.mjs` 正常退出，输出与手工推导的 UTC 区间、序号和拒绝原因一致。
- 覆盖的场景类别：
  1. **正常场景**：固定 UTC+8 时区周一至周五 `09:00–17:00` → UTC `01:00–09:00`；
     区间字段、时长、来源、JSON 可序列化；函数式与凭证便捷方法一致。
  2. **边界**：半开区间起点含/终点不含；转换点 `at` 取 after 偏移；重复小时
     `05:00/06:00/07:00` 三个边界；闭馆 `start/end` 边界；凭证 `validFrom/validTo`
     边界（含 `2026-10-31T23:59:59Z` 与 `2026-11-08T00:00:00Z`）；无效日期/
     时钟/偏移/查询参数抛错。
  3. **题面专项**：春跳整小时跨越与完全落入跳空；秋回三种签发选择的区间与序号；
     非 60 分钟（30 分钟）任意偏移切换；乱序转换表排序。
  4. **交错情况**：跨午夜时段 × 节假日三种对照（节假日在开始日/在结束日/在次日
     周一）；绝对时间闭馆跨过秋回转换点并优先扣除；闭馆 + 节假日 + 跨午夜 +
     秋回同周的完整区间快照与 12 个关键时刻准入探针；重叠窗口合并与来源汇总；
     显式 `{from,to}` 区间裁剪与候选日期扩展。
  5. **工程约束**：无第三方依赖（`package.json` 无 dependencies）；测试不依赖机器
     本地时区；全部输入为仓库内虚构日期与偏移表。

未覆盖/如实说明：本实现只做题面规定的时间语义与防御性输入校验，不涉及真实身份
认证、签名令牌、持久化或网络服务；没有对任何真实时区数据库（IANA）做校验，时区
正确性以调用方传入的转换表为准；未运行也未生成任何攻击/利用/绕过内容。
