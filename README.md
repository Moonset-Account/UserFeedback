# 飞书题面独立实现：IME 组合期候选词列表轮换 · 节点身份/选区延续与插入预算核验

本工作区在**独立空目录**中按题面原文实现了一个零依赖、可直接用本地 HTTP 静态服务打开的
前端场景与真实测试套件。全部数据为本地合成数据，只访问 `127.0.0.1` / `localhost`，
不联网安装、不访问外部目标、不读取凭据、不上传任何内容。

---

## 1. 题面原文（未改写）

> 输入法组合期间，候选词列表会在每次输入后轮换顺序。一次32轮回放里列表实际插入了1024个行节点，输入中的选区也发生了变化。焦点所在项按业务编号移动，节点身份、选区方向、选区起止和未提交文本都应延续，列表还要呈现最新顺序。连续32轮或45轮，每轮只有一个候选移到队首，实际插入到列表的行节点数每轮最多一个，首次建立列表另计。

本实现把这段题面拆成可执行的验收不变量，并提供：

- **正确实现页** `index.html`：业务编号 keyed 节点复用 + 最小重排，每轮只移动 1 个既有行节点；
- **缺陷对照页** `buggy.html`：等价复现“每轮整表重建”的错误写法，32 轮精确产生 **1024** 个插入行节点；
- **真实浏览器测试页** `tests/browser/run.html` 与 **Chrome CDP 自动运行器**；
- **Node 纯逻辑/契约测试** `tests/unit/`（`node --test`，无需浏览器）。

---

## 2. 本次环境的实测结果（命令可复现，非编造）

核验环境：macOS（Darwin 27）、Node `v24.15.0`、Python `3.11.6`、
Google Chrome `158.0.8127.90`（`--headless=new`，本机为 x64 Chrome 在 Arm 上经 Rosetta 运行，
仅有一条 Rosetta 提示与 CVDisplayLink 告警，不影响结果）。

| 核验 | 命令 | 结果 |
| --- | --- | --- |
| 纯逻辑 + 重排算法 + DOM 契约测试 | `node --test tests/unit/model.test.js tests/unit/reconcile.test.js tests/unit/dom-shim.test.js` | **22/22 通过** |
| 真实 Chrome 浏览器套件（9 项） | `node --test tests/browser/cdp.test.js`（内部起静态服务 + CDP） | **9/9 通过**，CDP 运行器退出码 **0** |
| 真实入口 `index.html` 32 轮冒烟 | CDP 加载页面并调用 `window.__IME_SCENARIO__.play(32,{paced:false})` | `checkOk/functionalOk/budgetOk = true`，无未捕获异常 |
| 对照入口 `buggy.html` 32 轮冒烟 | 同上 | 功能状态全延续；`budgetOk=false`；`replayApiTotal=1024`、`replayCreated=1024` |

关键实测数字（来自真实 Chrome 的计量器与 MutationObserver）：

- **正确实现 · 32 轮**：逐轮 API 插入计数 `[1,1,…,1]`（32 个 1），`apiMaxPerRound=1`，
  回放期 `replayApiTotal=32`（全部是**既有行节点的移动**），`replayCreated=0`（不新建行），
  首次建立 `initCreated=32 / initApiTotal=32`（另计）；
  MutationObserver 逐轮新增行 delta 为 32 个 `1`（Chrome 会把同容器内 `insertBefore` 移动的节点
  计入 addedNodes），MO 累计 `moAddedTotal=64` = 首次 32 + 移动 32；
  32 个业务编号对应的行 DOM 实例在整段回放后**全部是同一对象**；选区签名 23 种，覆盖
  `none/forward/backward`。
- **正确实现 · 45 轮**：9 项断言全部通过；焦点业务编号序列为
  `BIZ-0001…BIZ-0032` 后回绕 `BIZ-0001…BIZ-0013`；每轮插入 ≤1、零新建、32 节点身份不变；
  45 轮含断言的总耗时约 `280ms`，单轮中位数约 `0.10ms`（单次最大值受 headless/Rosetta
  调度毛刺影响约 190ms，测试用宽松上限 500ms 兜底，不以毛刺判失败）。
- **缺陷对照 · 32 轮**：每轮桶均为 `32`，`replayApiTotal=1024`、`replayCreated=1024`、
  MutationObserver 回放新增 `1024`；回放后 32 个行节点实例与回放前**无一相同**（身份全换）。
  这与题面“32 轮回放实际插入 1024 个行节点”完全吻合，证明计量口径与测试确实能区分对错。
- **性能压力 · 64 候选 × 100 轮**：每轮插入恰为 1、回放新建 0、列表行节点恒为 64、
  100 轮逐轮不变量全部通过，总耗时约 `0.14–1.0s`（随机器负载波动，断言上限 2000ms）。
- **单步探针**：32 轮播完后再调用 `api.step()`，会自动从初始状态重启：第 1 轮 `insertCount=1`、
  第 2 轮 `insertCount=1`，第 2 轮后焦点 `BIZ-0002`、队首 `BIZ-0017`（与确定性脚本第 2 轮 mover 一致）。

> 最终一次全绿运行的原始 CDP 日志保存在工作区 `verification-chrome.log`（`*.log` 已在 `.gitignore`，可用任意一条测试命令重新生成）。

---

## 3. 目录结构

```
workspace/
├── index.html                     # 浏览器入口：正确实现（Keyed 复用 + 最小移动）
├── buggy.html                     # 对照入口：缺陷复现（每轮整表重建，复现 1024）
├── package.json                  # 脚本入口（无任何第三方依赖）
├── README.md                      # 本说明
├── scripts/
│   ├── serve.sh                   # 启动 python3 静态服务（默认 127.0.0.1:8080）
│   ├── run-tests.sh               # 一键：单元测试 + 静态服务 + Chrome CDP 浏览器测试
│   └── verify-all.mjs              # 等价 Node 一键核验（内置静态服务，无需 python/bash）
├── src/
│   ├── model.js                   # 纯逻辑：32 候选业务池、确定性脚本、move-to-front、选区模型
│   ├── reconcile.js               # 纯逻辑：最小 keyed 重排计划（左到右修复错位）
│   ├── metrics.js                 # 插入计量：API 包装口径 + 新建口径 + MutationObserver 口径
│   ├── composition.js             # 组合输入框：应用/读回未提交文本与选区方向起止
│   ├── candidate-list.js          # 正确列表：Map<业务编号, 持久行节点>，只移动不重建
│   ├── rebuild-list.js            # 缺陷对照列表：每轮 replaceChildren + 全量新建
│   ├── engine.js                  # 回放引擎：同步 step / 即时播完 / 节奏播放
│   ├── verify.js                  # 题面不变量共享断言（页面自检与浏览器套件共用）
│   ├── keyboard.js                # ↑/↓/Enter/Esc 键盘导航（焦点留在输入框，aria-activedescendant）
│   ├── app.js                     # 页面装配、控件、指标面板、window.__IME_SCENARIO__ 句柄
│   └── styles.css                 # 页面与测试页样式
└── tests/
    ├── unit/
    │   ├── model.test.js          # 脚本/选区/moveToFront/32/45/边界/确定性（10 项）
    │   ├── reconcile.test.js      # 重排算法 + 200 组随机排列属性测试（7 项）
    │   └── dom-shim.test.js      # 最小 DOM 契约下执行真实组件模块（5 项）
    └── browser/
        ├── run.html               # 浏览器测试页（人工打开也可直接看结果）
        ├── browser-suite.js       # 9 项真实浏览器测试（功能/边界/性能/对照/交互）
        ├── run-browser-tests.mjs # 零依赖 CDP 运行器：启动本机 Chrome、读结果、冒烟两入口
        └── cdp.test.js            # node:test 包装（进程内静态服务 + 调用 CDP 运行器）
```

---

## 4. 用本地 HTTP 静态服务打开浏览器入口

> 不要用 `file://` 直接打开（ES Module 在 `file://` 下会被浏览器 CORS 拦截）；请走 HTTP。

方式 A（推荐，macOS 自带 python3）：

```bash
bash scripts/serve.sh            # 默认 http://127.0.0.1:8080/
PORT=8765 bash scripts/serve.sh  # 换端口
```

然后在浏览器打开：

- 正确实现入口：<http://127.0.0.1:8080/index.html>
- 缺陷复现对照：<http://127.0.0.1:8080/buggy.html>
- 浏览器测试页：<http://127.0.0.1:8080/tests/browser/run.html>

方式 B（只装了 Node 也可以，`verify-all.mjs` 会在内置 HTTP 服务上托管整个目录）：

```bash
node scripts/verify-all.mjs            # 默认 8765，跑完单元+浏览器测试后退出
node scripts/verify-all.mjs --port 9000 --no-unit
```

页面打开后可：

- 点 **▶ 播放 32 轮 / ▶ 播放 45 轮**（默认逐轮节奏播放，取消勾选则同步瞬时跑完）；
- 点 **单步一轮** 逐轮观察；点 **重置** 回到初始；点 **运行内建核验（32 轮同步）** 查看
  与测试套件同一套断言给出的通过/失败横幅；
- 在组合输入框中用 **↑/↓** 按当前展示顺序移动候选焦点、**Enter** 提交、**Esc** 清空；
  鼠标点击候选同样提交（`mousedown` 阻止默认行为，焦点不离开输入框）；
- 右侧指标面板实时显示：最大单轮插入、回放插入合计、回放新建行节点、
  MutationObserver 新增行、当前行节点总数、逐轮日志；下方还有完整 32 轮确定性脚本表。

控制台自动化句柄（页面已暴露）：

```js
await window.__IME_SCENARIO__.play(32, { paced: false }); // 跑 32 轮并返回核验结果
await window.__IME_SCENARIO__.play(45, { paced: false }); // 跑 45 轮
window.__IME_SCENARIO__.meterSummary();                  // 三种口径的计量摘要
window.__IME_SCENARIO__.getList().getRowElement('BIZ-0007'); // 取业务编号对应的持久节点
window.__IME_SCENARIO__.reset();
```

---

## 5. 运行测试与核验

### 5.1 一键全量（单元 + 静态服务 + 真实 Chrome）

```bash
npm test                # 等价于 bash scripts/run-tests.sh
# 或
bash scripts/run-tests.sh
```

`run-tests.sh` 会：运行 `node --test tests/unit/*.test.js`；在 `127.0.0.1:8765`
启动 `python3 -m http.server`（若 `BASE_URL` 已可达则复用）；然后运行
`tests/browser/run-browser-tests.mjs`，由它自动发现本机 Chrome/Chromium
（可用 `CHROME_BIN=/path/to/Chrome` 覆盖），以 headless + CDP 打开测试页与两个入口，
按失败数设置退出码。

### 5.2 分层运行

```bash
# 仅 Node 单元/契约测试（最快，无需浏览器）
npm run test:unit

# 仅 Chrome CDP 浏览器测试（需要先有静态服务在 8765，或用下面的 test:cdp）
npm run test:browser

# node:test 包装：进程内起静态服务并跑完整 CDP 套件（本次实测使用的入口）
npm run test:cdp
# 等价：node --test tests/browser/cdp.test.js

# Node 一体化：内置静态服务 + 单元 + CDP（不依赖 python/bash）
npm run verify:node
```

### 5.3 人工浏览器测试

启动 `scripts/serve.sh` 后直接打开
<http://127.0.0.1:8080/tests/browser/run.html>：页面会自动顺序执行 9 项测试，
顶部显示“N 通过 / M 失败”，每项给出耗时与 info/错误堆栈；
结果同时挂在 `window.__TEST_RESULTS__`。在受限环境无法启动 headless Chrome 时，
这一页在任意桌面 Chrome 中都能人工完成同一套真实 DOM 核验。

### 5.4 测试覆盖了哪些“正常 + 边界”条件

浏览器套件（`tests/browser/browser-suite.js`，真实 Chrome）：

1. **正常 · 32 轮**：逐轮断言最新顺序、唯一焦点行业务编号、`aria-activedescendant`
   指向、未提交文本、`selectionStart/End/Direction`、`activeElement` 仍是输入框、
   单轮插入 ≤1；并核对计量三口径与 32 个节点身份实例不变。
2. **性能口径 · MutationObserver 逐轮差值**：先 flush 首次建立记录（32），
   再逐轮 step+flush，断言每轮 MO 新增行 ≤1（实测 32 个 delta 全为 1）。
3. **正常+边界 · 45 轮**：焦点按业务编号 `1..32` 回绕到 `1..13`；预算/身份/耗时。
4. **缺陷对照 · 32 轮**：精确复现 `1024`（API、新建、MO 三口径）且节点身份全换；
   同时确认缺陷实现的功能状态仍正确（证明测试不是“为反而反”，而是精准定位节点 churn）。
5. **边界 · 单候选池 × 32 轮**：mover 恒为队首，0 插入、1 节点身份延续。
6. **边界 · mover 已在队首 + 选区极值**：0 移动；末尾折叠、`0..len` 反向整段、
   区间正反向等选区精确读回。
7. **性能压力 · 64 候选 × 100 轮**：预算、零新建、节点数不泄漏、总耗时有界、逐轮不变量。
8. **真实交互 · 键盘**：`ArrowDown/Up/Enter/Esc` 经共享绑定驱动焦点与 aria 关联，
   且轮换后方向键按“最新展示顺序”移动。
9. **测试自身有效性**：应用内建的共享自检器 `runSyncReplayCheck` 对正确实现返回 ok。

Node 层另有：脚本确定性（同种子可复现、异种子不同）、非法参数、六类选区循环合法性、
`moveToFront` 不改原数组/未知编号抛错、重排算法在 200 组随机排列上的属性测试
（计划模拟结果必等于目标顺序、每个节点至多移动一次），以及 DOM 契约夹具下对真实组件
模块的 5 项编排测试。

---

## 6. 题面验收点 → 实现与断言映射

| 题面要求 | 实现位置 | 自动化核验 |
| --- | --- | --- |
| 每次输入后列表轮换顺序，呈现最新顺序 | `model.buildReplayScript`（每轮 `orderAfter`）、`candidate-list.sync` | 浏览器 T1/T3/T5/T7 逐轮 `checkRoundState` 比对 DOM 顺序 |
| 32 轮回放插入 1024 个行节点（缺陷现象） | `rebuild-list.js` 整表重建；`buggy.html` | 浏览器 T4 + CDP buggy 冒烟：API/新建/MO 均为 **1024** |
| 连续 32 轮或 45 轮 | `REPLAY_ROUNDS_SHORT/LONG`；按钮与 API | T1=32、T3=45；CDP 入口冒烟=32；单元脚本测试 |
| 每轮只有一个候选移到队首 | 脚本每轮选 1 个 mover 并 `moveToFront`；主脚本刻意选非队首项 | 单元“32 轮顺序链独立重放”；T1 每轮 `insertCount===1`；T3=45 |
| 每轮实际插入行节点数最多 1，首次建立另计 | `reconcile.planMinimalReorder` + `KeyedCandidateList.sync` 只执行必要移动；`metrics.js` 分 `init/replay` 阶段桶 | T1/T2/T3/T7 预算断言；`initCreated=32` 与回放计数分开 |
| 焦点所在项按业务编号移动 | 焦点状态只存 `bizId`，`setFocus(bizId)` 按 key 找节点；脚本焦点沿业务编号推进回绕 | T1/T3 焦点断言；T8 键盘；CDP 单步探针 `focusAfterStep2=BIZ-0002` |
| 节点身份延续 | `Map<bizId, HTMLElement>` 行注册表，创建一次、长期复用 | T1/T3/T7 回放前后同一 DOM 实例计数=池大小；T4 对照=0 |
| 选区方向、选区起止延续 | `CompositionInput.apply` 用 `setSelectionRange(start,end,direction)` 并读回比对 | T1/T3 逐轮 `selectionStart/End/Direction`；T6 极值；单元选区模型 |
| 未提交文本延续 | 回放 `draft` 写入输入框；列表轮换完全不触碰输入框 | 逐轮 `input.value===draft`；`activeElement===input` |
| 列表还要呈现最新顺序 | 对账后更新 DOM 顺序与位置徽标 | 逐轮 `currentOrderIds()===orderAfter` |
| 前端功能与性能验证 | 零依赖、无构建；计量三口径 + 耗时断言 | 上述 22 项 Node + 9 项 Chrome + 2 个入口冒烟 |

### 关于“插入行节点数”的口径

计量器同时给出三个互相印证的口径，避免单一统计方式的歧义：

1. **API 口径（逐轮预算的主口径）**：包装列表容器的 `appendChild/insertBefore`，
   凡参数是 `[data-row="true"]` 行节点即按当前轮次桶 +1。正确实现把一个既有行
   `insertBefore` 到队首，计 **1** 次；整表重建每轮 32 次 `appendChild`，计 **32**。
2. **新建口径**：行工厂每 `createElement` 一个行节点计数一次。正确实现首次建 32 行后
   回放期为 **0**；缺陷实现回放期新建 **1024**。
3. **MutationObserver 口径**：观测真实 `childList` 变更中的 added 行节点。
   实测 Chrome 对同容器内移动既有节点也会在 addedNodes 中记录，因此正确实现每轮
   新增 delta=1；缺陷实现 32 轮回放新增 **1024**（另有首次 32）。

题面的 `1024 = 32 候选 × 32 轮` 正是口径 2/3 在缺陷实现上的数字；
验收要求的“每轮最多一个、首次另计”对应正确实现的口径 1 逐轮 ≤1 且口径 2 回放期为 0。

---

## 7. 设计与合规说明

- **零依赖、零构建、零联网**：纯 HTML/CSS/ES Module；测试运行器只用 Node 内置能力
  （`node:test`、`child_process`、`http`、全局 `WebSocket/fetch` 驱动 CDP）。
  不需要 `npm install`，也没有任何外部 CDN/字体/接口。
- **合成输入**：候选为 32 个本地合成词与稳定业务编号 `BIZ-0001…BIZ-0032`；
  回放脚本由固定种子 `20261209` 的 mulberry32 生成，可逐字节复现；
  组合文本为字母数字确定性增长，选区为六类循环，不含任何真实用户数据。
- **安全边界**：本工作区只做前端功能与性能验证（DOM 复用、状态延续、插入计数、耗时）。
  不实现也不测试任何漏洞利用、过滤绕过、入侵或规避技术；行文本全部用
  `createElement + textContent` 写入，不拼接 HTML。
- **可移植性**：任何静态文件服务器（`python3 -m http.server`、`npx serve`、
  VS Code Live Server、Node 内置服务）均可托管；浏览器测试页本身也可脱离 CDP 人工运行。

## 8. 故障排查

- **运行 CDP 测试提示找不到 Chrome**：安装 Google Chrome/Chromium，或
  `CHROME_BIN="/path/to/Chromium" npm run test:browser`（`run-tests.sh` 也读取该环境变量）。
  运行器会依次查找 macOS 标准路径、Linux 常见路径与 `PATH`。
- **端口 8765/8080 被占用**：`PORT=9000 bash scripts/serve.sh`；
  `PORT=9000 bash scripts/run-tests.sh`；`node scripts/verify-all.mjs --port 9000`。
  `npm run test:cdp` 使用随机空闲端口，不受影响。
- **页面空白/模块不加载**：确认是通过 `http://127.0.0.1:<端口>/index.html` 打开，
  而不是 `file://`；确认静态服务根目录是本工作区（`index.html` 与 `src/` 同级）。
- **headless Chrome 在受限沙箱中无法启动**：可先用 `bash scripts/serve.sh` 起服务，
  再用日常 Chrome 打开 `/tests/browser/run.html` 人工执行同一套断言；
  CDP 运行器会在失败时打印 Chrome stderr 尾部与进程退出信息。
- **想只看逻辑测试**：`npm run test:unit` 不启动浏览器，秒级完成。
