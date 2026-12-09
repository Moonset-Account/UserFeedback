# 回放拖动定位（Replay Scrub）

飞书原始题面（原样保留，未改写）：

> 回放页的一次拖动会经过好几个位置。拖着时地址栏要实时显示当前位置，松手才留下这次定位的最终落点。连续拖三次，每次经过2至12个不同位置，随后按浏览器后退、后退、前进，应依次回到第二次、第一次、第二次松手的位置，页面读数和地址栏保持一致。三次手势合计最多新增3项浏览历史。从不同起始编号重放时，中途经过的位置也必须真的在拖动期间显示。

## 题面要点拆解（这是验收标准，不是改写）

1. **拖动过程中**：页面读数与 `location.search` 都要实时随指针位置更新。
2. **松手时**：只把该次拖动的**最终落点**写入浏览历史（一次 push）。
3. **三次拖动**（每次经过 2–12 个不同位置）之后，按 `后退 → 后退 → 前进`，须依次落在：
   - 第二次拖动的松手位置
   - 第一次拖动的松手位置
   - 第二次拖动的松手位置
   （第三次拖动的落点是最新的历史项，两次后退会跳过它——见下方"历史模型"。）
4. **读数与地址栏一致**：每一步 `#readout` 的数字与 URL 查询参数必须相同。
5. **三次手势合计最多新增 3 项浏览历史**：拖动中的实时更新不得产生历史记录。
6. **不同起始编号重放**：起始位置可以是任意编号，中途经过的位置必须在拖动期间真实显示（不是只在松手时闪现）。

## 历史模型（为什么后退两次落在"第二次"）

设拖动开始前的基线历史项为 `B`。每次拖动只 push 一次：

```
B                    初始（基准项，例如 ?pos=起始编号）
B, D1                第一次松手
B, D1, D2            第二次松手
B, D1, D2, D3        第三次松手
```

指针停在 `D3`（第三次松手位置）时：

- `后退` → `D2`（第二次松手）✔
- `后退` → `D1`（第一次松手）✔
- `前进` → `D2`（第二次松手）✔

这正是题面要求的顺序。三次手势合计新增 3 项，符合"最多新增 3 项"。

拖动期间的实时读数使用 `history.replaceState` 改写**当前**历史项（而不是 push），
所以指针经过 12 个位置也只占 1 项历史；松手时才 `pushState` 落下这次定位。

## 运行

需要：Node.js ≥ 18（本轮实测 v24.15.0）、本机 Chrome（`/Applications/Google Chrome.app`）。

```sh
node server.js            # 默认 http://127.0.0.1:8130/
# 或指定端口
node server.js 8131
```

浏览器打开 http://127.0.0.1:8130/ 即可手动体验。

入口可用性自检（与手动使用走同一条 `server.js` 启动路径，自动打开 8130 并做一次真实拖动）：

```sh
npm run selfcheck        # 等价于 node --test selfcheck.js
```

实测输出：

```
静态服务：http://127.0.0.1:8130/
途经：30 → 85，松手落点：85
入口自检通过：http://127.0.0.1:8130/
```

## 自动验证（真实浏览器 + 真实指针事件 + 真实历史栈）

```sh
npm test                          # 等价于下一条
node --test 'tests/*.test.js'     # 跑全部用例
node --test tests/replay-drag.test.js   # 只跑单个文件
```

测试使用本机 Chrome 的 `--headless=new`，通过 DevTools 协议（CDP）派发
`mousePressed / mouseMoved / mouseReleased` 真实指针事件，并用 `Runtime.evaluate`
读取页面读数与 `location.search`，用页面 `history.back()` / `history.forward()`
走真实浏览器历史栈。不联网安装任何依赖，只连 `127.0.0.1`。

若 Chrome 不在默认路径，用环境变量指定：

```sh
CHROME_BIN=/path/to/chrome node --test 'tests/*.test.js'
```

用例清单（`tests/*.test.js`），本轮实测 10 项全部通过（另有 `selfcheck.js` 1 项通过）：

- `replay-drag.test.js`
  - 正常：三次拖动各经过 3/4/5 个不同位置；拖动中每个途经位置都断言读数与
    `?pos=` 一致，且 `history.length` 在拖动过程中不变；每个手势恰好新增 1 项；
    三次合计恰好新增 3 项；`后退 → 后退 → 前进` 依次落回 第二次/第一次/第二次 松手位置。
  - 边界：每手势恰好 **2** 个不同位置（下界）。
  - 边界：每手势恰好 **12** 个不同位置（上界）。
  - 边界：从不同起始编号（0 / 37 / 100 / 55 中间起始）重放，途经位置在拖动期间真实显示。
  - 边界：原地松手（落点与拖动前相同）不新增历史，且历史栈仍可用。
  - 边界：无中间停顿的连续快速拖动，三手势仍恰好新增 3 项。
  - 点击到当前位置不新增历史；点击到新位置恰好新增 1 项。

- `keyboard-deeplink.test.js`
  - 键盘 ←/→/End 一次按键 = 一次落点 = 一条历史；上下界夹取；无变化不新增历史。
  - 深链 `?pos=`：0–100 内直接生效；`999`、`-50`、`abc`、缺省分别规范化为 100/0/0/0，
    且该规范化不新增历史项。

- `server.test.js`
  - 静态服务返回页面（含 `#track` / `#readout`）；404、405、路径穿越被拒绝。

## 文件

```
index.html                回放页（单文件，无构建）
server.js                 零依赖静态服务器（只监听 127.0.0.1）
selfcheck.js              入口可用性自检（npm run selfcheck）
package.json              npm start / npm run selfcheck / npm test
tests/cdp.js              零依赖 CDP 驱动（启动 Chrome、派发事件、读状态）
tests/harness.js          共享一次服务器 + 一次 Chrome 实例
tests/replay-drag.test.js 核心手势/历史用例
tests/keyboard-deeplink.test.js
tests/server.test.js
```

## 设计说明

- 指针事件统一用 Pointer Events（`pointerdown/pointermove/pointerup/pointercancel`
  + `setPointerCapture`），鼠标与触摸同一套逻辑；位置按轨道边界夹取到 `0..100`。
- **两条路径，一个数据源**：
  - `preview(pos)`（拖动中）：改 `current` 后只 `history.replaceState` 改写**当前**历史项，
    因此无论经过多少个位置，`history.length` 都不变。
  - `finishDrag(pos)`（松手）：先把被 preview 改写的当前项 `replaceState` 还原成拖动前的 URL，
    再用 `pushState` 落下最终落点 —— 净效果是**每次完成手势恰好新增 1 项**。
    若落点与拖动前相同（原地松手），则不再 push，避免虚增。
  - `popstate` 时 `adoptFromUrl()`：一律以地址栏 `?pos=` 为准刷新读数，保证读数与地址栏一致。
- 起始编号来自 `?pos=`，缺省 `0`；非数字/越界夹取到 `0..100`，并规范写回地址栏（不新增历史）。
- 键盘可达性：轨道聚焦后 `←/→` 微调、`Home/End` 到端点；一次按键 = 一次落点 = 一次 push
  （值未变化则不 push）。
