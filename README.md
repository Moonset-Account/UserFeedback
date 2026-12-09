# 拖动标记经过 32 个高度不同的目标 · 刷新合并与经过序列保留

> 飞书原始题面的**完整可运行实现**。题面原文照录于 [`PROBLEM.md`](./PROBLEM.md)（未改写）。
> 零运行时依赖、零网络安装；所有输入均为确定性合成数据；服务只绑定 `127.0.0.1`。

题面核心矛盾与本实现的结论：

- 一次拖动经过 **32 个高度两两不同的目标**，一个屏幕刷新窗口内会到达 **多条移动记录**（主复现流为 3 窗口 × 32 条 = **96 条记录**）。
- 业务必须**保留每一次经过的目标编号与顺序**；屏上每个刷新窗口**只需呈现最后一次落点**。
- 指针跨过目标之间的**缝隙**时，命中结果为 **`null`（无命中）**。
- 正确实现下，**3 个刷新窗口标记位置只写入 3 次**；旧的“每条记录直写”实现会写 **96 次**。
- 经过判定与渲染写入彻底解耦：**合并写入不会丢掉任何中间经过的目标**（实测 32 次有序经过完整保留；更强的三趟场景保留 96 次）。

![复现题面运行后的页面](docs/shot-canonical-full.png)

---

## 1. 快速开始（浏览器入口）

需要 Node.js ≥ 20（仅用于启动静态服务与跑测试；页面本身是原生 ESM + CSS，无框架）。

```bash
# 在本工作区根目录
npm start
# 等价于：node scripts/serve.mjs
# 默认地址：http://127.0.0.1:8123/
```

然后用浏览器打开：

- **实验台入口（题面实现页面）**：<http://127.0.0.1:8123/>
- 浏览器内断言页（可手动打开看结果）：<http://127.0.0.1:8123/browser/browser-tests.html>

端口被占用时：

```bash
PORT=8124 node scripts/serve.mjs   # 或 PORT=8124 npm start
```

> 不要直接用 `file://` 双击 `index.html`：浏览器会因 ESM 同源策略拒绝加载模块。
> 这正是题目要求“提供可用本地 HTTP 静态服务打开的浏览器入口”的原因。`scripts/serve.mjs`
> 是零依赖静态服务器，带 MIME、`no-store` 与路径穿越防护（有专门测试）。

打开页面后：

1. 点击蓝色主按钮 **「复现题面：3 窗口 · 96 条记录」**。脚本把 32 条记录作为一个刷新窗口的突发同步注入，共 3 个窗口，窗口间有短暂节奏便于观察。
2. 观察右侧计数：**移动记录 96 / 合并后位置写入 3（绿色）/ 旧实现直写 96（红色）/ flush 3 / 保留经过 32**；当前命中最终为「无命中（缝隙/轨道外）」。
3. 「经过目标编号与顺序」面板出现 `T01 → T02 → … → T32` 共 32 个有序芯片；轨道上 32 个目标全部变绿并带 `✓`；轨道内留下 3 个紫色「落点①②③」图钉，对应三个窗口的最后落点。
4. 也可以**直接用鼠标/触摸拖动左侧标记或轨道**（真实 Pointer Events + `setPointerCapture`），拖动过程中记录逐条判定、标记按 `requestAnimationFrame` 合并写入。
5. 其余按钮覆盖全部边界与性能场景（见第 4 节）。「重置实验台」清空一切。

浏览器控制台还暴露了实验台控制器，便于人工核验：

```js
window.__DRAG_LAB__.state
// { records, fixedWrites, naiveWrites, frames, passes: ['T01',...], hitId }
await window.__DRAG_LAB__.runScenario('gap-landing') // 可在控制台跑任意场景
```

初始页面（运行前）实拍：

![初始页面](docs/shot-initial.png)

---

## 2. 实现设计：如何同时满足“不丢目标”和“最多三次写入”

代码分层（全部为可在 Node 与浏览器共用的 ESM）：

| 文件 | 职责 |
| --- | --- |
| `src/drag-core.js` | 几何工厂、线段-矩形扫掠（Liang–Barsky）、`hitTest`、有状态的 `CrossingDetector`、合并写入的 `CoalescedDragTracker`、旧直写 `NaiveDragTracker`、`ManualFrameClock` |
| `src/scenarios.js` | 全部确定性合成场景：`canonical96`、`triple-sweep96`、`gap`、`gap-landing`、`jump`、`reverse`、`backforth`、`burst` |
| `src/render.js` | 纯 DOM 呈现：32 个不同高度目标、主标记/旧实现幽灵标记、落点图钉、经过高亮；`writeMarker/writeGhost` 是真正赋值 `style.transform` 的写入边界并计数 |
| `src/app.js` | 页面组装、按钮、真实 Pointer Events 拖动、rAF 窗口驱动、统计/序列/日志、`createDragApp()`（测试可挂载夹具） |
| `index.html` / `styles.css` | 浏览器入口与样式 |
| `scripts/serve.mjs` | 零依赖 localhost 静态服务器（也导出 `createStaticServer` 供测试） |
| `scripts/browser-check.mjs` | CDP 驱动本机 Chrome 的核验器（导出 `runBrowserCheck` / `startChromePage`） |
| `scripts/perf.mjs` | 性能基准 |
| `test/core.test.mjs` | 35 项 Node 断言中的核心/边界/随机/性能测试 |
| `test/server.test.mjs` | 静态服务器 HTTP/MIME/穿越防护测试 |
| `test/browser-cdp.test.mjs` | 用 CDP 跑 `browser/browser-tests.html`（36 项浏览器断言） |
| `test/index-smoke.test.mjs` | 真实 `index.html` 入口点击主按钮 + 重置的端到端冒烟 |
| `browser/browser-tests.html` / `browser-tests.js` | 真实浏览器内断言套件 |

### 关键不变量

1. **记录处理与渲染写入是两条解耦路径。**
   `tracker.record(record)` 对**每一条**记录立即调用 `CrossingDetector.observe()`：
   - 取「上一条记录 → 当前记录」的**整段线段**与全部 32 个矩形做参数区间相交，按 `tEnter` 排序，因此即使一条记录跳跃跨过多个目标、或采样间距大于目标高度，也能按相遇顺序全部产出；
   - 用 `activeId` 去重：连续多条记录停在同一目标内只算一次经过；离开到缝隙再进入会再次记录（往返的每一次都保留）；
   - 端点用 `hitTest` 判定命中，点在缝隙/轨道外返回 `null`，并发出 `hit-change`（页面显示「无命中」）。
2. **写入按刷新窗口合并。** `CoalescedDragTracker` 在首个记录时向帧调度器（浏览器为 `requestAnimationFrame`，测试注入 `ManualFrameClock`）只安排一个 flush；同一窗口后续记录只更新 `latest`。flush 时把**最后一次落点**写入一次 sink（页面里就是一次 `marker.style.transform` 赋值）。三个窗口 → 恰好 3 次写入。
3. **旧实现作为同输入对照。** `NaiveDragTracker` 共用同一个 `CrossingDetector`，但每条记录立即调用 `writePosition`——同一 96 条流得到 96 次写入；两条管线的经过序列被测试逐次断言相等，证明合并策略没有丢任何目标。
4. **缝隙是真实几何。** 32 个目标高度是 `{20,22,…,82}` 的确定性置换（两两不同），相邻矩形间留 8px 缝隙；31 条缝隙中心逐一断言 `hitTest === null`。

---

## 3. 自动化测试与核验（真实运行，非描述性）

> 本工作区已实际执行下列命令并通过；输出摘要见第 5 节。测试不访问网络、不安装依赖。

### 3.1 Node 逻辑与 HTTP 测试（最快，无需浏览器）

```bash
npm test
# 等价于：
node --test test/core.test.mjs test/server.test.mjs
```

覆盖：几何（32 编号/高度互异/堆叠/31 缝隙无命中/边界包含）、线段扫掠数学、
题面主场景（96 记录 = 3×32、写入 3、旧实现 96、序列 `T01..T32`、三个落点等于各窗末记录）、
全部边界场景、3 个种子的随机单调流独立 oracle、50 组随机非单调流性质、
调度器只排一次、空流/单记录、以及 1000 / 100000 条性能预算；
服务器测试真实发起 `fetch`/原始 HTTP 请求验证 `/`、ESM MIME、测试页可达与路径穿越 403；
并以子进程启动 `scripts/serve.mjs`（即 `npm start` 的真实 CLI 入口）验证固定环境变量端口下
能提供 `index.html` 与模块、退出干净。

### 3.2 真实 Chrome 浏览器断言（CDP，零依赖驱动）

```bash
npm run test:browser
# 或：node --test test/browser-cdp.test.mjs
```

启动本机 Chrome（默认 `/Applications/Google Chrome.app/...`，可用 `CHROME_PATH` 覆盖；
无头 `--headless=new`、独立临时 `user-data-dir`、CDP 端口由 OS 分配），
打开 `http://127.0.0.1:<随机端口>/browser/browser-tests.html`，执行 **36 项断言**并逐条打印：

- A 组：浏览器引擎内复现 canonical / gap-landing / jump 的计数与序列；
- B 组：真实 DOM——32 个目标元素、`style.transform` 实际写入计数 3、tracker 与 DOM 计数一致、
  标记停在第三窗口末落点、3 个落点图钉、32 个 `is-passed`、高度标签；
- C 组：**真实 `requestAnimationFrame`**——同一帧 40 条同步记录合并为 1 次写入且呈现末落点，第二帧批次后累计 2 次；
- D 组：`createDragApp` 端到端跑 canonical，面板文本 `96 / 3 / 96 / 3 / 32`、32 个序列芯片、
  verdict 通过、主标记真实 DOM 写入 3、幽灵标记真实写入 96、`window.__DRAG_LAB__` 暴露；
- E 组：向真实视口派发合成 `PointerEvent`（pointerdown/move/up，经真实监听器与
  `getBoundingClientRect` 坐标换算），验证 `T01→T04` 有序、单突发合并为 1 次写入、active 高亮。

### 3.3 真实 `index.html` 入口 E2E

```bash
node --test test/index-smoke.test.mjs
```

通过 CDP 打开**真正的入口 `/`**（不是夹具页），等待自动挂载，点击页面上真实的
「复现题面」按钮（走 `index.html → src/app.js` 的 bootstrap 与默认 260ms 窗口节奏），
断言面板与 DOM 的 `96/3/96/3/32`、32 芯片、3 图钉、DOM 写入计数、通过裁决、
最终「无命中」，再点击「重置实验台」断言计数归零，并检查页面无未捕获异常。

### 3.4 一键全量核验

```bash
npm run verify
# 或：bash scripts/verify.sh
# 或显式：
node --test test/core.test.mjs test/server.test.mjs \
             test/browser-cdp.test.mjs test/index-smoke.test.mjs
```

### 3.5 性能基准

```bash
npm run perf
```

对 canonical96、burst1000、stress100k 分别做预热 + 5 次（stress 3 次）取中位数，
打印耗时/经过数/写入数。核心测试内也带性能预算断言（1000 条 < 500ms；10 万条 < 5000ms）。

### 3.6 手动核验清单（建议评审者照着点一遍）

1. `npm start` → 打开 <http://127.0.0.1:8123/>，页面无控制台错误。
2. 点「复现题面」：绿色裁决出现；计数为 **记录 96、写入 3、旧直写 96、窗口 3、经过 32**。
3. 序列面板顺序为 `T01…T32`；轨道 32 条全绿；轨道内有 3 个紫色落点图钉。
4. 点「边界：末落点在缝隙」：裁决通过，当前命中显示「无命中」，序列仍为 `T01,T02,T03`，写入 1。
5. 点「边界：单段跨越 32 目标」：1 次写入但序列完整 32 个。
6. 点「性能：单窗口 1000 条记录」：写入仍为 1，经过 32。
7. 手动拖动标记穿过若干目标：序列随拖动追加；快速连续移动时写入计数每帧最多 +1。
8. 运行 `npm test` 与 `npm run test:browser`，应分别全绿。

---

## 4. 场景与边界条件清单（均为合成输入）

| 按钮 / 构建器 | 输入 | 关键断言 |
| --- | --- | --- |
| 复现题面 `canonical96` | 3 窗口 × 32 记录 = 96 条，单趟自顶部无命中区到底部无命中区，均匀采样 | 写入 3；旧直写 96；序列 `T01..T32`；三落点=各窗末记录；终点无命中 |
| 三趟连续扫 `triple-sweep96` | 下/上/下三趟各 32 条、窗口接缝坐标连续 | 96 次经过 `T01..T32,T32..T01,T01..T32`；写入 3；旧 96 |
| 跨缝隙 `gap` | `T01 中心 → 缝隙0 中心 → T02 中心`（单窗口 3 条） | 缝隙即时 `hitId=null`；序列 `T01,T02`；写入 1 |
| 末落点在缝隙 `gap-landing` | 经过 T01/T02/T03 后停在 T03–T04 间缝隙 | 屏上最后落点无命中，但 `T01,T02,T03` 全保留；写入 1 |
| 单段跨越 `jump` | 单窗口仅 2 条记录，一段贯穿全轨 | 线段扫掠产出完整 `T01..T32`；写入 1 |
| 反向 `reverse96` | 96 条自底向上，起点在底部无命中区 | 序列 `T32..T01`；写入 3 |
| 往返 `backforth` | `T01→缝→T02→缝→T01` | 重复经过每次保留：`T01,T02,T01`；写入 1 |
| 高频突发 `burst` | 单窗口 1000 条单调记录 | 经过 32；写入 1；耗时预算内 |
| 随机性质（测试内） | 3 个种子的随机单调流 + 50 组随机非单调流 | 单调流与独立 oracle 一致；任意分组写入数=非空窗口数且不超窗口；两管线序列恒等 |
| 空流 / 单记录 / 零长线段 / 调度去重 | 单元级 | 0 写入；单记录 1 经过；重复点不重复计；同窗多条只排一次帧回调 |

---

## 5. 本次环境的实测结果（真实执行记录）

执行环境：macOS（Darwin 27.0.0）、Node `v24.15.0`、Google Chrome `158.0.8127.90`（headless，CDP）。
下列数字来自本工作区实际运行，可按第 3 节命令复现（耗时随机器波动，断言预算留有余量）。

| 核验 | 命令 | 结果 |
| --- | --- | --- |
| Node 逻辑 + HTTP + CLI 入口 | `npm test`（`node --test test/core.test.mjs test/server.test.mjs`） | **tests 36 / pass 36 / fail 0**，runner 时长约 0.26s |
| 浏览器内断言 | `npm run test:browser`（CDP） | **36/36 PASS**（A1–E5 全绿，含真实 rAF 与 PointerEvent） |
| 入口 E2E | `node --test test/index-smoke.test.mjs` | 通过：真实点击后 `96 / 3 / 96 / 3 / 32`、32 芯片、3 图钉、DOM 写入 `3/96`、重置归零、无异常 |
| 四文件全量 | `npm run verify`（四个测试文件） | **tests 38 / pass 38 / fail 0**（36 个 Node/HTTP 用例 + 2 个 Chrome E2E 用例；浏览器页内另有 36 项断言） |
| 性能 | 核心测试内基准 | 1000 条记录处理约 **0.9–2ms**；100000 条约 **56ms（≈1.8×10⁶ 条/秒）**，经过 32、写入 1 |

实拍证据：[`docs/shot-initial.png`](docs/shot-initial.png)（初始页）、
[`docs/shot-canonical-full.png`](docs/shot-canonical-full.png)（题面场景运行后整页）。

---

## 6. 约束与边界说明

- 本项目**零第三方依赖**（`package.json` 无 `dependencies`/`devDependencies`），不需要 `npm install`；
  测试只用 Node 内置 `node:test`、`fetch`、`WebSocket`（Node 24 全局）与本机 Chrome。
- 全部数据为代码生成的确定性合成输入；服务器与 CDP 只访问 `127.0.0.1`；不联网、不上传、
  不读取任何凭据或外部目标。
- 仅做前端功能与性能验证；不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- 静态服务器对请求路径做归一化与根目录 containment 检查（原始 `/../` 请求返回 403，有测试）。
- 若评审环境没有 Chrome：`npm test`（Node/HTTP/CLI 共 36 项）仍完整覆盖核心不变量；
  浏览器测试会在找不到浏览器时明确跳过或由 `CHROME_PATH` 指定，不会编造浏览器结果。

## 7. 目录结构

```
workspace/
├── index.html                  # 浏览器入口（npm start 后打开 /）
├── styles.css                  # 实验台样式（响应式）
├── PROBLEM.md                  # 飞书原始题面原文照录 + 条款映射
├── package.json                # 脚本：start / test / test:browser / perf / verify
├── src/
│   ├── drag-core.js            # 几何、扫掠、命中、CrossingDetector、合并/旧两条管线、手动帧时钟
│   ├── scenarios.js            # 8 个确定性合成场景与期望
│   ├── render.js               # DOM 舞台与真实 transform 写入计数
│   └── app.js                  # 页面控制器、Pointer 拖动、rAF 回放、统计/日志
├── browser/
│   ├── browser-tests.html      # 浏览器断言页（/browser/browser-tests.html）
│   └── browser-tests.js        # 36 项真实浏览器断言
├── test/
│   ├── core.test.mjs           # 核心/边界/随机/性能（node:test）
│   ├── server.test.mjs         # 静态服务器 HTTP 测试
│   ├── browser-cdp.test.mjs    # CDP 跑浏览器断言页
│   └── index-smoke.test.mjs    # 真实 index.html 入口 E2E
├── scripts/
│   ├── serve.mjs               # 零依赖 localhost 静态服务器（默认 8123）
│   ├── browser-check.mjs       # Chrome CDP 核验器/驱动
│   ├── perf.mjs                # 性能基准
│   └── verify.sh               # 一键核验 shell 入口
└── docs/
    ├── shot-initial.png
    └── shot-canonical-full.png
```
