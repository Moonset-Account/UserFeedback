# 双轨剪辑页 · Dual-Track Editor

一个零运行时依赖、纯前端的双轨时间轴剪辑页：区间「静音带」在波形包到达之前就绘制完成；
每条轨道保留题面公开高度（轨 A = 64px、轨 B = 96px），迟到的波形只重绘画布、不参与布局撑高，
因此**波形到达前后，下一行播放头在视口内的纵坐标差恒为 0px（验收阈值 ≤ 1px）**；
离开一条轨道再回来，该轨的选中区间、记忆时刻与当前覆盖数原样恢复；
同刻结束与开始的区间按半开区间 `[start, end)` 计数——样例 `t = 4` 时覆盖数为 **2**。

所有数据均为本地合成输入，波形由确定性算法在浏览器内生成；页面不请求任何外部资源。

---

## 1. 题面验收点与实现/测试对照

| 题面原始要求 | 实现位置 | 自动化核验 |
| --- | --- | --- |
| 波形包到齐前就能画出静音带 | `src/editor.js` 启动时同步构建 6 条 `.band`；波形包由 `src/waveform.js` 模拟迟到 | 浏览器用例 4、5（重放后同步时刻 6 带已在、包数为 0；到齐后画布有像素） |
| 两轨常有同名区间；A 轨迟到波形把 B 轨带尾向下推（旧缺陷） | 默认 `reserved` 保留高度修复；提供 `legacy-flow` 对照模式复现流式撑高 | 浏览器用例 11：旧模式实测播放头下推 **+84px**，恢复后偏差 0px |
| 波形未返回时每轨公开高度为 64 / 96px | 泳道内联固定 `height:64px/96px` + `data-public-height`，CSS 变量 `--track-h` | 浏览器用例 1：`getBoundingClientRect().height` 恰为 64/96 |
| 波形到达前后，下一行播放头视口纵坐标差 ≤ 1px | 播放头定位行位于两条固定高度轨道之后；波形画布绝对填充保留盒；`DTE.measureGeometry()` 多点测量 | 浏览器用例 6：**ΔY = 0.000px**（播放头、B 泳道底边、B 带尾、带尾帽全部 Δ=0；保留模式 CLS 窗口=0） |
| 离开又回到一轨，选中位置与当前覆盖数恢复 | `src/state.js` 每轨独立保存 `selectedIntervalId` 与记忆 `time`，切换只改活动轨 | Node 用例「每轨视图状态…」+ 浏览器用例 7（A↔B 完整往返） |
| 同刻结束和开始只算当刻仍有效的区间 | `src/model.js` 半开语义 `start <= t < end` | Node 边界矩阵 13 个时刻 ×2 轨；浏览器用例 2、3；样例 `t=4 → 2` |
| 公开样例：A 高 64、B 高 96；每轨 `[0,4)`、`[2,5)`、`[4,7)` | `src/sample-input.js` 单一数据来源，被 UI 与全部测试共用 | Node 用例 1；浏览器用例 1、2 |

> 样例 `t=4` 的计数过程：`[0,4)` 在 4 时刻结束 → 不计；`[2,5)` 仍有效 → 计；
> `[4,7)` 在 4 时刻开始 → 计。合计 **2**（每条轨道；两轨数据相同）。

---

## 2. 启动浏览器入口（必须经 HTTP 静态服务）

本项目使用 ES Module，直接双击 `index.html`（`file://`）会被浏览器 CORS 策略阻止，
请使用任意本地静态服务器，只绑定 `127.0.0.1`：

```bash
# 方式一：零依赖 Node 静态服务器（本仓库自带）
node scripts/serve.mjs --port=8123
# 或：npm run serve

# 方式二：Python 3（macOS 自带）
python3 -m http.server 8123 --bind 127.0.0.1
# 或：bash serve.sh 8123

# 方式三：npm 脚本（等价方式一）
npm run serve:py
```

然后用浏览器打开：

- **应用入口：<http://127.0.0.1:8123/index.html>**（也可直接访问 <http://127.0.0.1:8123/>）
- **浏览器测试入口：<http://127.0.0.1:8123/tests/browser-tests.html>**

> 端口被占用时换端口即可，例如 `PORT=8124 node scripts/serve.mjs`。

页面初始即处于公开样例状态：活动轨为 **轨 A**、播放头在 **4.00s**、覆盖数读数为 **2**。

---

## 3. 页面操作与可读核验信号

- **播放控制**：`⏮ 回到 0`、`▶ 播放/⏸ 暂停`（也可按空格键）、时刻滑杆、`↻ 重放波形包`。
- **边界跳转**：`t=0 / t=2 / t=4（样例）/ t=5 / t=7` 按钮，精确设置时刻（无浮点误差）。
- **选择区间**：点击时间轴上的静音带，或点击中间卡片的区间清单；选中带会高亮描边。
- **换轨**：点击「轨 A / 轨 B」页签或左侧轨道头。每轨各自记住选中区间与检视时刻，切回时恢复。
- **底部实时核验读数**（同时是自动化钩子）：
  - `轨 A 波形包 n/3`、`轨 B 波形包 n/3`（到达过程动画点）；
  - `轨 A 公开高度 64px`、`轨 B 公开高度 96px`；
  - `下一行播放头 Y <坐标> 到达前后 Δ <差值>px`：`#geometry-delta` 带 `data-delta-y` 与 `data-pass`；
  - `布局偏移 CLS`、`渲染 FPS`；
  - `布局对照` 下拉：`保留公开高度（修复，默认）` / `流式撑高（复现旧缺陷对照）`。
- **诊断对照**：切到旧布局模式并等待波形包到齐，可肉眼/读数看到播放头行被下推约 **84px**
  （A 64→112、B 96→132），Δ 芯片变橙；切回修复模式后 Δ 回到 **0px**。

---

## 4. 测试与核验

### 4.1 纯逻辑测试（Node 内置 test runner，零依赖，最快）

```bash
npm test
# 等价：node --test tests/model.test.mjs
```

`tests/model.test.mjs` 共 **11 个用例**，覆盖：

1. 公开样例数据与题面逐值一致（高度、三组区间、同名区间）；
2. 半开区间起止语义（含 `NaN`/越界）；
3. 13 个时刻 × 2 轨的覆盖数边界矩阵（`0/2/4/5/7` 及邻域）；
4. `t=4` 同刻结束/开始的成员集合；`t=0`、`t=7` 端点；
5. 时间钳制、秒↔像素换算、时刻格式化；
6. `isYStable` 的 1px 阈值判定；
7. **每轨状态仓库的离开/返回恢复**、非法轨道/区间抛错；
8. `reset` 恢复默认；
9. 状态订阅事件序列；
10. 波形 PRNG 确定性与样本范围；
11. 波形包描述、延迟为正且 A 首包最晚、id 前缀隔离。

### 4.2 浏览器内测试页（真实 DOM / 定时器 / rAF / Canvas）

启动静态服务后打开 <http://127.0.0.1:8123/tests/browser-tests.html>。
页面会在同源 iframe 中加载真实 `index.html`，自动执行 `tests/browser-suite.js` 的 **12 组用例**，
逐条显示 ✓/✕、耗时与实测数值；顶部汇总为「全部通过 12/12」，并把机器可读结果挂到
`window.__BROWSER_TEST_RESULT__` 与 `<script type="application/json" id="test-result-json">`。
点击「↻ 重新运行」可整页重载再跑一遍。

### 4.3 真实 Chrome + CDP 自动核验（含网络/异常/截图证据）

```bash
npm run verify:browser     # 直接运行 CDP 核验脚本（CLI，失败退出码 1）
npm run test:browser       # 以 node:test 包装运行（找不到 Chrome 时 skip）
npm run check              # 逻辑 11 用例 + CDP 浏览器核验（推荐的一键全量核验）
```

`scripts/verify-browser.mjs`（仅用 Node 内置能力 + 全局 `WebSocket`，**不安装任何依赖**）会：

1. 启动 `scripts/serve.mjs`（默认随机端口，仅 127.0.0.1）；
2. 自动查找本机 Chrome / Chromium / Edge（可用 `CHROME_BIN` 指定）；
3. 以 headless 模式启动并连接 CDP；
4. 在 `index.html` 上运行同一套 12 组浏览器用例；
5. 再导航到 `tests/browser-tests.html`，读取 iframe 内的同套结果；
6. 收集未捕获异常、控制台 error、全部网络请求（断言仅允许本机源）；
7. 输出并写入 `test-results/`：
   - `verification-report.md`：人类可读报告（含每条用例实测明细）；
   - `browser-verify.json`：汇总（浏览器版本、两套结果、异常、网络、性能采样）；
   - `browser-suite-index.json` / `browser-tests-page.json`：两套完整用例结果；
   - `network-requests.json`：网络请求清单；
   - `index-final.png`、`browser-tests.png`、`legacy-debug.png`：真实截图。

环境变量：`CHROME_BIN=/path/to/chrome`、`PORT=8123`（默认 0 随机）、
`HEADLESS=0`（显示浏览器窗口）、`CHROME_NO_SANDBOX=1`（受限环境下加 `--no-sandbox`）。
直接运行 CLI 需要 Node ≥ 22（本仓库开发环境为 Node v24.15.0）；应用本身可在任意现代浏览器运行。

### 4.4 本次在本机的真实核验结果（2026-12-11）

环境：macOS（arm64）、Node `v24.15.0`、Google Chrome `158.0.8127.90`
（本机安装的是 x64 版本，经 Rosetta 运行；headless=new，窗口 1440×900）。

| 核验项 | 结果 |
| --- | --- |
| `npm test` 纯逻辑 | **11/11 通过** |
| CDP：`index.html` 浏览器套件 | **12/12 通过** |
| CDP：`tests/browser-tests.html`（iframe 同套） | **12/12 通过** |
| 未捕获页面异常 | **0** |
| 非 localhost 网络请求 | **0**（16 个请求全部来自 `127.0.0.1`） |
| 样例 `t=4` 覆盖数 | **2**（DOM 读数 `data-coverage="2"`） |
| 核心几何 ΔY（波形到达前→到齐后） | **0.000px**（阈值 ≤1px） |
| B 泳道底边 / B 带尾 / 带尾帽位移 | 均 **0.000px**；保留模式波形窗口 CLS = **0** |
| 换轨恢复 | A(`A-i1`, t=0, 覆盖1) ↔ B(`B-i3`, t=5, 覆盖1) 往返均恢复 |
| 旧布局负对照 | 播放头 **+84.0px**（A 64→112、B 96→132）；切回修复后偏差 **0.000px** |

> 性能说明（如实记录）：该机 x64 Chrome 经 Rosetta 运行时打印
> `CVDisplayLinkCreateWithCGDisplay failed (-6670)`，headless 下 rAF 被降到约 6–15 fps
> （1 秒窗口采样 5–13 帧，见 `test-results/browser-verify.json` 的 `fpsSample`）。
> 这是该无头/Rosetta 显示栈的环境现象，不影响布局几何、定时器时序与功能正确性；
> 在常规 arm 原生或有 GPU 的桌面浏览器中，页脚 FPS 芯片应接近 60。
> 浏览器用例中的性能项只设「循环存活 + 无灾难性长帧」底线，真实帧间隔全部写入报告，不做与环境强相关的硬阈值。

复现上述结果：`npm run check`（约 1 分钟，含两次完整浏览器套件运行）。

---

## 5. 建议的人工核验清单（约 3 分钟）

1. `node scripts/serve.mjs` 后打开 <http://127.0.0.1:8123/>：首屏立即出现 **6 条静音带**，
   底部波形包从 `0/3` 变为 `3/3`，波形逐段画出。
2. 观察底部「下一行播放头 … 到达前后 Δ」：重放波形包前后始终为 **0px（绿色）**。
3. 依次点 `t=0 / t=2 / t=4 / t=5 / t=7`，覆盖大数依次为 **1 / 2 / 2 / 1 / 0**；
   `t=4` 时清单中「起段」显示当刻无效、「中段/尾段」有效。
4. 选中轨 A 的 `t=0` 与「起段」带 → 切到轨 B → 设 `t=5` 并选「尾段」→ 切回 A：
   起段高亮、时刻 `0.00s`、覆盖 **1** 全部恢复；再切 B 恢复尾段 / `5.00s` / 覆盖 **1**。
5. 底部布局对照切到「流式撑高（复现旧缺陷对照）」：Δ 显示约 **+84px** 并变橙；切回「保留公开高度」后回到 **0px**。
6. 打开 <http://127.0.0.1:8123/tests/browser-tests.html>，确认「全部通过 12/12」。

---

## 6. 目录结构

```
workspace/
├── index.html                  # 浏览器入口（双轨剪辑页）
├── package.json                # serve / test / verify:browser / check 脚本
├── serve.sh                    # 一键静态服务（优先 python3，回退 node）
├── README.md                   # 本文件：运行与核验说明
├── docs/
│   └── verification.md         # 核验记录索引与证据说明
├── src/
│   ├── sample-input.js         # 题面公开样例（唯一数据来源，含合成展示名）
│   ├── model.js                # 半开区间/覆盖数/边界/几何阈值纯函数
│   ├── state.js                # 每轨选中与记忆时刻的状态仓库（可单测）
│   ├── waveform.js             # 确定性波形样本与波形包迟到调度（纯本地）
│   ├── editor.js               # DOM 渲染、交互、几何监测、FPS/CLS、window.DTE API
│   └── styles.css              # 全部样式（含固定保留高度与 legacy 对照布局）
├── tests/
│   ├── model.test.mjs          # Node 逻辑/边界/状态 11 个用例
│   ├── browser-suite.js        # 12 组真实浏览器用例（页面与 CDP 共用）
│   ├── browser-tests.html      # 浏览器测试入口（iframe + 报告）
│   └── cdp-browser.test.mjs    # node:test 包装的真实 Chrome CDP 核验
├── scripts/
│   ├── serve.mjs               # 零依赖 127.0.0.1 静态服务器（路径穿越防护）
│   └── verify-browser.mjs      # 零依赖 CDP 核验驱动（也可被测试导入）
└── test-results/               # 最近一次真实运行的报告/JSON/截图（生成物）
```

### 对外测试 API（`window.DTE`）

`getState()`、`activeView()`、`selectTrack(id)`、`setTime(t)`、`seek(t, trackId?)`、
`selectInterval(trackId, id)`、`play/pause/togglePlay`、`reset()`、
`replayWaveforms()`、`whenWaveformsSettled()`、`setLayoutMode(mode)`、
`measureGeometry()`、`getNextRowPlayheadY()`、`getCoverage(trackId,t)`、
`boundaryAt(trackId,t)`、`getTrackPublicHeight(id)`、`getLayoutShifts()`、
`getPerfStats()`、`sampleFps(ms)`、`getTiming()`、`on(event,fn)`。

关键 DOM 钩子：`#coverage-readout[data-coverage]`、`#coverage-label`、
`#playhead[data-time]`、`#playhead-knob[data-testid="next-row-playhead"]`、
`#geometry-delta[data-delta-y][data-pass]`、`#lane-A/#lane-B[data-public-height]`、
`[data-track="A|B"]` 页签、`[data-interval-id="A-i1"…]` 静音带、
`.boundary-jumps [data-time]` 边界按钮。

---

## 7. 合规与边界

- 仅使用题面公开样例与本地合成数据；只访问 `127.0.0.1` 静态服务与本机浏览器，
  不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据。
- 本次工作只涉及前端功能与性能验证；不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- `test-results/` 为核验脚本的真实输出，可随时删除后用 `npm run check` 重新生成。
