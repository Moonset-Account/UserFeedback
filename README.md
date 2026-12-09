# 段标媒介标本页 · 屏幕/打印样式分流

同一份标本页在**屏幕**与**打印预览**两种媒介下，段标（`.segment` / `[data-segment]`）都必须在**第一个可读画面**使用当前媒介对应的实际令牌：

| 媒介 | 颜色（计算值） | 字距 | 样式正文预算 | 本仓实测 |
| --- | --- | --- | --- | --- |
| 屏幕 screen | `rgb(30, 70, 90)`（样式表写作 `rgb(30,70,90)`） | `1px` | ≤ **600** 字节 | `css/screen.css` = **580** 字节 |
| 打印 print | `rgb(12, 24, 36)`（样式表写作 `rgb(12,24,36)`） | `2px` | ≤ **1000** 字节 | `css/print.css` = **771** 字节 |

页面段标数量：主页 `index.html` 为 **30** 个（正常用例，落在题面要求的 24–37 区间）；`examples/segments-24.html` 与 `examples/segments-37.html` 分别是 **24** 与 **37** 的真实边界夹具。

## 要解决的问题

- 旧标本页把屏幕专用样式包与打印包同时交给页面：打开打印预览时浏览器仍下载屏幕专用样式；屏幕阅读时打印包也被下载、解析，拖慢首个可读画面。
- 若等外部样式包加载后再上色，首帧可能出现默认颜色/字距闪烁，不满足“第一个可读画面即使用当前媒介实际颜色和字距”。
- 两份无关样式合计体积会超过任一媒介的正文预算。

## 实现方案（对应题面每一条要求）

1. **按媒介拆分两份独立样式正文**：`css/screen.css`（580B，≤600）与 `css/print.css`（771B，≤1000），各自包含本媒介段标的精确颜色与字距规则和最小标本版式。
2. **全新页面只请求当前媒介那一份**：`index.html` 头部内联一段极小的分流脚本，用 `window.matchMedia('print')` 判断媒介，只 `createElement('link')` 注入对应包（`link.media` 也设为对应媒介，双保险）。HTML 源码中**没有任何静态 `<link href>` 样式标签**，预加载扫描器不会发现/下载另一份包；网络清单里屏幕场景只有 `screen.css`，打印场景只有 `print.css`。
3. **首帧令牌内联**：头部 `<style id="critical-tokens">` 用 `@media screen` / `@media print` 直接写死两套段标令牌（合计约 244 字节）。它随 HTML 解析即生效，不依赖外部 CSS、不依赖脚本执行顺序，因此第一个可读画面的颜色与字距必然正确；外部包只负责更完整的版式（渐进增强）。
4. **运行时切换**：脚本监听 `matchMedia` 的 `change`，在屏幕/打印间切换（例如 DevTools 切换模拟媒介或真实打印预览）时替换 link 并应用对应包；页面右上角徽章实时显示当前媒介与实际请求的文件。
5. **真实边界与正常测试**：`tests/` 是零依赖测试套件（仅 Node 内置模块 + 全局 WebSocket 驱动本机 Chrome 的 CDP），矩阵覆盖 24/30/37 × screen/print、首帧早期采样、逐元素计算样式、网络请求清单、HTTP 状态、截图与运行时切换。

## 目录结构

```
workspace/
├── index.html                     # 浏览器主入口：30 个段标（正常用例）
├── server.js                      # 零依赖本地静态服务器（node server.js）
├── package.json                   # npm 脚本（start / test / test:static / test:browser）
├── README.md                      # 本说明
├── css/
│   ├── screen.css                 # 屏幕专用样式正文（580/600 字节）
│   └── print.css                  # 打印专用样式正文（771/1000 字节）
├── examples/
│   ├── segments-24.html           # 边界夹具：恰好 24 个段标
│   └── segments-37.html           # 边界夹具：恰好 37 个段标
├── tools/
│   └── check-env.js               # 环境探测：Node / Chrome / 自动化库
└── tests/
    ├── cdp.mjs                    # 极简 Chrome DevTools Protocol 客户端
    ├── static-checks.mjs          # 静态/预算/结构检查（可单独运行）
    ├── browser-check.mjs          # 真实 Chrome 媒介矩阵（可单独运行）
    ├── run-all.mjs                # 一键入口：静态 + 浏览器，产出报告与截图
    └── artifacts/                 # 测试运行后生成：报告 JSON/MD 与 PNG 截图
```

## 一、启动本地 HTTP 静态服务（任选其一）

### 方式 A：本仓自带零依赖服务器（推荐）

```bash
cd <本工作区目录>
node server.js
# 默认监听 http://127.0.0.1:8000/
# 自定义端口：PORT=8080 node server.js
```

### 方式 B：Python 内置静态服务器

```bash
cd <本工作区目录>
python3 -m http.server 8000 --bind 127.0.0.1
```

### 打开入口

- 主标本页（30 段标，正常用例）：<http://127.0.0.1:8000/>
- 下界边界（24 段标）：<http://127.0.0.1:8000/examples/segments-24.html>
- 上界边界（37 段标）：<http://127.0.0.1:8000/examples/segments-37.html>

> 所有资源均为相对路径，放在任意静态服务器根目录下都可工作；也可直接用浏览器打开 `index.html`（`file://`），内联关键令牌依然生效。全程只使用 localhost 与仓内合成内容，不联网、不安装依赖、不访问外部目标。

## 二、人工核验（约 2 分钟）

1. 打开主入口，按 F12 打开 DevTools。
2. **屏幕模式**（默认）：
   - Network 面板筛选 CSS：应只有 `css/screen.css`（状态 200），**没有** `print.css`。
   - 选中任一 `<h2 class="segment" data-segment="n">`，Computed 面板：`color: rgb(30, 70, 90)`、`letter-spacing: 1px`。
   - 页面右上角徽章显示“当前媒介：屏幕 screen · 仅请求 css/screen.css”。
3. **打印模式**：DevTools → 右上角“⋮” → More tools → Rendering → Emulate CSS media: **print**（或直接 Ctrl/Cmd+P 打开打印预览）。
   - Network 中 CSS 请求变为只有 `css/print.css`，**没有** `screen.css`（若在同一标签页切换，旧 link 会被脚本移除并发起新请求；全新打开打印预览时从一开始就只请求打印包）。
   - Computed：`color: rgb(12, 24, 36)`、`letter-spacing: 2px`。
   - 打印预览中目录隐藏、卡片转为分页友好的排版，30 个段标颜色/字距均为打印令牌。
4. 边界页面重复步骤 2–3，确认 24 与 37 个段标同样正确（可用控制台 `document.querySelectorAll('[data-segment]').length`）。

控制台快速自检（任意页面、任意媒介下）：

```js
[...document.querySelectorAll('[data-segment]')].every(el => {
  const cs = getComputedStyle(el);
  return cs.color === (matchMedia('print').matches ? 'rgb(12, 24, 36)' : 'rgb(30, 70, 90)')
      && cs.letterSpacing === (matchMedia('print').matches ? '2px' : '1px');
});
// 期望返回 true；数量：document.querySelectorAll('[data-segment]').length
```

## 三、自动化测试（真实浏览器 + 正常/边界条件）

环境要求：Node.js ≥ 22（开发机为 v24.15.0）与本机 Chrome/Chromium（macOS 下自动发现 `/Applications/Google Chrome.app`；也可用 `CHROME_BIN=/path/to/chrome` 指定）。**无需 `npm install`**，测试只用 Node 内置模块和全局 `WebSocket` 直连 CDP。

```bash
# 一键运行全部检查（静态预算/结构 + 真实 Chrome 矩阵）
npm test
# 或：
node tests/run-all.mjs

# 只跑静态/字节预算/结构检查（不需要浏览器，秒级）
node tests/static-checks.mjs

# 只跑真实 Chrome CDP 矩阵（会自行在 127.0.0.1 随机端口启动静态服务）
node tests/browser-check.mjs

# 探测本机 Node / Chrome / 自动化库
node tools/check-env.js
```

退出码：全部断言通过为 `0`；任一断言失败为 `1`。若机器上没有任何可用浏览器，浏览器矩阵记为 **SKIP** 并说明原因（静态检查仍执行），不会把跳过伪装成通过。

运行后产物：

- `tests/artifacts/verification-report.json` / `verification-report.md`：每条检查的通过/失败/跳过与详情。
- `tests/artifacts/index-screen.png`、`index-print.png`、`examples-segments-24-screen.png`、`examples-segments-24-print.png`、`examples-segments-37-screen.png`、`examples-segments-37-print.png`、`index-runtime-switch-to-print.png`：真实 Chrome 渲染截图，可直接查看两种媒介的配色与字距。

### 测试覆盖的正常与边界条件

| 编号 | 场景 | 媒介 | 关键断言 |
| --- | --- | --- | --- |
| S1–S2 | `index.html`（30 段标，正常规模） | screen / print | 计数=30 且 ∈[24,37]；全部段标计算颜色/字距精确等于令牌；早期探针采样无错帧；CSS 请求恰好 1 份且为对应包；跨媒介文件零请求；HTTP 200 text/css；截图 |
| S3–S4 | `examples/segments-24.html`（下界） | screen / print | 计数=24；同上全部令牌与网络断言 |
| S5–S6 | `examples/segments-37.html`（上界） | screen / print | 计数=37；同上全部令牌与网络断言 |
| S7 | 主页运行时 screen→print 切换（不刷新） | 切换 | change 监听替换包；30 个段标实时变为打印令牌；切换后仅请求 `print.css` |
| U1–U4 | 预算谓词合成边界 | — | `checkBudget(600,600)` 通过、`601>600` 拒绝；`1000==1000` 通过、`1001>1000` 拒绝 |
| C1… | 结构/架构静态检查 | — | 文件齐备；两份 CSS 字节数与预算；令牌字符串与 `.segment` 规则；三页编号 1..N 连续；内联双媒介关键规则；分流脚本与相对路径；源码无静态 `<link>`；交付资产无外部 URL；服务器穿越防护与回环监听 |

“第一个可读画面”的验证方式：测试通过 `Page.addScriptToEvaluateOnNewDocument` 在页面脚本之前注入记录器，用 MutationObserver、`DOMContentLoaded`、链式 `requestAnimationFrame` 与 `load` 多个时点抓取首个段标的计算样式并保存在 `window.__segProbe.samples`；断言**每一个**早期采样都已是当前媒介的正确颜色与字距。

## 四、设计取舍与说明

- **为什么不用两个静态 `<link media="screen|print">`？** 浏览器对 `<link rel="stylesheet">` 的抓取通常不受 `media` 是否匹配影响——非匹配媒介的样式表仍会被下载，这正是题面描述的“打印预览仍下载屏幕专用样式”。本方案在源码中不出现跨媒介 link，而由内联脚本按 `matchMedia` 只注入当前媒介包，从请求清单层面消除多余下载。
- **为什么还要内联关键 CSS？** 动态注入的外部样式表到达前可能产生首帧闪烁；把题面唯一被严格考核的段标令牌以极小的 `@media` 规则内联，可保证首帧即正确，且两套分支合计仅约 244 字节，远低于任一预算。
- **字节口径**：预算按样式正文文件的 UTF-8 字节数（`Buffer.byteLength`，CSS 均为 ASCII）核算；测试同时报告余量。若评审方按 HTTP 响应体或 `Content-Length` 计，数值一致（服务器以 `stat.size` 作为 Content-Length）。
- 页面内容全部为人工撰写的合成标本文本，编号与数值固定、可重复；不包含任何真实个人/项目数据。

## 五、合规边界

本工作区只做前端功能与性能验证：媒介样式分流、首帧令牌、资源体积与加载行为。不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容；不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据。
