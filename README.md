# 飞书原始题面 · 滚动容器边缘 32 浮层定位与布局预算

## 题面（原样）

> 32个触发点分布在滚动容器上下边缘，浮层高度各不相同。触发点下方放得下时应紧贴下沿，否则优先向上翻转，仍放不下时限制在可见区。两次改变容器高度，逐项检查浮层顶边，误差最多1像素。两次定位合计不超过八次真实布局。32个浮层都能落在预期位置，两次调整却触发了43次布局。

本工作区在**独立空目录**中从零实现该题面：零依赖、纯静态前端，所有输入均为合成数据，只访问 `127.0.0.1`，不联网安装、不访问外部目标、不读取凭据、不上传任何内容。

## 规则到实现的映射

定位核心是 `assets/engine.js` 的纯函数 `computeTop()`（与 DOM 无关，可单测），坐标统一使用 `getBoundingClientRect()` 的视口坐标：

1. **下方放得下 → 紧贴触发点下沿**
   `triggerBottom + popoverHeight <= containerBottom` 时，`top = triggerBottom`，分支标记 `below`。
2. **否则优先向上翻转**
   `triggerTop - gap - popoverHeight >= containerTop` 时，`top = triggerTop - gap - popoverHeight`，分支标记 `above`。
3. **仍放不下 → 限制在可见区**
   以翻转目标为候选，钳制到 `[containerTop, max(containerTop, containerBottom - popoverHeight)]`，分支标记 `clamped`。
   若浮层比可见区还高，钳制区间退化为 `containerTop`，保证顶边至少贴住可见区顶（不产生负坐标/NaN）。

横向 `computeLeft()` 令浮层左边对齐触发点左边，并钳制在容器可见区内（题面只验收顶边）。

## 为什么两次定位的真实布局能 ≤ 8

`positionAll()`（`assets/engine.js`）严格分三阶段，杜绝 layout thrashing：

- **read 阶段**：先一次性读取容器矩形、32 个触发点矩形、32 个浮层的 `offsetWidth/offsetHeight`。容器高度刚被改写后的第一次读取触发一次强制布局，此后本阶段内的读取全部命中干净布局；
- **compute 阶段**：纯数值计算，不触碰 DOM；
- **write 阶段**：只写 `transform: translate3d(x,y,0)`（合成器属性，不触发 layout）与 `visibility`/`data-*`，**写完不再读取任何几何**。

因此每次定位的真实布局主要只有“测量时的一次强制布局”，两次合计预期 2~4 次（核验口径还保守地包含了核验表 DOM 重绘后的帧布局，实测以 `tests/test-results.json` 的 CDP `LayoutCount` 为准，硬阈值 8）。

对照实现 `positionAllNaive()` 是“每个触发点读几何 → 立即写 `top/left` 布局属性”的经典抖动写法，用于在真实 Chrome 中复现题面所述的高布局次数反模式（题面基线为 43 次；本机实测值由验证器记录，不做数字迎合）。

## 目录结构

```
workspace/
├── index.html                  # 浏览器入口：32 触发点实验台 + 两次高度调整 + 逐项核验表
├── assets/
│   ├── engine.js               # 纯定位规则 + 批量调度器 + 朴素对照实现
│   ├── lab.js                  # 真实 DOM 实验台工厂（滚动容器/上下边缘吸附条/32 浮层/核验）
│   ├── demo.js                 # 入口页装配、控件绑定、报告渲染、滚动/缩放 rAF 重定位
│   └── styles.css              # 全部样式（系统字体，无外部资源）
├── tests/
│   ├── tests.html              # 浏览器测试入口（正常 + 边界，自动运行并渲染结果）
│   ├── tests.js                # 断言套件：A 纯规则边界 / B 32 项两次调整集成 / C 调度交互对照
│   ├── tests.css
│   └── test-results.json      # 运行 CDP 验证器后生成（已 gitignore）
├── scripts/
│   ├── serve.sh                # 本地静态服务（python3 http.server，127.0.0.1:8123）
│   ├── run-logic-tests.mjs     # 无浏览器 Node 逻辑核验（vm 执行真实 engine.js + 2000 组交叉验证）
│   ├── run-browser-tests.mjs   # 一键真实验证：静态服务 + 系统 Chrome + CDP（测试页 + LayoutCount 预算）
│   └── verify.sh               # 依次跑逻辑核验与浏览器核验
└── README.md
```

## 运行与核验

### 方式一：本地静态服务 + 浏览器打开（人工/浏览器入口）

```bash
bash scripts/serve.sh          # 默认 8123 端口；也可 bash scripts/serve.sh 8080
```

然后打开：

- 演示入口（题面场景）：<http://127.0.0.1:8123/index.html>
- 测试页（正常 + 边界用例）：<http://127.0.0.1:8123/tests/tests.html>

入口页操作：

- 点击 **“调整高度 ① → 520px”**、**“调整高度 ② → 200px”** 完成题面的两次容器高度改变；
- 右侧面板逐项列出 32 个浮层的期望顶、实际顶（`getBoundingClientRect().top`）、Δpx 与 ✓/✗（容差 1px），并统计 `below/above/clamped` 分支数；
- 滑块可在 160–760px 间连续改变容器高度；滚动容器内有高约 1900px 的合成内容与上下两条 sticky 边缘触发条，滚动/缩放会 rAF 批量重定位；
- **“朴素逐点对照（两次）”** 按钮运行读一个写一个的反模式并自动恢复批量正确结果（布局次数需用方式三的 CDP 口径查看）。

> 不启动服务直接双击 `index.html` 也能运行（全部为经典脚本、无模块/无 fetch），但推荐使用 HTTP 静态服务。

### 方式二：无浏览器核心逻辑核验（最快）

```bash
node scripts/run-logic-tests.mjs
```

在 Node 的 `vm` 沙箱中执行**真实的** `assets/engine.js` 源码，覆盖 A 组全部手写边界用例与 2000 组确定性随机交叉验证，退出码非 0 即失败。

### 方式三：真实浏览器 + 真实布局计数（完整验收）

```bash
node scripts/run-browser-tests.mjs
# 若 Chrome 不在标准路径： CHROME_BIN=/path/to/Chrome node scripts/run-browser-tests.mjs
# 或一键： bash scripts/verify.sh
```

验证器（仅用 Node 内置模块，零安装）会：

1. 在 `127.0.0.1` 随机端口启动静态服务；
2. 启动本机 Chrome/Chromium 无头模式并通过 CDP 连接（自动探测 macOS 标准 Chrome 路径，可用 `CHROME_BIN` 覆盖）；
3. 打开 `tests/tests.html`，读取 `window.__TEST_REPORT__`：
   - A 组：`computeTop/computeLeft` 正常与边界（恰好放下/恰好翻转/差 1px/浮层高于可见区/gap/坐标偏移/横向钳制）；
   - B 组：真实 DOM 中 32 触发点在 640 → 520 → 200 两次调整及 160/760/反复切换/滚动后，逐项用**测试内独立参考公式**核对顶边，容差 1px，并断言 200px 时 `below/above/clamped` 三条规则都被触发、钳制项顶边贴容器顶；
   - C 组：批量写入结构、点击高亮交互、朴素对照几何正确性与恢复；
4. 打开 `index.html`，在点击真实按钮 `#btn-h1`、`#btn-h2` 前后采样 CDP `Performance.getMetrics` 的 **`LayoutCount`**（浏览器真实布局计数，不是页面内自报），得到两次调整各自与合计布局数，**硬断言合计 ≤ 8**，并读取入口页 32 项核验报告断言全部 `allOk`、最大行误差 ≤ 1px；
5. 同样实测朴素两轮的 `LayoutCount` 作为对照；
6. 把完整结果写入 `tests/test-results.json`，控制台打印摘要；任一断言失败则退出码 1。

核验环境：Node v24.15.0（验证器使用全局 `WebSocket`/`fetch`，建议 Node ≥ 22）、macOS 上的 Google Chrome。Python 3 仅用于 `serve.sh`。

## 测试覆盖的正常与边界条件

- 下方充足 / 下方**恰好**放下（`==` 等号边界）/ 下方差 1px 不足；
- 上方翻转 / 上方**恰好**贴容器顶（等号边界）/ 带 `gap` 的等号边界；
- 上下均放不下 → 钳制；浮层高度大于整个可见区 → 安全钳制到容器顶；
- 容器在视口中有偏移时使用视口绝对坐标；横向左右溢出钳制；
- 32 个高度互异（40–195px 等差数列）这一合成输入不变量；
- 2000 组随机矩形下引擎与独立参考公式分支/顶边完全一致；
- 真实 DOM：两次规定高度调整、160px 边界（最高浮层 195 > 容器）、760px 最大高度、200↔520 反复切换无漂移、容器滚动后重定位、朴素实现后恢复；
- 布局预算以真实 CDP `LayoutCount` 测量，而非 mock 或自报计数。

## 合成输入与安全声明

- 32 个触发点、32 个浮层高度、滚动内容行、所有文案均为本地确定性合成数据；
- 无任何第三方脚本、字体、图片、统计或网络请求；静态服务只绑定 `127.0.0.1`；
- 验证器只启动本机浏览器访问 localhost，不读取浏览器凭据/配置（使用临时 `user-data-dir`），不接触外部目标；
- 本工作区只做前端定位功能与性能验证，不包含也不测试任何漏洞利用、过滤绕过或入侵规避内容。
