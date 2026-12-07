# layout-release-check

面向「外部维修方只能看到公开字段偏移和记录总长」场景的离线发布检查器。

给定一套小型结构描述（基本类型、定长数组、可嵌套记录、联合体）以及若干
**秘密类型**（类型名已知、具体候选择由输入给出），本工具在发布新的二进制
布局前做两件事：

1. 把**待发布布局**与**已公开布局**取联合，枚举所有与公开观测相容的联合赋值，
   列出每个秘密类型**仍然可能的候选选择**；
2. 如果新发布会把某个此前仍不确定的秘密类型**唯一确定**，则拦截发布，并给出
   一组足以排除其他候选的公开观测（记录总长或公开字段偏移，且为最小子集）。

同名秘密类型在所有记录里共享同一种选择；本实现不接触任何真实目标、账户或
设备，所有输入均为合成结构描述，全程离线、零第三方依赖。

## 运行环境

- Node.js 24.15.0（仅使用内置模块 `node:test`、`node:assert`、`node:fs` 等）
- 无需安装任何依赖

## 目录结构

```
src/layout.mjs    类型解析与布局计算（尺寸/对齐/偏移，带记忆化与环检测）
src/observe.mjs   从布局提取公开观测（公开字段路径偏移 + 记录总长）
src/check.mjs     候选枚举、联合可行性、唯一确定拦截、排除性观测集
src/index.mjs    聚合导出
bin/release-check.mjs  CLI 包装
examples/         合成示例输入
tests/            node:test 测试（43 个用例）
```

## 类型表达式

```jsonc
// 基本类型：尺寸与对齐均由输入给出
{ "kind": "basic", "name": "u32", "size": 4, "align": 4 }

// 记录：字段可标记 public；记录名可选
{ "kind": "record", "name": "Device", "fields": [
  { "name": "id", "type": "u8", "public": true },
  { "name": "slot", "type": "S", "public": false }
]}

// 联合体：成员共享偏移 0，尺寸取最大成员并按最大对齐向上取整
{ "kind": "union", "name": "U", "members": [
  { "name": "a", "type": "u16" },
  { "name": "b", "type": "u32" }
]}

// 定长数组：元素按 element.size 紧密排列
{ "kind": "array", "element": "u8", "length": 3 }

// 字符串表示命名引用，可指向 registry 中的类型或 secrets 中的秘密类型
"u32"
```

布局规则（C 风格）：

- 字段偏移 = 按字段对齐向上取整后的当前游标；记录总长再按记录对齐向上取整。
- 记录对齐 = 各字段对齐的最大值；联合体对齐 = 各成员对齐的最大值。
- 数组成员的绝对偏移路径形如 `cells[1].tick`；联合成员路径形如 `value.one.flag`。
- 空记录/空联合体尺寸为 0、对齐为 1；零长数组不占字节但保留元素对齐。
- 基本类型的 `size` 必须是 `align` 的非零整数倍；递归类型引用会被拒绝。

## 公开 API

### `releaseCheck(input) -> result`

输入对象：

| 字段 | 说明 |
| --- | --- |
| `registry` | 命名类型表达式表（记录/联合体/基本类型/数组） |
| `secrets` | `{ 秘密名: { candidates: [类型表达式…] } }` |
| `published` | 已公开布局：`[{ record, size, offsets: [{ path, offset }] }]` |
| `release` | 待发布布局：同 `published` 的完整对象，或在提供 `truth` 时直接给记录名 |
| `truth` | 可选，真实赋值 `{ 秘密名: 类型表达式 }`；纯记录名发布时必填 |

返回对象：

- `status`：`"allowed"`（没有秘密被新唯一确定）、`"blocked"`（有秘密被唯一
  确定）或 `"impossible"`（联合后不存在相容赋值，例如公开布局自相矛盾）。
- `possibleChoices` / `previouslyPossibleChoices`：联合后 / 联合前每个秘密
  仍可能的候选标签列表。
- `determined`：本次新确定的秘密，含 `secret`、`choice` 和对每个其他候选的
  `witnesses`，其中 `observations` 是最小公开观测子集，元素为
  `{ record, kind: "size", value }` 或
  `{ record, kind: "offset", path, value }`。
- `feasibleAssignmentCount`：联合后仍相容的联合赋值数量。

其他导出：`computeLayout`、`createLayoutEngine`、`observeRecord`、
`collectPublicOffsets`、`buildObservationMap`、`observationMatches`、
`deriveObservations`、`findFeasibleAssignments`、`validateSchema`。

### 最小调用示例

```js
import { releaseCheck, deriveObservations } from './src/index.mjs';

const registry = {
  u8:  { kind: 'basic', name: 'u8',  size: 1, align: 1 },
  u32: { kind: 'basic', name: 'u32', size: 4, align: 4 },
  Device: { kind: 'record', fields: [
    { name: 'id',   type: 'u8', public: true },
    { name: 'slot', type: 'S',  public: false },
    { name: 'seq',  type: 'u8', public: true },
  ]},
};
const secrets = { S: { candidates: ['u8', 'u32'] } };

// 方式一：由真实赋值自动生成公开观测
const result = releaseCheck({
  registry, secrets,
  published: [],
  release: ['Device'],
  truth: { S: 'u32' },
});

// 方式二：显式给出已/待公开的观测对象
const obs = [...deriveObservations({
  registry, secrets, truth: { S: 'u32' }, records: ['Device'],
}).values()];
releaseCheck({ registry, secrets, published: [], release: obs });
```

## CLI

```bash
node bin/release-check.mjs examples/device.json
```

- 退出码 `0`：`allowed`；`2`：`blocked` 或 `impossible`；`1`：用法/校验错误。
- 标准输出为决策结果的 pretty JSON，错误信息走标准错误。

## 运行测试

```bash
node --test tests/*.test.mjs
# 或（package.json 已配置）
npm test
```

## 验证范围（全部使用本地合成数据）

`tests/layout.test.mjs`（15 个）：基本类型、字段/尾部填充、嵌套记录对齐、
联合体叠加与尺寸、定长数组步进、数组中的记录、空记录/空联合体、零长数组、
秘密名经赋值解析与跨记录共享、递归引用拒绝、非法基本类型、多级命名引用。

`tests/observe.test.mjs`（7 个）：仅公开字段产生偏移、嵌套私有记录内的公开
子字段路径、联合体成员命名空间、数组索引路径与步进、无公开字段时仅暴露
尺寸、观测相等判定、多记录观测图。

`tests/check.test.mjs`（18 个）：

- 正常场景：歧义发布放行并列出全部候选；唯一确定时拦截并给出基于总长的
  排除观测；等尺寸候选只能靠偏移区分；多秘密同次确定。
- 边界：字节级不可区分候选（`u8` 与 1×`u8` 数组）保持歧义；无秘密模式
  （含纯记录名发布且无需 `truth`）；重复/同构候选归一化；显式重名候选
  自动消歧；未知记录与非法真值校验；纯记录名发布需要 `truth`；两种发布
  写法等价；候选引用另一个秘密名时仍按联合赋值解析；空发布放行；同批
  重复记录去重处理。
- 交错情况：同一秘密跨记录共享约束；已确定秘密不重复上报；多记录逐步
  联合收敛到唯一赋值；公开布局互相矛盾返回 `impossible`；观测子集最小性
  通过重新枚举被排除候选做独立断言验证；嵌套记录+联合体+数组联合参与
  可行性计算。

`tests/cli.test.mjs`（3 个）：拦截退出码 2、放行退出码 0、畸形输入/缺参
退出码 1。

## 设计说明与限制

- 观测模型只包含**公开字段偏移**与**记录总长**两类；对齐、填充字节、私有
  字段不直接发布，仅通过偏移/尺寸形成侧信道。
- 候选枚举为笛卡尔积穷举并对布局/观测做记忆化，适用于题面要求的小型结构；
  排除观测按子集大小从小到大搜索，保证最小性，并带贪心收缩兜底。
- 不支持递归（变长）布局；所有记录尺寸静态可定。
- 本工具只做防御性的发布判断，不生成、执行任何利用或规避载荷。
