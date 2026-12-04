# 确认输入判读库（confirm-matrix-reader）

共享身份终端的机械键矩阵确认输入判读库。给定面板键位、逐行扫描读数、开始时已知键态与
实际确认时窗，枚举所有满足物理与扫描约束的按键轨迹，并判断操作者是否**确实按下了确认键**。

仅依赖 Node.js 内置能力（`node:test`、BigInt），无第三方依赖，不需要联网。

## 物理与扫描模型

- 面板是 `rows × columns` 的行列机械键矩阵，键位于行列交点。
- 驱动某一行时，从该行出发，沿当前**闭合键**在“行顶点—列顶点”二部图上做连通分量遍历，
  该分量内出现的每一列都会点亮。多个键同时闭合产生矩阵“重影”：单份读数无法区分究竟是
  分量内哪几个键闭合。
- 各行按固定顺序循环扫描，每个读数对应一个时刻 `t = 0..T-1`。
- 相邻两次扫描之间**至多有一个键**改变状态（按下或释放）。
- 同一个键在时刻 `p` 按下后，至少保持 `holdBeats` 拍，即最早只能在 `p + holdBeats` 时刻释放。
- 一次“合格确认”定义为：**确认键的按下事件**（释放不算）发生在闭区间
  `[window.start, window.end]` 内。开始时已闭合的确认键不产生按下事件，因此不计为确认。

## 判读结论

| `status` | 含义 |
|---|---|
| `confirmed` | 每一条可行轨迹都包含一次合格确认，可以签出 |
| `ambiguous` | 同时存在“有合格确认”和“无合格确认”的可行轨迹；`witnesses` 各给一条可复算轨迹 |
| `not_confirmed` | 存在可行轨迹，但没有任何一条包含合格确认 |
| `no_solution` | 不存在可行轨迹；`wiringFault=true` 表示接线/读数异常（任何闭合掩码都无法产生某份读数），`wiringFault=false` 表示读数本身可实现、但保持拍数等约束无解 |

歧义时严格按题面给出两条轨迹：`witnesses.withConfirmation` 与
`witnesses.withoutConfirmation`，均包含逐拍事件与逐时刻闭合键快照，可用 `verifyTrajectory`
独立复算。

## 公开 API

### `interpretConfirmation(input)`

入参 `input`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `rows` / `columns` | 正整数 | 面板行列数 |
| `keys` | `{row,col}[]`，可选 | 键位布局；省略时默认每个交点都有键 |
| `confirmKey` | `{row,col}` | 确认键，必须属于 `keys` |
| `readings` | 数组 | 逐行读数，元素为 `[c0,c1,...]`（行号按扫描顺序 `t % rows` 循环）或 `{row, lit:[...]}` |
| `initialClosed` | `{row,col}[]`，可选 | 开始时已知闭合的键，默认 `[]` |
| `holdBeats` | 非负整数，可选 | 最小保持拍数，默认 `1` |
| `window` | `{start,end}` | 确认时窗（闭区间，时刻为扫描下标） |

结构化入参错误（缺字段、越界键位、窗口倒置等）抛 `TypeError`；物理上不可能的读数不抛异常，
而是返回 `status: 'no_solution'`。

返回对象：

```jsonc
{
  "status": "ambiguous",
  "wiringFault": false,
  "feasibleTrajectoryCount": 6,          // 末端不同（物理状态,确认标记）节点数（按状态去重）
  "witnesses": {
    "withConfirmation": { /* 轨迹，见下 */ },
    "withoutConfirmation": { /* 轨迹，见下 */ }
  }
}
```

`no_solution` 时额外含 `reason`（`wiring_fault_no_mask_matches_reading` 或
`no_transition_under_hold_constraint`）与 `atTime`（首个不可匹配时刻）。

轨迹对象：

```jsonc
{
  "events": [ { "type": "press" | "release" | "none", "time": 2,
                "key": {"row":0,"col":1}, "isConfirmKey": true } ],
  "states": [ { "time": 0, "closed": [ {"row":0,"col":1} ] } ], // t=0..T 共 T+1 个快照
  "confirmPressTimes": [2],
  "qualifyingConfirmPressTimes": [2],
  "hasQualifyingConfirmation": true,
  "panel": {"rows":1,"columns":2},
  "window": {"start":2,"end":2}
}
```

### `verifyTrajectory(trajectory, input)`

不依赖搜索内部状态，从 `initialClosed` 出发逐拍重放事件，独立核对：

1. 事件与逐时刻闭合键快照一致（不能按已闭合键、不能释放未闭合键）；
2. 释放时已满足 `holdBeats`；
3. 每拍至多一个键改变；
4. 每拍闭合键集合的连通分量点亮列与 `readings` 完全一致；
5. 轨迹自报的合格确认时刻/标记与按事件重算结果一致。

返回 `{ valid, errors, hasQualifyingConfirmation }`。

### `connectedColumns(row, mask, keyList, rows, columns)`

纯物理函数：给定闭合键 BigInt 掩码，返回驱动 `row` 时点亮的列集合（`Set<number>`）。

### 状态常量

- `INTERPRETATION_STATUS`：`confirmed` / `ambiguous` / `not_confirmed` / `no_solution`
- `NO_SOLUTION_REASON`：`wiring_fault_no_mask_matches_reading` /
  `no_transition_under_hold_constraint`

## 使用示例

```js
import { interpretConfirmation, verifyTrajectory } from './src/index.mjs';

const result = interpretConfirmation({
  rows: 1, columns: 2,
  confirmKey: { row: 0, col: 1 },
  readings: [[], [1], [1], []],
  initialClosed: [],
  holdBeats: 1,
  window: { start: 1, end: 2 },
});

console.log(result.status); // 'confirmed'
for (const t of [result.witnesses.withConfirmation, result.witnesses.withoutConfirmation]) {
  if (t) console.log(verifyTrajectory(t, input)); // { valid: true, ... }
}
```

## 运行方法

```bash
node --version            # 开发与验证环境：v24.15.0
node --test tests/*.test.mjs
```

## 实现要点

- 搜索状态为 `(闭合键掩码 BigInt, 各键按下时刻 Map)`，按完整签名记忆化；
  前沿额外携带一位“是否已出现合格确认”的自动机标记。
- 每拍枚举三种转移：无变化、释放一个满足保持拍数的闭合键、按下一个未闭合键，
  再用连通分量读数过滤；天然保证每拍至多一个键改变。
- 父边按 `(时刻, 物理状态, 目标标记)` 并区分源标记存储，保证重建出的两条歧义轨迹
  各自的确认标记与事件链自洽。
- 无解诊断会再跑一次**忽略保持拍数**的松弛搜索：松弛后仍无解判定为接线异常，
  松弛后有解则归因为保持拍数约束。
- 复杂度随键数与序列长度指数增长，面向小面板的穷举式判读；测试规模（≤3×3、T≤9）毫秒级完成。

## 验证范围（实测）

测试命令 `node --test tests/*.test.mjs`，共 28 个用例，全部通过。覆盖：

- **正常签出**：窗口内按下确认键、所有可行轨迹都确认 → `confirmed`；
- **窗口边界**：`start` 上的按下合格、`end+1` 上不合格、窗口末端的释放事件不算确认；
- **多键交错**：普通键按下/保持/释放与确认键按下交错的确定性轨迹；
- **矩阵重影歧义**：2×2 面板同一份读数同时支持有/无确认两条轨迹，两条轨迹均通过
  `verifyTrajectory` 独立复算；数组读数与显式 `{row,lit}` 等价；
- **重影隐藏确认**：确认键在非所在行扫描间隔静默按下/释放，同一末端下双标记轨迹自洽；
- **保持拍数**：不足 `holdBeats` 释放 → `no_solution` 且 `wiringFault=false`，放宽拍数后可签出；
- **接线异常单独标记**：稀疏布局无连通路径、越界列、跨分量列集、序列中段异常的 `atTime` 定位；
- **初始键态**：初始闭合的确认键不计确认；释放后重新按下可构成合格确认；
- **边界**：空读数序列、每拍至多一键改变（需要两键同变时无解）、结构化入参抛 `TypeError`；
- **复算防篡改**：删除事件或伪造确认标记会被 `verifyTrajectory` 抓到；
- **穷举交叉验证**：对 2×2/2×3 面板 80 组固定种子合成随机读数，用独立暴力参考实现
  （重写轨迹枚举与分类，仅共享纯物理函数）逐例比对四种分类，并对所有返回轨迹独立复算；
  另含接线异常与保持拍数无解的确定性/随机交叉用例。

所有数据均为本地合成，无真实目标、无网络访问、无外部依赖安装。
