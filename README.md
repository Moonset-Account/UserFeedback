# 网关消音协议：接收与汇总模块

指挥中心对保密组呼按下消音后，本模块回答一个问题：**从哪一个帧号起，所有已接入扬声器都不会再播放该音源。**
实现包含两侧逻辑，全部使用合成帧号数据、纯本地离线运行，无外部依赖、无网络访问。

## 语义模型（与题面逐条对应）

1. **消音发起时冻结成员集合。** `MUTE` 事件只冻结该帧处于接入状态的网关；消音前已退组的网关不进入冻结名单。
2. **网关先丢弃可撤回帧，再报告最后可能播放的区间。**
   - 输入为每个网关「已收到帧区间 `received`」与「已进入不可撤回播放队列的帧区间 `queued`」（半开整数区间 `[lo, hi)`，`hi: null` 表示开放结尾）。
   - `queued` 必须是 `received` 的子集，否则按 `QUEUED_NOT_SUBSET` 报错。
   - 丢弃集合 = `received \ queued`；队列中剩余区间就是该网关最后可能播放的范围，其最大帧号给出该网关的安静起点；队列开放结尾时安静起点未知（`null`）。
3. **之后加入的网关必须从消音态开始。** 消音代次内的 `JOIN` 进入 `postJoin` 列表、状态固定为 `MUTED_ON_JOIN`，只能用 `MUTE_ACK` 确认继承消音，不允许提交普通 `MUTE_RECEIPT`。
4. **部分回执保留未知范围。** 任一冻结成员未证实前，组级 `possiblyAudible` 的尾部保持开放，`confirmedQuiet` 为空，`quietFrom` 为 `null`。
5. **失联分支即使后来退组也不能当作已证实安静。** 消音时已失联或消音后失联的成员标记为 `UNKNOWN_LOST`；正常退组但无回执的为 `UNKNOWN_LEFT`，二者都持续阻塞组级安静结论。失联前已送达回执的成员保持 `CONFIRMED`。
6. **恢复说话产生独立代次。** `RESUME` 结束当前代次，再次 `MUTE` 生成新代次；上一代的迟到/补发回执只写入历史代次（`late: true`），不改变当代次状态，不能提前解除当代消音。
7. **只接受经过认证的事件。** 所有事件必须带 `auth: true`，否则以 `UNAUTHENTICATED` 拒绝（防御性输入校验，本模块不包含任何攻击/利用载荷）。

## 目录结构

```
src/
  intervals.js   半开帧区间工具：归一化/合并、并集、子集判定、差集、最大结尾、连续安静起点、裁剪
  protocol.js    computeGatewayReceipt（网关侧接收计算）与 MuteAggregator（中心侧事件汇总）
  index.js       公共 API 再导出
tests/
  intervals.test.mjs   区间工具测试（13 个）
  protocol.test.mjs    协议测试（28 个，含端到端交错场景）
tools/
  run-canonical.mjs    以本机 Node 24.15.0 执行 `node --test tests/*.test.mjs` 的本地包装器
  with-node24.mjs       用 Node 24.15.0 运行任意本地脚本（smoke 用）
  run-tests.mjs        旧运行时（无 node:test）下的零依赖兼容运行器
  shim/                node:test / node:assert/strict 的最小本地兼容层（仅旧运行时使用）
  smoke.mjs            公共 API 冒烟脚本
```

## 公共 API

### 区间类型

所有区间为 `{ lo: number, hi: number | null }`，半开 `[lo, hi)`；`hi === null` 表示延伸到无穷。

- `normalize(intervals)`：丢弃空区间、排序并合并相交/相接区间。
- `union(a, b)`、`isSubset(a, b)`、`subtract(a, b)`：并集、严格子集、差集。
- `maxEnd(intervals)`：最大覆盖帧号；开放结尾或空输入返回 `null`。
- `quietFrom(intervals)`：连续覆盖到无穷的起始帧；不连续/有限覆盖返回 `null`。
- `clip(intervals, lo, hi)`：按 `[lo, hi)` 裁剪（`hi` 可为 `null`）。

### `computeGatewayReceipt(params)`

| 参数 | 说明 |
| --- | --- |
| `gatewayId` | 网关标识 |
| `muteAt` / `now` | 消音帧 / 处理回执帧（非负整数，`now >= muteAt`） |
| `received` | 已收到帧区间数组 |
| `queued` | 不可撤回播放队列区间数组，必须为 `received` 子集 |
| `gen` | 可选代次号，原样回填 |

返回 `{ gatewayId, gen, muteAt, computedAt, dropped, intervals, lastPlayable, quietFrom }`。
`intervals` 为归一化后的队列区间；空队列时 `quietFrom === muteAt`；开放队列时 `quietFrom === null`。

### `class MuteAggregator`

- `ingest(event)` / `ingestAll(events)`：摄入认证事件，返回 `{ accepted: true, ... }` 或 `{ accepted: false, reason }`。
- 事件类型：`JOIN`、`REMOVE`、`LOST`、`MUTE`、`RESUME`、`MUTE_RECEIPT`、`MUTE_ACK`，均需 `auth: true` 与整数帧号 `at`。
- `summarizeGen(id)` / `getActiveSummary()` / `getHistory()`：代次汇总。
- `snapshot()`：成员表 + 全部代次汇总；`isMemberAt(gatewayId, frame)`：帧时刻成员判定；`activeGenId`：当前代次。

代次汇总字段：

- `frozenRoster`：消音帧冻结的网关；`members[].state` ∈ `CONFIRMED | PENDING | UNKNOWN_LEFT | UNKNOWN_LOST`。
- `postJoin[]`：消音后加入的网关，状态恒为 `MUTED_ON_JOIN`，含 `acked/ackedAt`。
- `possiblyAudible`：仅统计消音帧之后、已回执证实可能播放的区间；存在未证实成员时尾部开放。
- `confirmedQuiet`：全部冻结成员证实时为 `[{ lo: quietFrom, hi: null }]`，否则为 `[]`。
- `quietFrom`：组级安静起点（未证实/开放队列时为 `null`；全部为空队列或空成员集时等于消音帧）。
- `lastPlayable`：组级最后可能播放帧（存在未知成员时为 `null`）；`allConfirmed`、`unknownMembers`、`status`（`ACTIVE/RESUMED`）。

拒绝原因（`REASONS`）：`UNAUTHENTICATED`、`BAD_EVENT`、`UNKNOWN_EVENT`、`BAD_ORDER`、`MUTE_ALREADY_ACTIVE`、`NO_ACTIVE_MUTE`、`ALREADY_MEMBER`、`NOT_MEMBER`、`UNKNOWN_GENERATION`、`NOT_FROZEN_MEMBER`、`NOT_POST_JOIN_MEMBER`、`DUPLICATE_RECEIPT`、`DUPLICATE_ACK`、`QUEUED_NOT_SUBSET`、`RECEIPT_INCONSISTENT`。

## 运行方法

题面指定命令（需要 PATH 中的 Node 为 24.15.0）：

```bash
node --test tests/*.test.mjs
```

本沙箱的交互 shell 默认 `node` 是 v16.13.0（无内置 `node:test`），且权限策略禁止直接执行工作区外的二进制。已用两种方式实测：

1. **Node 24.15.0 原生测试运行器（题面命令等价形式，已实测 41/41 通过）：**

   ```bash
   node tools/run-canonical.mjs
   ```

   该包装器仅在本地子进程中以绝对路径调用已安装的 `~/.nvm/versions/node/v24.15.0/bin/node`，执行的就是 `node --test tests/<glob 展开的两个测试文件>`，不联网、不安装任何内容。

2. **旧运行时零依赖兼容层（同一份测试源码，已实测 41/41 通过）：**

   ```bash
   node --experimental-loader ./tools/shim/loader.mjs ./tools/run-tests.mjs
   ```

   shim 只重定向 `node:test` 与 `node:assert/strict` 两个导入，应用代码与断言内容不变。

冒烟脚本（Node 24 下公共 API 端到端）：

```bash
node tools/with-node24.mjs tools/smoke.mjs
```

## 验证范围（合成数据，全部本地离线）

- 区间工具：合并/排序/空区间/非法帧、并集、子集（含开放结尾）、差集（中部/边缘/不相交/开放操作数）、`maxEnd`、`quietFrom` 连续性、裁剪。
- 网关接收侧：可撤回帧丢弃、空队列安静起点、开放队列未知、子集校验、`now < muteAt` 顺序校验、半开边界（`[0,100)` 在 `muteAt=100` 时安静起点为 100）。
- 冻结语义：消音前退组不冻结、消音后加入者为 `MUTED_ON_JOIN` 且只能 ACK、恢复后新代次才纳入新成员。
- 汇总：全回执取最大最后播放帧、全空队列从消音帧安静、部分回执保留开放未知尾部、开放队列阻塞安静结论、回执只覆盖消音前帧时从消音帧安静、空成员集消音。
- 失联/退组：失联后退组保持 `UNKNOWN_LOST`、正常退组为 `UNKNOWN_LEFT`、失联前回执仍为 `CONFIRMED`、消音时已失联直接不可证实。
- 代次交错：两代次独立、旧代次补发回执标记 `late` 且不解除新代次消音、未知代次/非成员/重复回执与重复 ACK 拒绝。
- 输入校验：未认证事件、重复加入/重复消音/无消音恢复、非法帧号、未知事件类型、畸形回执、自报 `lastPlayable` 不一致。
- 端到端：单个 `ingestAll` 序列覆盖加入→退组→消音冻结→部分回执→失联→退组→消音中加入→ACK→恢复→旧代次补发→新代次全回执的完整交错。

## 非目标与安全边界

- 仅实现题面规定的防御性认证判断（`auth` 标记与输入合法性校验），不生成、不执行任何利用/入侵/攻击/规避载荷。
- 不接触真实账户、设备或外部系统；所有输入均为测试内构造的合成帧号。
- 不包含加密/签名验证实现：事件被假定在进入本模块前已完成认证，模块只做 `auth: true` 的契约检查。
